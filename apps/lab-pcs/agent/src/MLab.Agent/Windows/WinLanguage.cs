using System.Diagnostics;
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
    const string Script = """
        $ErrorActionPreference = 'Stop'
        $ProgressPreference = 'SilentlyContinue'
        $tag = '{tag}'
        try {
            Install-Language -Language $tag | Out-Null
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

    public async Task SetAsync(string tag, CancellationToken ct)
    {
        // The config was checked, but the tag goes into a script: check again here.
        if (!ConfigRules.LanguageTag().IsMatch(tag)) throw new ArgumentException($"not a language tag: {tag}");
        var encoded = Convert.ToBase64String(Encoding.Unicode.GetBytes(Script.Replace("{tag}", tag)));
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
        if (process.ExitCode == 0) return;
        var said = (await output).Split('\n').Select(l => l.Trim()).LastOrDefault(l => l.StartsWith("error: ", StringComparison.Ordinal));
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

    static bool KeyExists(string path)
    {
        using var key = Registry.LocalMachine.OpenSubKey(path);
        return key is not null;
    }

    static string Tail(string text) => text.Length <= 300 ? text.Trim() : text[^300..].Trim();
}
