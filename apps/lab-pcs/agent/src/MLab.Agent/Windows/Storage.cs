using System.Diagnostics;
using System.Security.AccessControl;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using System.Text.Json;
using Microsoft.Extensions.Logging;
using Microsoft.Win32;
using MLab.Agent.Core;

namespace MLab.Agent.Windows;

internal static class Paths
{
    public static string StateDir => Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "MLab", "Agent");

    public static string InstallDir => Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "MLab", "Agent");

    /// <summary>Creates the state directory readable only by SYSTEM and Administrators.</summary>
    public static string EnsureStateDir()
    {
        var security = new DirectorySecurity();
        security.SetAccessRuleProtection(isProtected: true, preserveInheritance: false);
        foreach (var sid in new[] { WellKnownSidType.LocalSystemSid, WellKnownSidType.BuiltinAdministratorsSid })
            security.AddAccessRule(new FileSystemAccessRule(new SecurityIdentifier(sid, null), FileSystemRights.FullControl,
                InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit, PropagationFlags.None, AccessControlType.Allow));
        var dir = new DirectoryInfo(StateDir);
        if (!dir.Exists) dir.Create(security);
        else dir.SetAccessControl(security);
        return dir.FullName;
    }
}

/// <summary>
/// The agent's state file, encrypted with machine-scope DPAPI. DPAPI ties it to this PC; the
/// directory ACL keeps standard users from reading it at all.
/// </summary>
internal sealed class DpapiStateStore(string dir, ILogger log) : IStateStore
{
    static readonly byte[] Entropy = Encoding.UTF8.GetBytes("MLab.Agent.State.v1");
    string File => Path.Combine(dir, "state.bin");

    public AgentState Load()
    {
        if (!System.IO.File.Exists(File)) return new AgentState();
        try
        {
            var json = ProtectedData.Unprotect(System.IO.File.ReadAllBytes(File), Entropy, DataProtectionScope.LocalMachine);
            return JsonSerializer.Deserialize<AgentState>(json, Json.Options) ?? new AgentState();
        }
        catch (Exception e) when (e is CryptographicException or JsonException)
        {
            log.LogError("State file unreadable ({Error}); starting fresh", e.Message);
            System.IO.File.Move(File, File + ".corrupt", overwrite: true);
            return new AgentState();
        }
    }

    public void Save(AgentState state)
    {
        var bytes = ProtectedData.Protect(JsonSerializer.SerializeToUtf8Bytes(state, Json.Options), Entropy, DataProtectionScope.LocalMachine);
        var temp = File + ".tmp";
        System.IO.File.WriteAllBytes(temp, bytes);
        System.IO.File.Move(temp, File, overwrite: true);
    }
}

/// <summary>Settings from the registry: GPO policy first, then what the installer wrote.</summary>
internal static class Settings
{
    const string PolicyKey = @"SOFTWARE\Policies\MLab\Agent";
    public const string LocalKey = @"SOFTWARE\MLab\Agent";

    public static string? ServerUrl =>
        Read(PolicyKey, "ServerUrl") ?? Read(LocalKey, "ServerUrl");

    static string? Read(string key, string name)
    {
        using var k = Registry.LocalMachine.OpenSubKey(key);
        return k?.GetValue(name) is string s && !string.IsNullOrWhiteSpace(s) ? s.Trim() : null;
    }
}

internal static class Processes
{
    public static (int Code, string Output) Run(string file, string arguments, int timeoutMs = 60_000)
    {
        using var process = Process.Start(new ProcessStartInfo(file, arguments)
        {
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
        }) ?? throw new InvalidOperationException($"couldn't start {file}");
        var stdout = process.StandardOutput.ReadToEndAsync();
        var stderr = process.StandardError.ReadToEndAsync();
        if (!process.WaitForExit(timeoutMs))
        {
            process.Kill(entireProcessTree: true);
            throw new TimeoutException($"{Path.GetFileName(file)} {arguments} timed out");
        }
        return (process.ExitCode, stdout.Result + stderr.Result);
    }
}
