using System.Diagnostics;
using Microsoft.Win32;
using MLab.Agent.Core;

namespace MLab.Agent.Windows;

/// <summary>
/// Windows' installed-programs list, read from the registry, and silent installs (ADR 0007).
/// Installers are downloaded to a folder only SYSTEM and Administrators can write to, run as the
/// service (SYSTEM) with no window, and deleted afterwards.
/// </summary>
internal sealed class WinApps : IApps
{
    public static string Dir => Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "MLab", "Apps");

    /// <summary>An installer still running after this is stopped.</summary>
    public static readonly TimeSpan RunTimeout = TimeSpan.FromMinutes(30);

    const string UninstallKey = @"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall";
    const int MaxEntries = 2000;

    public IReadOnlyList<InstalledApp> List()
    {
        var found = new Dictionary<string, InstalledApp>(StringComparer.OrdinalIgnoreCase);
        foreach (var view in new[] { RegistryView.Registry64, RegistryView.Registry32 })
        {
            using var hklm = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, view);
            using var root = hklm.OpenSubKey(UninstallKey);
            if (root is null) continue;
            foreach (var name in root.GetSubKeyNames())
            {
                if (found.Count >= MaxEntries) break;
                using var key = root.OpenSubKey(name);
                if (key?.GetValue("DisplayName") is not string display || string.IsNullOrWhiteSpace(display)) continue;
                // What Settings > Apps hides too: system components, and updates of another entry.
                if (key.GetValue("SystemComponent") is int and 1) continue;
                if (key.GetValue("ParentKeyName") is string) continue;
                if (key.GetValue("ReleaseType") is "Update" or "Hotfix" or "Security Update" or "Service Pack") continue;
                found.TryAdd(name, new InstalledApp(name, display.Trim(),
                    (key.GetValue("DisplayVersion") as string)?.Trim(), (key.GetValue("Publisher") as string)?.Trim()));
            }
        }
        return found.Values.OrderBy(a => a.Name, StringComparer.OrdinalIgnoreCase).ThenBy(a => a.Key, StringComparer.Ordinal).ToList();
    }

    public IReadOnlyList<StartProgram> StartMenu() =>
        Core.StartMenu.Programs(WinShortcuts.CommonStartMenu(), Environment.GetFolderPath(Environment.SpecialFolder.Windows));

    public string InstallerPath(AppConfig app)
    {
        ProtectedFolder.Ensure(Dir, usersRead: false);
        return Path.Combine(Dir, app.Sha256 + (app.Type == "msi" ? ".msi" : ".exe"));
    }

    public async Task<int> RunAsync(AppConfig app, string file, CancellationToken ct)
    {
        // Arguments go to the installer as one command line, as winget passes them: setup engines
        // parse it themselves (NSIS wants /D= last and unquoted).
        var start = app.Type == "msi"
            ? new ProcessStartInfo(Path.Combine(Environment.SystemDirectory, "msiexec.exe"),
                $"/i \"{file}\" /qn /norestart {app.Args}".TrimEnd())
            : new ProcessStartInfo(file, app.Args);
        start.UseShellExecute = false;
        start.CreateNoWindow = true;
        start.WorkingDirectory = Dir;
        using var process = Process.Start(start) ?? throw new InvalidOperationException("the installer didn't start");
        using var timeout = new CancellationTokenSource(RunTimeout);
        using var wait = CancellationTokenSource.CreateLinkedTokenSource(ct, timeout.Token);
        try
        {
            await process.WaitForExitAsync(wait.Token);
        }
        catch (OperationCanceledException) when (timeout.IsCancellationRequested && !ct.IsCancellationRequested)
        {
            process.Kill(entireProcessTree: true);
            throw new TimeoutException($"the installer was still running after {RunTimeout.TotalMinutes:0} minutes, so it was stopped");
        }
        // If the service is stopping (ct), the installer is left to finish: stopping an MSI
        // halfway can leave the app broken. The next start finds it installed.
        return process.ExitCode;
    }

    public void Delete(string file)
    {
        if (File.Exists(file)) File.Delete(file);
    }
}
