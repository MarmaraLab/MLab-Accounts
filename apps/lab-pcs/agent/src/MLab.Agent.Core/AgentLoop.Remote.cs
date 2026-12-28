using Microsoft.Extensions.Logging;

namespace MLab.Agent.Core;

/// <summary>
/// Looking into a PC from afar (ADR 0032): Windows' own record of Wi-Fi drops and sleep, commands an admin
/// sends, and an SSH access that closes by itself. Commands and SSH only while the server's config allows them.
/// </summary>
public sealed partial class AgentLoop
{
    public const int LogEntriesPerRead = 100;
    /// <summary>How far back the first read goes: what happened before this agent came.</summary>
    static readonly TimeSpan LogHistory = TimeSpan.FromDays(3);

    private DateTimeOffset _nextLogRead = DateTimeOffset.MinValue;
    private readonly Dictionary<string, DateTimeOffset> _wifiFailures = [];
    private (DateTimeOffset At, string Wifi, string Error)? _contactLost;
    private string _checkInWifi = "";
    private readonly Queue<(AgentCommand Command, DateTimeOffset Got)> _shellQueue = new();
    private Task<ShellOutcome>? _shell;
    private List<CommandResult> _resultsSent = [];
    private Task<string>? _sshOpening;
    private SshRequest? _sshRequest;
    private string? _sshHostKey;
    private bool _sshCloseWanted;
    private Task<bool>? _sshClosing;
    private DateTimeOffset _nextSshClose = DateTimeOffset.MinValue;
    private bool? _awake;

    public TimeSpan LogEvery { get; init; } = TimeSpan.FromSeconds(15);

    bool RemoteBusy => _shell is not null || _shellQueue.Count > 0 || SshBusy;
    bool SshBusy => _sshRequest is not null || _state.SshOpen;

    /// <summary>What an earlier run of the agent left: it can't have finished, and SSH must not stay open.</summary>
    void StartRemote()
    {
        if (_state.RunningCommand is { } id) FinishCommand(new CommandResult { Id = id, Error = "stopped" });
        if (_state.SshOpen) _sshCloseWanted = true;
    }

    void StopRemote(DateTimeOffset now)
    {
        // The command itself ends with the agent's token. SSH closes here, not at the next start: the PC may stay off.
        if (SshBusy && Try(p.Ssh.Close, "close SSH", now)) SshClosed("agent stopped", now);
    }

    // --- Windows' own logs --------------------------------------------------------------------

    void RunPcLog(DateTimeOffset now)
    {
        if (now < _nextLogRead) return;
        _nextLogRead = now + LogEvery;
        foreach (var log in PcLogEvents.Sources.Keys)
        {
            var last = _state.LogRecords.GetValueOrDefault(log);
            if (Get<PcLogRead?>(() => p.Log.Read(log, last, now - LogHistory, LogEntriesPerRead), null, $"read {log}") is not { } read) continue;
            foreach (var entry in read.Entries)
            {
                if (PcLogEvents.From(log, entry) is not { } e) continue;
                // A PC out of range tries every few seconds: one of each kind of failure is enough.
                if (e.Kind == "wifi-failed")
                {
                    var key = $"{e.Data["ssid"]}/{e.Data["code"]}";
                    if (_wifiFailures.TryGetValue(key, out var at) && e.Time - at < ReportEvery) continue;
                    _wifiFailures[key] = e.Time;
                }
                AddEvent(e);
            }
            if (read.Last == last) continue;
            _state.LogRecords[log] = read.Last;
            _dirty = true;
        }
    }

    // --- Contact with the server --------------------------------------------------------------

    void ContactFailed(string error, DateTimeOffset now) => _contactLost ??= (now, _checkInWifi, error);

    /// <summary>Told once it's back. A single failed check-in isn't worth a line.</summary>
    void ContactBack(DateTimeOffset now)
    {
        if (_contactLost is { } lost && _checkInFailures > 1)
            AddEvent(AgentEvent.Create("contact-lost", lost.At,
                ("until", now.ToString("yyyy-MM-ddTHH:mm:ssZ")), ("wifi", lost.Wifi), ("error", lost.Error)));
        _contactLost = null;
    }

    static string WifiSummary(IReadOnlyList<WifiInterface> interfaces) =>
        interfaces.Count == 0 ? "none" : interfaces.Any(i => i.Connected) ? "connected" : "disconnected";

    // --- Commands -----------------------------------------------------------------------------

    void QueueCommand(AgentCommand command, AgentConfig? cfg, DateTimeOffset now)
    {
        string? refused = cfg?.Remote is not true ? "off"
            : string.IsNullOrWhiteSpace(command.Script) || command.Script.Length > RemoteRules.MaxScript ? "bad"
            : command.Until is { } until && now > until ? "late" : null;
        if (refused is null) _shellQueue.Enqueue((command, now));
        else FinishCommand(new CommandResult { Id = command.Id, Error = refused });
    }

    void RunShell(DateTimeOffset now, CancellationToken ct)
    {
        if (_shell is { IsCompleted: true } done)
        {
            _shell = null;
            var id = _state.RunningCommand ?? "";
            if (done.IsCompletedSuccessfully)
                FinishCommand(new CommandResult
                {
                    Id = id, ExitCode = done.Result.ExitCode, Output = done.Result.Output, Truncated = done.Result.Truncated,
                    Error = done.Result.TimedOut ? "timeout" : null,
                });
            else if (ct.IsCancellationRequested) return; // told at the next start
            else FinishCommand(new CommandResult { Id = id, Error = done.Exception?.GetBaseException().Message ?? "canceled" });
        }
        if (_shell is not null || ct.IsCancellationRequested || !_shellQueue.TryDequeue(out var next)) return;
        var limit = TimeSpan.FromSeconds(Math.Clamp(next.Command.Seconds ?? 60, 1, RemoteRules.MaxRun.TotalSeconds));
        // Saved first: if the command takes the agent or the PC down, the next start says so.
        _state.RunningCommand = next.Command.Id;
        Try(() => p.Store.Save(_state), "save state", now);
        log.LogInformation("Running the remote command {Id}", next.Command.Id);
        _shell = Begin(() => p.Shell.RunAsync(next.Command.Script!, limit, ct));
    }

    void FinishCommand(CommandResult result)
    {
        if (_state.RunningCommand == result.Id) _state.RunningCommand = null;
        _state.PendingResults.Add(result);
        if (_state.PendingResults.Count > 20) _state.PendingResults.RemoveAt(0);
        _dirty = true;
        _nextCheckIn = DateTimeOffset.MinValue; // someone is waiting for it
    }

    // --- SSH ----------------------------------------------------------------------------------

    void OpenSsh(AgentCommand command, AgentConfig? cfg, DateTimeOffset now)
    {
        if (cfg?.Remote is not true) SshFailed("off", now);
        else if (RemoteRules.Ssh(command, now) is not { } request) SshFailed("bad request", now);
        else if (SshBusy || _sshClosing is not null) SshFailed("already open", now);
        else (_sshRequest, _sshCloseWanted) = (request, false);
    }

    void RunSsh(AgentConfig? cfg, DateTimeOffset now, CancellationToken ct)
    {
        if (_sshClosing is { IsCompleted: true } closed)
        {
            _sshClosing = null;
            if (closed.IsCompletedSuccessfully) SshClosed("", now);
            else
            {
                log.LogError("Couldn't close SSH: {Error}", closed.Exception?.GetBaseException().Message);
                Report("ssh-close", AgentEvent.Create("error", now, ("what", "close SSH"), ("error", closed.Exception?.GetBaseException().Message)), now);
                (_sshCloseWanted, _nextSshClose) = (true, now + WipeRetry);
            }
        }
        if (_sshOpening is { IsCompleted: true } opened)
        {
            _sshOpening = null;
            if (opened.IsCompletedSuccessfully)
            {
                _sshHostKey = opened.Result;
                AddEvent(AgentEvent.Create("ssh-opened", now, ("until", _sshRequest?.Until.ToString("yyyy-MM-ddTHH:mm:ssZ"))));
                _nextCheckIn = DateTimeOffset.MinValue;
            }
            else
            {
                if (!ct.IsCancellationRequested) SshFailed(opened.Exception?.GetBaseException().Message ?? "canceled", now);
                _sshCloseWanted = true;
            }
        }
        if (_sshOpening is not null || _sshClosing is not null || ct.IsCancellationRequested) return;

        if (_sshRequest is { } r && (now >= r.Until || cfg?.Remote is not true || (_sshHostKey is not null && !Get(() => p.Ssh.IsRunning, false, "check SSH"))))
            _sshCloseWanted = true;
        if (_sshCloseWanted)
        {
            if (now < _nextSshClose) return;
            (_sshCloseWanted, _sshHostKey) = (false, null);
            _sshClosing = Task.Run(() => { p.Ssh.Close(); return true; }, CancellationToken.None);
            return;
        }
        if (_sshRequest is not { } request || _sshHostKey is not null) return;
        _state.SshOpen = true;
        if (!Try(() => p.Store.Save(_state), "save state", now))
        {
            // Without that note, a crash would leave it open for good.
            _state.SshOpen = false;
            _sshRequest = null;
            SshFailed("couldn't save the state", now);
            return;
        }
        _sshOpening = Begin(() => OpenSshAsync(request, ct));
    }

    async Task<string> OpenSshAsync(SshRequest request, CancellationToken ct)
    {
        if (p.Ssh.ArchiveFile(request.Sha256) is { } file)
        {
            var got = await p.Server.DownloadAppAsync(request.Sha256, file, ct);
            if (got != request.Sha256) throw new InvalidDataException("the download doesn't match the server's hash");
        }
        return await p.Ssh.OpenAsync(request, ct);
    }

    void SshFailed(string error, DateTimeOffset now)
    {
        AddEvent(AgentEvent.Create("ssh-failed", now, ("error", error)));
        _nextCheckIn = DateTimeOffset.MinValue;
    }

    void SshClosed(string reason, DateTimeOffset now)
    {
        (_sshRequest, _sshHostKey, _state.SshOpen, _dirty) = (null, null, false, true);
        AddEvent(AgentEvent.Create("ssh-closed", now, ("reason", reason)));
        _nextCheckIn = DateTimeOffset.MinValue;
    }

    // --- Sleep --------------------------------------------------------------------------------

    /// <summary>Plugged in, a PC doesn't sleep: an asleep one can't be reached or updated. On battery only
    /// while an admin is at work in it.</summary>
    void RunAwake(AgentConfig? cfg, DateTimeOffset now)
    {
        var wanted = RemoteBusy || (cfg?.KeepAwake is true && Get(() => p.Power.PluggedIn, false, "read the power state"));
        if (wanted == _awake) return;
        if (Try(() => p.Power.KeepAwake(wanted), "change whether the PC may sleep", now)) _awake = wanted;
    }
}
