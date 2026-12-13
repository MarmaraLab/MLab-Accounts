using System.Diagnostics;
using System.DirectoryServices.AccountManagement;
using System.Management;
using System.Net.NetworkInformation;
using System.Net.Sockets;
using System.Runtime.InteropServices;
using System.Security.Principal;
using System.Text.RegularExpressions;
using Microsoft.Extensions.Logging;
using MLab.Agent.Core;

namespace MLab.Agent.Windows;

/// <summary>A DC is reachable when DC discovery names one and its LDAP port accepts a connection.</summary>
internal sealed class WinDcProbe(ILogger log) : IDcProbe
{
    static readonly TimeSpan Timeout = TimeSpan.FromSeconds(10);
    bool _warned;

    public async Task<bool> IsReachableAsync(CancellationToken ct)
    {
        if (string.IsNullOrEmpty(IPGlobalProperties.GetIPGlobalProperties().DomainName))
        {
            // Not domain-joined: there is nothing to be offline from, so never open the offline account.
            if (!_warned) log.LogWarning("This PC isn't domain-joined; the offline unlock stays off");
            _warned = true;
            return true;
        }
        try
        {
            return await Task.Run(async () =>
                await TryAsync(0, ct) || await TryAsync(Native.DS_FORCE_REDISCOVERY, ct), ct).WaitAsync(Timeout, ct);
        }
        catch (Exception e) when (e is TimeoutException or SocketException)
        {
            return false;
        }
    }

    /// <summary>Starts <c>w32tm /resync /rediscover</c> and doesn't wait: the time service finds
    /// the DC again and syncs from it.</summary>
    public void SyncClock()
    {
        using var w32tm = Process.Start(new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, "w32tm.exe"),
            "/resync /rediscover /nowait") { CreateNoWindow = true, UseShellExecute = false });
        log.LogInformation("Asked Windows to sync its clock with the DC");
    }

    static async Task<bool> TryAsync(uint extraFlags, CancellationToken ct)
    {
        var rc = Native.DsGetDcName(null, null, IntPtr.Zero, null,
            Native.DS_DIRECTORY_SERVICE_REQUIRED | Native.DS_RETURN_DNS_NAME | extraFlags, out var ptr);
        if (rc != 0) return false;
        string host;
        try
        {
            host = Marshal.PtrToStructure<Native.DOMAIN_CONTROLLER_INFO>(ptr).DomainControllerName.TrimStart('\\');
        }
        finally
        {
            Native.NetApiBufferFree(ptr);
        }
        try
        {
            using var tcp = new TcpClient();
            using var timeout = CancellationTokenSource.CreateLinkedTokenSource(ct);
            timeout.CancelAfter(TimeSpan.FromSeconds(3));
            await tcp.ConnectAsync(host, 389, timeout.Token);
            return true;
        }
        catch (Exception e) when (e is SocketException or OperationCanceledException && !ct.IsCancellationRequested)
        {
            return false;
        }
    }
}

internal sealed class WinSessions : ISessionSource
{
    static readonly string[] States = ["active", "connected", "connect-query", "shadow", "disconnected", "idle", "listen", "reset", "down", "init"];

    public IReadOnlyList<SessionInfo> List()
    {
        if (!Native.WTSEnumerateSessions(IntPtr.Zero, 0, 1, out var buffer, out var count))
            throw new System.ComponentModel.Win32Exception();
        var result = new List<SessionInfo>();
        try
        {
            var size = Marshal.SizeOf<Native.WTS_SESSION_INFO>();
            for (var i = 0; i < count; i++)
            {
                var info = Marshal.PtrToStructure<Native.WTS_SESSION_INFO>(buffer + i * size);
                var user = Query(info.SessionId, Native.WTSUserName);
                if (string.IsNullOrEmpty(user)) continue; // services session, sign-in screen
                result.Add(new SessionInfo(info.SessionId, Query(info.SessionId, Native.WTSDomainName), user,
                    info.State >= 0 && info.State < States.Length ? States[info.State] : "unknown"));
            }
        }
        finally
        {
            Native.WTSFreeMemory(buffer);
        }
        return result;
    }

    static string Query(int session, int infoClass)
    {
        if (!Native.WTSQuerySessionInformation(IntPtr.Zero, session, infoClass, out var buffer, out _)) return "";
        try
        {
            return Marshal.PtrToStringUni(buffer) ?? "";
        }
        finally
        {
            Native.WTSFreeMemory(buffer);
        }
    }
}

/// <summary>The shared offline account (ADR 0005), a local standard user.</summary>
internal sealed class WinOfflineAccount : IOfflineAccount
{
    public void Ensure(string name)
    {
        using var ctx = new PrincipalContext(ContextType.Machine);
        using var existing = UserPrincipal.FindByIdentity(ctx, IdentityType.SamAccountName, name);
        if (existing is not null) return;
        using var user = new UserPrincipal(ctx)
        {
            SamAccountName = name,
            DisplayName = "Çevrimdışı ders",
            Description = "MLab offline classroom account (ADR 0005). Managed by mlab-agent.",
            PasswordNeverExpires = true,
            UserCannotChangePassword = true,
        };
        user.SetPassword(Passwords.Random());
        user.Enabled = false;
        user.Save();
    }

    public void Enable(string name, string password) => With(name, required: true, u =>
    {
        u.SetPassword(password);
        u.Enabled = true;
        u.Save();
    });

    public void SetPassword(string name, string password) => With(name, required: true, u => u.SetPassword(password));

    public void Disable(string name) => With(name, required: false, u =>
    {
        u.SetPassword(Passwords.Random());
        u.Enabled = false;
        u.Save();
    });

    public string? Sid(string name)
    {
        using var ctx = new PrincipalContext(ContextType.Machine);
        using var u = UserPrincipal.FindByIdentity(ctx, IdentityType.SamAccountName, name);
        return u?.Sid.Value;
    }

    static void With(string name, bool required, Action<UserPrincipal> action)
    {
        using var ctx = new PrincipalContext(ContextType.Machine);
        using var u = UserPrincipal.FindByIdentity(ctx, IdentityType.SamAccountName, name);
        if (u is null)
        {
            if (required) throw new InvalidOperationException($"local account {name} doesn't exist");
            return;
        }
        action(u);
    }
}

internal sealed partial class WinProfiles : IProfileStore
{
    /// <summary>Read each time: a PC can be joined to another domain while the agent runs.</summary>
    public string? DomainSid => Native.PrimaryDomainSid();

    public IReadOnlyList<ProfileInfo> List()
    {
        using var searcher = new ManagementObjectSearcher("SELECT SID, LocalPath, Loaded, Special FROM Win32_UserProfile");
        using var results = searcher.Get();
        return results.Cast<ManagementObject>().Select(o =>
        {
            using (o)
                return new ProfileInfo((string)o["SID"], o["LocalPath"] as string ?? "", o["Loaded"] is true, o["Special"] is true);
        }).ToList();
    }

    public void Delete(string sid)
    {
        if (!SidPattern().IsMatch(sid)) throw new ArgumentException($"not a SID: {sid}");
        using var profile = new ManagementObject($"Win32_UserProfile.SID='{sid}'");
        profile.Delete();
    }

    public string? ResolveSid(string account)
    {
        try
        {
            return new NTAccount(account).Translate(typeof(SecurityIdentifier)).Value;
        }
        catch (IdentityNotMappedException)
        {
            return null;
        }
    }

    [GeneratedRegex(@"^S-1-[0-9]+(-[0-9]+)+$")]
    private static partial Regex SidPattern();
}
