using System.Diagnostics;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using Microsoft.Win32;
using MLab.Agent.Core;

namespace MLab.Agent.Windows;

/// <summary>Windows updates through the Windows Update Agent's API, from PowerShell (ADR 0018). It
/// works with automatic updates off, for SYSTEM.</summary>
internal sealed partial class WinUpdates : IWindowsUpdates
{
    const string Policy = @"SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate";

    // Categories by ID: their names and the updates' titles are in Windows' language.
    // Optional updates (BrowseOnly), drivers and yearly versions (Upgrades) never count.
    const string Script = """
        $ErrorActionPreference = 'Stop'
        $ProgressPreference = 'SilentlyContinue'
        [Console]::OutputEncoding = New-Object Text.UTF8Encoding $false
        $ids = @({ids})
        $defender = '8c3fcc84-7410-4a95-8b89-a166a0190486', 'e0789628-ce08-4437-be74-2495b842f43b'
        $upgrades = '3689bdc8-b205-4af4-8d4a-a63924c5e9d5'
        $security = '0fa1201d-4330-4fa8-8ae9-b877473b6441', 'e6cf1350-c01b-414d-a61f-263d14d133b4'
        function In($u, $wanted) { @($u.Categories | Where-Object { $wanted -contains $_.CategoryID }).Count -gt 0 }
        function List($updates) {
            $c = New-Object -ComObject Microsoft.Update.UpdateColl
            foreach ($u in $updates) { if (-not $u.EulaAccepted) { $u.AcceptEula() }; [void] $c.Add($u) }
            return ,$c
        }
        function Out($o) { [Console]::Out.WriteLine('json: ' + (ConvertTo-Json $o -Compress -Depth 4)) }
        try {
            $session = New-Object -ComObject Microsoft.Update.Session
            $searcher = $session.CreateUpdateSearcher()
            $query = "IsInstalled=0 and IsHidden=0 and BrowseOnly=0 and Type='Software'"
            if ('{mode}' -eq 'search') {
                try {
                    $now = @($searcher.Search($query).Updates | Where-Object { In $_ $defender })
                    if ($now.Count) {
                        $c = List $now
                        $d = $session.CreateUpdateDownloader(); $d.Updates = $c; [void] $d.Download()
                        $i = $session.CreateUpdateInstaller(); $i.Updates = $c; [void] $i.Install()
                    }
                } catch { }   # Windows Update may be busy: next time
            }
            $found = @($searcher.Search($query).Updates | Where-Object { -not (In $_ $defender) -and -not (In $_ $upgrades) })
            if ('{mode}' -eq 'search') {
                Out @{ found = @($found | ForEach-Object { @{
                    id = $_.Identity.UpdateID; title = $_.Title; kb = "$(@($_.KBArticleIDs)[0])"
                    published = $_.LastDeploymentChangeTime.ToString('yyyy-MM-dd')
                    security = (In $_ $security) } }) }
                exit 0
            }
            $mine = @($found | Where-Object { $ids -contains $_.Identity.UpdateID })
            $c = List $mine
            $results = @($ids | Where-Object { $id = $_; -not ($mine | Where-Object { $_.Identity.UpdateID -eq $id }) } |
                ForEach-Object { @{ id = $_; error = 'Windows no longer offers it' } })
            if ($c.Count) {
                $worker = $session.CreateUpdateDownloader(); $worker.Updates = $c
                $r = $worker.Download()
                if ('{mode}' -eq 'install') {
                    $worker = $session.CreateUpdateInstaller(); $worker.Updates = $c
                    $r = $worker.Install()
                }
                for ($n = 0; $n -lt $c.Count; $n++) {
                    $one = $r.GetUpdateResult($n)
                    $results += @{ id = $c.Item($n).Identity.UpdateID
                                   error = $(if ($one.ResultCode -eq 2 -or $one.ResultCode -eq 3) { $null } else { '0x{0:X8}' -f $one.HResult }) }
                }
            }
            Out @{ results = $results }
        } catch {
            [Console]::Out.WriteLine('error: ' + $_.Exception.Message)
            exit 1
        }
        """;

    sealed record Found(string Id, string Title, string? Kb, string? Published, bool Security);
    sealed record Output(List<Found>? Found, List<UpdateResult>? Results);

    public void SetManaged(bool on)
    {
        if (on)
        {
            using var au = Registry.LocalMachine.CreateSubKey(Policy + @"\AU");
            au.SetValue("NoAutoUpdate", 1, RegistryValueKind.DWord);
            using var wu = Registry.LocalMachine.CreateSubKey(Policy);
            wu.SetValue("SetDisableUXWUAccess", 1, RegistryValueKind.DWord);   // "Check for updates" would install everything
            return;
        }
        using var auOff = Registry.LocalMachine.OpenSubKey(Policy + @"\AU", writable: true);
        auOff?.DeleteValue("NoAutoUpdate", throwOnMissingValue: false);
        using var wuOff = Registry.LocalMachine.OpenSubKey(Policy, writable: true);
        wuOff?.DeleteValue("SetDisableUXWUAccess", throwOnMissingValue: false);
    }

    public async Task<IReadOnlyList<WindowsUpdate>> SearchAsync(CancellationToken ct)
    {
        var output = await RunAsync("search", [], ct);
        return (output.Found ?? []).Select(f => new WindowsUpdate(f.Id, f.Title, string.IsNullOrEmpty(f.Kb) ? null : "KB" + f.Kb,
            BuildInTitle().Match(f.Title) is { Success: true } m ? m.Groups[1].Value : null, f.Published, f.Security)).ToList();
    }

    public async Task<IReadOnlyList<UpdateResult>> GetAsync(IReadOnlyList<string> ids, bool install, CancellationToken ct) =>
        (await RunAsync(install ? "install" : "download", ids, ct)).Results ?? [];

    public bool RestartPending() =>
        Exists(@"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending")
        || Exists(@"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired");

    public string Build()
    {
        using var key = Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\Windows NT\CurrentVersion");
        return $"{key?.GetValue("CurrentBuildNumber")}.{key?.GetValue("UBR")}";
    }

    public void Restart()
    {
        // 2:17: planned, operating system, security update.
        var (code, output) = Processes.Run(Path.Combine(Environment.SystemDirectory, "shutdown.exe"), "/r /t 0 /d p:2:17");
        if (code != 0) throw new InvalidOperationException($"shutdown failed ({code}): {output.Trim()}");
    }

    static async Task<Output> RunAsync(string mode, IReadOnlyList<string> ids, CancellationToken ct)
    {
        // The config was checked, but the IDs go into a script: check again here.
        if (ids.FirstOrDefault(id => !ConfigRules.UpdateId().IsMatch(id)) is { } bad) throw new ArgumentException($"not an update ID: {bad}");
        var script = Script.Replace("{mode}", mode).Replace("{ids}", string.Join(",", ids.Select(id => $"'{id}'")));
        var start = new ProcessStartInfo(
            Path.Combine(Environment.SystemDirectory, "WindowsPowerShell", "v1.0", "powershell.exe"),
            $"-NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand {Convert.ToBase64String(Encoding.Unicode.GetBytes(script))}")
        {
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8,
        };
        using var process = Process.Start(start) ?? throw new InvalidOperationException("PowerShell didn't start");
        var output = process.StandardOutput.ReadToEndAsync(CancellationToken.None);
        var errors = process.StandardError.ReadToEndAsync(CancellationToken.None);
        // No time limit, and left to finish if the service stops: never cut an installation off.
        await process.WaitForExitAsync(ct);
        var lines = (await output).Split('\n').Select(l => l.Trim()).ToList();
        if (lines.LastOrDefault(l => l.StartsWith("json: ", StringComparison.Ordinal)) is { } json)
            return JsonSerializer.Deserialize<Output>(json["json: ".Length..], Json.Options) ?? throw new InvalidDataException("no result");
        var said = lines.LastOrDefault(l => l.StartsWith("error: ", StringComparison.Ordinal))?["error: ".Length..];
        var err = (await errors).Trim();
        throw new InvalidOperationException(said ?? $"PowerShell exited with {process.ExitCode}: {(err.Length > 300 ? err[^300..] : err)}");
    }

    static bool Exists(string path)
    {
        using var key = Registry.LocalMachine.OpenSubKey(path);
        return key is not null;
    }

    /// <summary>A monthly update's title ends with the build it brings, in every language.</summary>
    [GeneratedRegex(@"\((\d{5}\.\d{1,6})\)\s*$")]
    private static partial Regex BuildInTitle();
}
