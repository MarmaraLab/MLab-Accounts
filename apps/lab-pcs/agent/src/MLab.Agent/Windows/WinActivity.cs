using System.Diagnostics;
using System.Diagnostics.Eventing.Reader;
using System.Runtime.InteropServices;
using System.Security.Principal;
using System.Text;
using Microsoft.Win32;
using Microsoft.Win32.SafeHandles;
using MLab.Agent.Core;

namespace MLab.Agent.Windows;

/// <summary>
/// What the activity log (ADR 0008) reads from Windows: the programs users run, what Windows
/// starts at sign-in, and the DNS client's lookups. Lookups come from the DNS client's own event
/// channel, which the agent turns on only while the log's web part is on, closed to everyone but
/// SYSTEM and Administrators (by default signed-in users can read it). A test on Windows 11 showed
/// that its query-completed events carry the process that looked the name up.
/// </summary>
internal sealed class WinActivity : IActivitySource
{
    const string DnsChannel = "Microsoft-Windows-DNS-Client/Operational";
    const int QueryCompleted = 3008;
    const long ChannelSize = 16 * 1024 * 1024;
    const int MaxLookupsPerCall = 5000;
    const string RunKey = @"SOFTWARE\Microsoft\Windows\CurrentVersion\Run";
    static readonly TimeSpan AutoStartEvery = TimeSpan.FromMinutes(1);

    /// <summary>Browsers resolve names themselves, or over HTTPS, unless told otherwise; then
    /// their lookups would never reach Windows' DNS client.</summary>
    static readonly (string Key, string Name, object Value, RegistryValueKind Kind)[] BrowserPolicies =
    [
        (@"SOFTWARE\Policies\Google\Chrome", "DnsOverHttpsMode", "off", RegistryValueKind.String),
        (@"SOFTWARE\Policies\Google\Chrome", "BuiltInDnsClientEnabled", 0, RegistryValueKind.DWord),
        (@"SOFTWARE\Policies\Microsoft\Edge", "DnsOverHttpsMode", "off", RegistryValueKind.String),
        (@"SOFTWARE\Policies\Microsoft\Edge", "BuiltInDnsClientEnabled", 0, RegistryValueKind.DWord),
        (@"SOFTWARE\Policies\Mozilla\Firefox\DNSOverHTTPS", "Enabled", 0, RegistryValueKind.DWord),
        (@"SOFTWARE\Policies\Mozilla\Firefox\DNSOverHTTPS", "Locked", 1, RegistryValueKind.DWord),
    ];

    sealed record Owner(string User, string Path, string Name);

    readonly Dictionary<int, Owner?> _owners = [];
    readonly Dictionary<string, string> _names = new(StringComparer.OrdinalIgnoreCase);
    HashSet<string> _autoStart = new(StringComparer.OrdinalIgnoreCase);
    DateTime _autoStartRead = DateTime.MinValue;
    long? _lastRecord;

    public IReadOnlyList<UserProcess> Processes()
    {
        if (DateTime.UtcNow - _autoStartRead > AutoStartEvery)
        {
            _autoStart = ReadAutoStart();
            _autoStartRead = DateTime.UtcNow;
        }
        var result = new List<UserProcess>();
        var seen = new HashSet<int>();
        foreach (var process in Process.GetProcesses())
        {
            using (process)
            {
                int pid = process.Id, session;
                try
                {
                    session = process.SessionId;
                }
                catch (InvalidOperationException)
                {
                    continue; // gone
                }
                if (session == 0) continue; // services
                seen.Add(pid);
                if (!_owners.TryGetValue(pid, out var owner)) _owners[pid] = owner = Describe(pid);
                if (owner is not null)
                    result.Add(new UserProcess(pid, session, owner.User, owner.Path, owner.Name, _autoStart.Contains(owner.Path)));
            }
        }
        foreach (var pid in _owners.Keys.Where(pid => !seen.Contains(pid)).ToList()) _owners.Remove(pid);
        return result;
    }

    /// <summary>The process's file and its user, if that's a real account: not SYSTEM's or a service's.</summary>
    Owner? Describe(int pid)
    {
        try
        {
            using var process = OpenProcess(ProcessQueryLimitedInformation, false, pid);
            if (process.IsInvalid) return null;
            var buffer = new StringBuilder(1024);
            var size = buffer.Capacity;
            if (!QueryFullProcessImageName(process, 0, buffer, ref size)) return null;
            var path = buffer.ToString();
            if (!OpenProcessToken(process, TokenQuery, out var token)) return null;
            using (token)
            {
                using var identity = new WindowsIdentity(token.DangerousGetHandle());
                if (identity.User?.Value.StartsWith("S-1-5-21-", StringComparison.Ordinal) != true) return null;
                return new Owner(identity.Name, path, NameOf(path));
            }
        }
        catch (SystemException)
        {
            // Gone, protected, or a SID that no longer maps to a name.
            return null;
        }
    }

    /// <summary>The name people know the app by: "Google Chrome", "Microsoft Word".</summary>
    string NameOf(string path)
    {
        if (_names.TryGetValue(path, out var name)) return name;
        try
        {
            var info = FileVersionInfo.GetVersionInfo(path);
            name = (info.FileDescription?.Split(" : ")[0].Trim() is { Length: > 0 and <= 64 } description ? description : null)
                   ?? (info.ProductName?.Trim() is { Length: > 0 and <= 64 } product ? product : null)
                   ?? Path.GetFileNameWithoutExtension(path);
        }
        catch (Exception)
        {
            name = Path.GetFileNameWithoutExtension(path);
        }
        return _names[path] = name;
    }

    /// <summary>The programs Run keys start at sign-in, the machine's and every loaded user's.</summary>
    static HashSet<string> ReadAutoStart()
    {
        var found = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        void Add(RegistryKey? root)
        {
            using var run = root?.OpenSubKey(RunKey);
            if (run is null) return;
            foreach (var name in run.GetValueNames())
                if (run.GetValue(name) is string command && ExeOf(command) is { } exe) found.Add(exe);
        }
        try
        {
            using (var machine = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64)) Add(machine);
            using (var machine32 = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry32)) Add(machine32);
            foreach (var sid in Registry.Users.GetSubKeyNames())
            {
                if (!sid.StartsWith("S-1-5-21-", StringComparison.Ordinal) || sid.EndsWith("_Classes", StringComparison.Ordinal)) continue;
                using var hive = Registry.Users.OpenSubKey(sid);
                Add(hive);
            }
        }
        catch (Exception)
        {
            // An unreadable hive: the rest still counts.
        }
        return found;
    }

    static string? ExeOf(string command)
    {
        command = Environment.ExpandEnvironmentVariables(command.Trim());
        if (command.StartsWith('"'))
        {
            var end = command.IndexOf('"', 1);
            return end > 1 ? command[1..end] : null;
        }
        var exe = command.IndexOf(".exe", StringComparison.OrdinalIgnoreCase);
        return exe > 0 ? command[..(exe + 4)] : null;
    }

    public void SetWebLog(bool on)
    {
        using (var channel = new EventLogConfiguration(DnsChannel))
        {
            channel.IsEnabled = false;
            channel.SaveChanges();
            if (on)
            {
                channel.SecurityDescriptor = ActivityLog.ReadableByAdminsOnly(channel.SecurityDescriptor);
                channel.LogMode = EventLogMode.Circular;
                channel.MaximumSizeInBytes = ChannelSize;
                channel.IsEnabled = true;
                channel.SaveChanges();
            }
        }
        if (!on) EventLogSession.GlobalSession.ClearLog(DnsChannel);

        using var machine = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64);
        foreach (var (path, name, value, kind) in BrowserPolicies)
        {
            if (on)
            {
                using var key = machine.CreateSubKey(path);
                key.SetValue(name, value, kind);
            }
            else
            {
                using var key = machine.OpenSubKey(path, writable: true);
                key?.DeleteValue(name, throwOnMissingValue: false);
            }
        }
        _lastRecord = null;
    }

    public IReadOnlyList<DnsLookup> Lookups()
    {
        if (_lastRecord is not { } last)
        {
            _lastRecord = Latest(); // from now on
            return [];
        }
        var result = new List<DnsLookup>();
        var query = new EventLogQuery(DnsChannel, PathType.LogName,
            $"*[System[(EventID={QueryCompleted}) and (EventRecordID>{last})]]");
        using (var reader = new EventLogReader(query))
        {
            for (var i = 0; i < MaxLookupsPerCall; i++)
            {
                using var e = reader.ReadEvent();
                if (e is null) break;
                if (e.RecordId is { } id && id > _lastRecord) _lastRecord = id;
                // Properties: name, type, options, status, results. A name that didn't resolve wasn't visited.
                if (e.ProcessId is { } pid && e.TimeCreated is { } time && e.Properties.Count > 3
                    && e.Properties[0].Value is string name && e.Properties[3].Value is uint and 0)
                    result.Add(new DnsLookup(new DateTimeOffset(time.ToUniversalTime(), TimeSpan.Zero), pid, name));
            }
        }
        // Cleared by someone else: record numbers start again.
        if (result.Count == 0 && Latest() < last) _lastRecord = Latest();
        return result;
    }

    static long Latest()
    {
        using var reader = new EventLogReader(new EventLogQuery(DnsChannel, PathType.LogName) { ReverseDirection = true });
        using var e = reader.ReadEvent();
        return e?.RecordId ?? 0;
    }

    const uint ProcessQueryLimitedInformation = 0x1000;
    const uint TokenQuery = 0x0008;

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern SafeProcessHandle OpenProcess(uint access, bool inherit, int pid);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true, EntryPoint = "QueryFullProcessImageNameW")]
    static extern bool QueryFullProcessImageName(SafeProcessHandle process, uint flags, StringBuilder name, ref int size);

    [DllImport("advapi32.dll", SetLastError = true)]
    static extern bool OpenProcessToken(SafeProcessHandle process, uint access, out SafeAccessTokenHandle token);
}
