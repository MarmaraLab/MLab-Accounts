using Microsoft.Extensions.Logging;

namespace MLab.Agent.Core;

/// <summary>Windows updates (ADR 0018): the agent finds them, the server releases them, the agent
/// installs what's released while nobody is signed in, and restarts outside lesson hours.</summary>
public sealed partial class AgentLoop
{
    private bool _updatesManaged;
    private IReadOnlyList<WindowsUpdate>? _updates;
    private string? _updatesAcked;
    private string? _updatesSending;
    private DateTimeOffset? _nextUpdateSearch;
    private Task<IReadOnlyList<WindowsUpdate>>? _updateSearch;
    private Task<IReadOnlyList<UpdateResult>>? _updateGet;
    private bool _updateInstalling;
    private readonly HashSet<string> _updatesDownloaded = [];
    private DateTimeOffset _nextUpdateGet = DateTimeOffset.MinValue;
    private string? _restartEvent;

    public TimeSpan UpdateSearchEvery { get; init; } = TimeSpan.FromHours(12);
    /// <summary>Spreads a room's searches out when its PCs are switched on together.</summary>
    public TimeSpan UpdateSearchDelay { get; init; } = TimeSpan.FromSeconds(Random.Shared.Next(600));
    public TimeSpan UpdateRetry { get; init; } = TimeSpan.FromHours(1);
    /// <summary>A second restart this soon wouldn't finish what the first one didn't.</summary>
    public TimeSpan UpdateRestartEvery { get; init; } = TimeSpan.FromHours(20);

    /// <summary>Nobody at the PC, the server in reach, and nothing else going on.</summary>
    bool Quiet(IReadOnlyList<SessionInfo> sessions) =>
        _checkedIn && _checkInFailures == 0 && _checkIn is null && sessions.Count == 0 && !OfflineModeOn
        && _appInstall is null && _languageSet is null && _recoverySet is null && _sweep is null && _wipePendingSince is null
        && _updateSearch is null && _updateGet is null && !RemoteBusy;

    void RunWindowsUpdates(AgentConfig? cfg, IReadOnlyList<SessionInfo> sessions, DateTimeOffset now, CancellationToken ct)
    {
        FinishWindowsUpdates(now, ct);
        if (cfg is null || ct.IsCancellationRequested) return;
        if (cfg.Updates is not { } wanted)
        {
            if (_state.UpdatesManaged && Try(() => p.Updates.SetManaged(false), "give updates back to Windows", now))
            {
                _state.UpdatesManaged = _updatesManaged = false;
                _dirty = true;
            }
            _updates = null;
            return;
        }
        if (!_updatesManaged)
        {
            // Again at every start: the policies are only registry values, and could be gone.
            if (!Try(() => p.Updates.SetManaged(true), "turn automatic updates off", now, "updates")) return;
            _updatesManaged = true;
            if (!_state.UpdatesManaged)
            {
                _state.UpdatesManaged = true;
                _dirty = true;
            }
        }

        _nextUpdateSearch ??= now + UpdateSearchDelay;
        if (_updateSearch is null && _updateGet is null && _languageSet is null && now >= _nextUpdateSearch)
        {
            _nextUpdateSearch = now + UpdateSearchEvery;
            _updateSearch = Begin(() => p.Updates.SearchAsync(ct));
            return;
        }
        if (_updateSearch is not null || _updateGet is not null) return;

        var next = Released(wanted, now);
        if (next.Count > 0 && now >= _nextUpdateGet)
        {
            var download = next.Where(u => !_updatesDownloaded.Contains(u.Id)).Select(u => u.Id).ToList();
            if (download.Count > 0)
            {
                // Ahead of time, whoever is signed in: quiet moments are short, and this takes the longest.
                if (_languageSet is not null) return;
                _updateInstalling = false;
                _updateGet = Begin(() => p.Updates.GetAsync(download, install: false, ct));
                return;
            }
            if (Quiet(sessions) && !p.Updates.RestartPending())
            {
                _updateInstalling = true;
                _updateGet = Begin(() => p.Updates.GetAsync(next.Select(u => u.Id).ToList(), install: true, ct));
                return;
            }
        }
        RestartForUpdates(wanted, sessions, now);
    }

    /// <summary>What to install now. Of several monthly updates only the newest: it holds the others.</summary>
    List<WindowsUpdate> Released(UpdatesConfig wanted, DateTimeOffset now)
    {
        var released = (_updates ?? []).Where(u => wanted.Install.Contains(u.Id)
            && !(_state.UpdateFailures.TryGetValue(u.Id, out var failed) && now < failed.Retry)).ToList();
        WindowsUpdate? newest = null;
        foreach (var u in released.Where(u => u.Build is not null))
            if (newest is null || AppVersions.IsOlder(newest.Build, u.Build!)) newest = u;
        return released.Where(u => u.Build is null || u == newest).ToList();
    }

    void FinishWindowsUpdates(DateTimeOffset now, CancellationToken ct)
    {
        if (_updateSearch is { IsCompleted: true } search)
        {
            _updateSearch = null;
            if (search.IsCompletedSuccessfully) _updates = search.Result;
            else if (!ct.IsCancellationRequested)
            {
                _nextUpdateSearch = now + UpdateRetry;
                log.LogWarning("Couldn't ask Windows Update: {Error}", search.Exception?.GetBaseException().Message ?? "canceled");
            }
        }
        if (_updateGet is not { IsCompleted: true } got) return;
        _updateGet = null;
        if (!got.IsCompletedSuccessfully)
        {
            if (ct.IsCancellationRequested) return;
            _nextUpdateGet = now + UpdateRetry;
            log.LogWarning("Couldn't {What} updates: {Error}", _updateInstalling ? "install" : "download",
                got.Exception?.GetBaseException().Message ?? "canceled");
            return;
        }
        foreach (var result in got.Result)
        {
            if (!_updateInstalling)
            {
                if (result.Error is null) _updatesDownloaded.Add(result.Id);
                else
                {
                    // Not the update's fault: the network, or Windows Update is busy.
                    _nextUpdateGet = now + UpdateRetry;
                    log.LogWarning("Couldn't download update {Id}: {Error}", result.Id, result.Error);
                }
                continue;
            }
            _updatesDownloaded.Remove(result.Id);
            var update = _updates?.FirstOrDefault(u => u.Id == result.Id);
            _dirty = true;
            if (result.Error is null)
            {
                _state.UpdateFailures.Remove(result.Id);
                _state.UpdatesToFinish.Add(result.Id);
                AddEvent(AgentEvent.Create("update-installed", now, ("id", result.Id), ("kb", update?.Kb), ("title", update?.Title)));
                continue;
            }
            var count = (_state.UpdateFailures.TryGetValue(result.Id, out var before) ? before.Count : 0) + 1;
            _state.UpdateFailures[result.Id] = new(count, now + (count == 1 ? UpdateRetry : TimeSpan.FromDays(1)));
            log.LogWarning("Couldn't install update {Id} ({Count}): {Error}", result.Id, count, result.Error);
            // The first failure is often something passing. The second is reported, once.
            if (count == 2)
                AddEvent(AgentEvent.Create("update-failed", now, ("id", result.Id), ("kb", update?.Kb),
                    ("title", update?.Title), ("error", result.Error)));
        }
        if (_updateInstalling) _nextUpdateSearch = now;   // what's left now
    }

    /// <summary>Restarts for a waiting update, once the server knows: that's how it notices a test PC
    /// that doesn't come back.</summary>
    void RestartForUpdates(UpdatesConfig wanted, IReadOnlyList<SessionInfo> sessions, DateTimeOffset now)
    {
        if (sessions.Count > 0 || !InHours(wanted, TimeOnly.FromDateTime(time.GetLocalNow().DateTime)))
        {
            // Someone came in between: tell the server again when it's time.
            _restartEvent = null;
            return;
        }
        // Not a reason to tell it again: telling it is itself a check-in, during which the PC isn't quiet.
        if (!Quiet(sessions)) return;
        if (_state.LastUpdateRestart is { } last && now < last + UpdateRestartEvery) return;
        if (!Get(() => p.Updates.RestartPending(), false, "see whether an update waits for a restart")) return;
        if (_restartEvent is null)
        {
            var e = AgentEvent.Create("update-restart", now, ("ids", string.Join(",", _state.UpdatesToFinish)));
            _restartEvent = e.Id;
            AddEvent(e);
            _nextCheckIn = now;
            return;
        }
        if (_state.PendingEvents.Any(e => e.Id == _restartEvent)) return;
        _restartEvent = null;
        _state.LastUpdateRestart = now;
        _state.UpdatesToFinish.Clear();
        Try(() => p.Store.Save(_state), "save state", now);
        Try(p.Updates.Restart, "restart for an update", now, "update-restart");
    }

    static bool InHours(UpdatesConfig c, TimeOnly t) =>
        TimeOnly.TryParseExact(c.RestartFrom, "HH:mm", out var from) && TimeOnly.TryParseExact(c.RestartTo, "HH:mm", out var to)
        && t.IsBetween(from, to);
}
