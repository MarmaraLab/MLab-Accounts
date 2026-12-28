using System.Diagnostics;
using System.Text;
using MLab.Agent.Core;

namespace MLab.Agent.Windows;

/// <summary>An admin's command in PowerShell (ADR 0032), as the service: SYSTEM.</summary>
internal sealed class WinRemoteShell : IRemoteShell
{
    // UTF-8 for PowerShell's own output and for what programs such as netsh print.
    const string Before = "[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false); $OutputEncoding = [Console]::OutputEncoding; $ProgressPreference = 'SilentlyContinue'\n";

    public async Task<ShellOutcome> RunAsync(string script, TimeSpan limit, CancellationToken ct)
    {
        // As one argument, not -EncodedCommand: with that, PowerShell 5.1 writes its errors as XML.
        var start = new ProcessStartInfo(
            Path.Combine(Environment.SystemDirectory, "WindowsPowerShell", "v1.0", "powershell.exe"),
            ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", Before + script])
        {
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8,
            WorkingDirectory = Environment.SystemDirectory,
        };
        using var job = new KillOnClose();
        using var process = Process.Start(start) ?? throw new InvalidOperationException("PowerShell didn't start");
        job.Add(process);
        process.StandardInput.Close(); // nobody answers a question
        var output = new CappedText(RemoteRules.MaxOutput);
        var reading = Task.WhenAll(Pump(process.StandardOutput, output), Pump(process.StandardError, output));

        using var timeout = new CancellationTokenSource(limit);
        using var wait = CancellationTokenSource.CreateLinkedTokenSource(ct, timeout.Token);
        try
        {
            await process.WaitForExitAsync(wait.Token);
        }
        catch (OperationCanceledException)
        {
            job.Kill();
            await Task.WhenAny(reading, Task.Delay(TimeSpan.FromSeconds(5), CancellationToken.None));
            ct.ThrowIfCancellationRequested();
            return new ShellOutcome(null, output.Text, output.Truncated, TimedOut: true);
        }
        var code = process.ExitCode;
        // A program it left running can hold the pipes open: don't wait for it, and it ends with the job.
        await Task.WhenAny(reading, Task.Delay(TimeSpan.FromSeconds(5), CancellationToken.None));
        return new ShellOutcome(code, output.Text, output.Truncated, TimedOut: false);
    }

    static async Task Pump(StreamReader from, CappedText to)
    {
        var buffer = new char[4096];
        int read;
        while ((read = await from.ReadAsync(buffer)) > 0) to.Add(buffer.AsSpan(0, read));
    }

    /// <summary>Keeps the first characters and reads on, so the program never blocks on a full pipe.</summary>
    sealed class CappedText(int max)
    {
        readonly StringBuilder _text = new();
        readonly Lock _lock = new();
        bool _truncated;

        public void Add(ReadOnlySpan<char> more)
        {
            lock (_lock)
            {
                var room = max - _text.Length;
                if (more.Length > room) _truncated = true;
                if (room > 0) _text.Append(more[..Math.Min(room, more.Length)]);
            }
        }

        public string Text { get { lock (_lock) return _text.ToString().Replace("\r\n", "\n").Replace("\0", ""); } }
        public bool Truncated { get { lock (_lock) return _truncated; } }
    }
}
