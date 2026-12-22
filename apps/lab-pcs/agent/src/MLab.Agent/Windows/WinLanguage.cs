using System.Diagnostics;
using System.Globalization;
using System.Text;
using MLab.Agent.Core;
using Microsoft.Win32;

namespace MLab.Agent.Windows;

/// <summary>
/// Sets Windows' language with its own PowerShell modules (LanguagePackManagement and
/// International, Windows 11): the only supported way to install a language and copy it to the
/// sign-in screen and new profiles.
/// </summary>
internal sealed class WinLanguage : ILanguage
{
    // Install-Language returns at once when the full language is there. A Local Experience Pack
    // alone isn't enough: Set-SystemPreferredUILanguage refuses it.
    //
    // Installing a language makes Windows Update install the month's cumulative update again, for the
    // new language. As a precaution the switch is kept apart from servicing: both steps
    // run only when Windows Update has nothing installing, nothing waiting for a restart and nothing
    // left to install ("wait: ...", exit 3), one step per run:
    // 1. Install the language, under Windows Update's own pause (the one Settings sets), lifted at
    //    the end. The update it brings then waits for a restart.
    // 2. Switch, and pause Windows Update until the PC restarts (ResumeUpdates lifts it at the
    //    agent's first start after a restart; it runs out by itself after 7 days), so that no update
    //    can go in between the switch and the restart that applies it.
    // A pause someone else set is left alone.
    const string Script = """
        $ErrorActionPreference = 'Stop'
        $ProgressPreference = 'SilentlyContinue'
        $tag = '{tag}'
        $ux = 'HKLM:\SOFTWARE\Microsoft\WindowsUpdate\UX\Settings'
        $names = 'PauseUpdatesStartTime', 'PauseUpdatesExpiryTime', 'PauseQualityUpdatesStartTime',
                 'PauseQualityUpdatesEndTime', 'PauseFeatureUpdatesStartTime', 'PauseFeatureUpdatesEndTime'
        function Wait([string] $why) { [Console]::Out.WriteLine('wait: ' + $why); exit 3 }
        function Pause([int] $hours) {
            if (-not (Test-Path $ux)) { New-Item $ux -Force | Out-Null }
            if ((Get-ItemProperty $ux).PauseUpdatesExpiryTime) { return $null }
            $now = (Get-Date).ToUniversalTime()
            $from, $until = $now.ToString('yyyy-MM-ddTHH:mm:ssZ'), $now.AddHours($hours).ToString('yyyy-MM-ddTHH:mm:ssZ')
            for ($i = 0; $i -lt 6; $i += 2) {
                Set-ItemProperty $ux $names[$i] $from
                Set-ItemProperty $ux $names[$i + 1] $until
            }
            return $from
        }
        try {
            if ((New-Object -ComObject Microsoft.Update.Installer).IsBusy) { Wait 'Windows Update is installing' }
            if ((New-Object -ComObject Microsoft.Update.SystemInfo).RebootRequired -or
                (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending') -or
                (Test-Path (Join-Path $env:windir 'WinSxS\pending.xml'))) { Wait 'an update waits for a restart' }
            try {
                $found = (New-Object -ComObject Microsoft.Update.Session).CreateUpdateSearcher().Search("IsInstalled=0 and IsHidden=0 and BrowseOnly=0 and Type='Software'").Updates
            } catch { Wait ("can't ask Windows Update: " + $_.Exception.Message) }
            # Optional updates (BrowseOnly) wait for someone to choose them, and antivirus
            # definitions don't go through Windows' servicing: neither counts.
            # Held back by us (ADR 0018), they'd be left for a month, and nothing installs by itself.
            $held = (Get-ItemProperty 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\WindowsUpdate\AU' -ErrorAction SilentlyContinue).NoAutoUpdate -eq 1
            $left = @($found | Where-Object { -not ($_.Categories | Where-Object CategoryID -eq 'e0789628-ce08-4437-be74-2495b842f43b') })
            if ($left.Count -gt 0 -and -not $held) { Wait ("Windows Update has " + $left.Count + " update(s) to install") }

            if ("$((Get-InstalledLanguage -Language $tag -ErrorAction SilentlyContinue).LanguagePacks)" -notmatch 'LpCab') {
                $ours = Pause 4
                try {
                    Install-Language -Language $tag | Out-Null
                } finally {
                    if ($ours) { Remove-ItemProperty $ux -Name $names -ErrorAction SilentlyContinue }
                }
                Wait 'the language is installed; Windows switches to it once no update waits for a restart'
            }
            if ((Get-SystemPreferredUILanguage) -ne $tag -or (Get-WinSystemLocale).Name -ne $tag) {
                if ($from = Pause (24 * 7)) {
                    # Never -Force on a key that's there: it empties it, the server's address included.
                    if (-not (Test-Path 'HKLM:\{marker}')) { New-Item 'HKLM:\{marker}' -Force | Out-Null }
                    Set-ItemProperty 'HKLM:\{marker}' LanguagePause $from
                }
            }
            Set-SystemPreferredUILanguage -Language $tag
            Set-WinSystemLocale -SystemLocale $tag
            Set-WinHomeLocation -GeoId ([Globalization.RegionInfo]::new($tag).GeoId)
            # SYSTEM's own settings, which the last line copies to the sign-in screen and new profiles.
            Set-WinUserLanguageList -LanguageList $tag -Force
            Set-WinUILanguageOverride -Language $tag
            Set-Culture -CultureInfo $tag
            Copy-UserInternationalSettingsToSystem -WelcomeScreen $true -NewUser $true
        } catch {
            [Console]::Out.WriteLine('error: ' + $_.Exception.Message)
            exit 1
        }
        """;

    public async Task<string?> SetAsync(string tag, CancellationToken ct)
    {
        // The config was checked, but the tag goes into a script: check again here.
        if (!ConfigRules.LanguageTag().IsMatch(tag)) throw new ArgumentException($"not a language tag: {tag}");
        var encoded = Convert.ToBase64String(Encoding.Unicode.GetBytes(Script.Replace("{tag}", tag).Replace("{marker}", Settings.LocalKey)));
        var start = new ProcessStartInfo(
            Path.Combine(Environment.SystemDirectory, "WindowsPowerShell", "v1.0", "powershell.exe"),
            $"-NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand {encoded}")
        {
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
        };
        using var process = Process.Start(start) ?? throw new InvalidOperationException("PowerShell didn't start");
        var output = process.StandardOutput.ReadToEndAsync(CancellationToken.None);
        var errors = process.StandardError.ReadToEndAsync(CancellationToken.None);
        // No time limit: stopping it part way could cut Windows' servicing off, and alongside
        // Windows Update it took over two hours on a test PC. If the service is stopping (ct),
        // PowerShell is left to finish, as app installers are: the next start runs it again, which
        // is quick once the language is installed.
        await process.WaitForExitAsync(ct);
        if (process.ExitCode == 0) return null;
        var lines = (await output).Split('\n').Select(l => l.Trim()).ToList();
        if (process.ExitCode == 3 && lines.LastOrDefault(l => l.StartsWith("wait: ", StringComparison.Ordinal)) is { } wait)
            return wait["wait: ".Length..];
        var said = lines.LastOrDefault(l => l.StartsWith("error: ", StringComparison.Ordinal));
        throw new InvalidOperationException(said?["error: ".Length..]
            ?? $"PowerShell exited with {process.ExitCode}: {Tail(await errors)}");
    }

    public string? Busy()
    {
        var installing = Process.GetProcessesByName("TiWorker");   // Windows Modules Installer's worker
        foreach (var worker in installing) worker.Dispose();
        if (installing.Length > 0) return "Windows is installing updates";
        if (KeyExists(@"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending")
            || KeyExists(@"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired")
            || File.Exists(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "WinSxS", "pending.xml")))
            return "an update waits for a restart";
        return null;
    }

    static readonly string[] PauseNames =
    [
        "PauseUpdatesStartTime", "PauseUpdatesExpiryTime", "PauseQualityUpdatesStartTime",
        "PauseQualityUpdatesEndTime", "PauseFeatureUpdatesStartTime", "PauseFeatureUpdatesEndTime",
    ];

    public void ResumeUpdates()
    {
        using var marker = Registry.LocalMachine.OpenSubKey(Settings.LocalKey, writable: true);
        if (marker?.GetValue("LanguagePause") is not string from) return;
        var booted = DateTimeOffset.UtcNow - TimeSpan.FromMilliseconds(Environment.TickCount64);
        if (DateTimeOffset.TryParse(from, CultureInfo.InvariantCulture, DateTimeStyles.AssumeUniversal, out var paused)
            && booted <= paused) return; // not restarted since the switch
        using (var ux = Registry.LocalMachine.OpenSubKey(@"SOFTWARE\Microsoft\WindowsUpdate\UX\Settings", writable: true))
        {
            // Only our own pause: someone may have paused again since.
            if (ux?.GetValue("PauseUpdatesStartTime") as string == from)
                foreach (var name in PauseNames) ux.DeleteValue(name, throwOnMissingValue: false);
        }
        marker.DeleteValue("LanguagePause", throwOnMissingValue: false);
    }

    static bool KeyExists(string path)
    {
        using var key = Registry.LocalMachine.OpenSubKey(path);
        return key is not null;
    }

    static string Tail(string text) => text.Length <= 300 ? text.Trim() : text[^300..].Trim();
}
