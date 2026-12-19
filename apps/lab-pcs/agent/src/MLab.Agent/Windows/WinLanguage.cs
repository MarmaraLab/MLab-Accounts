using System.Diagnostics;
using System.Text;
using MLab.Agent.Core;

namespace MLab.Agent.Windows;

/// <summary>
/// Sets Windows' language with its own PowerShell modules (LanguagePackManagement and
/// International, Windows 11): the only supported way to install a language and copy it to the
/// sign-in screen and new profiles.
/// </summary>
internal sealed class WinLanguage : ILanguage
{
    /// <summary>The first install downloads the language from Windows Update.</summary>
    static readonly TimeSpan RunTimeout = TimeSpan.FromMinutes(60);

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
        using var timeout = new CancellationTokenSource(RunTimeout);
        using var wait = CancellationTokenSource.CreateLinkedTokenSource(ct, timeout.Token);
        try
        {
            await process.WaitForExitAsync(wait.Token);
        }
        catch (OperationCanceledException) when (timeout.IsCancellationRequested && !ct.IsCancellationRequested)
        {
            process.Kill(entireProcessTree: true);
            throw new TimeoutException($"setting the language took over {RunTimeout.TotalMinutes:0} minutes, so it was stopped");
        }
        // If the service is stopping (ct), PowerShell is left to finish, as app installers are:
        // the next start runs it again, which is quick once the language is installed.
        if (process.ExitCode == 0) return;
        var said = (await output).Split('\n').Select(l => l.Trim()).LastOrDefault(l => l.StartsWith("error: ", StringComparison.Ordinal));
        throw new InvalidOperationException(said?["error: ".Length..]
            ?? $"PowerShell exited with {process.ExitCode}: {Tail(await errors)}");
    }

    static string Tail(string text) => text.Length <= 300 ? text.Trim() : text[^300..].Trim();
}
