using System.Security.Cryptography;
using Microsoft.Extensions.Logging;

namespace MLab.Agent.Core;

/// <summary>
/// The agent's main loop (ADR 0006). Every tick it looks at sessions, DC reachability and Wi-Fi,
/// drives the offline unlock, the profile wipe, the Wi-Fi lock, Veyon's config, the wallpaper,
/// Windows' language and app installs (ADR 0007), and checks in with the server when due. Each part fails on its own: one broken feature never stops the rest.
/// A step never waits on the network: the DC probe and the check-in run in the background, and a
/// step picks up their results. So a Wi-Fi change that wakes the loop is handled at once.
/// </summary>
public sealed partial class AgentLoop(Platform p, ILogger log, TimeProvider time, string version)
{
    public const int MaxPendingEvents = 500;
    /// <summary>Activity log entries kept while the server is unreachable; the oldest go first.</summary>
    public const int MaxPendingActivity = 2000;
    /// <summary>Activity log entries per check-in; the rest go with the next ones.</summary>
    public const int ActivityPerCheckIn = 500;
    static readonly TimeSpan ReportEvery = TimeSpan.FromMinutes(10);
    static readonly TimeSpan MaxMaintenance = TimeSpan.FromHours(24);

    private readonly WifiWatchdog _watchdog = new();
    private readonly Dictionary<string, DateTimeOffset> _reported = [];

    private AgentState _state = new();
    private bool _dirty;
    private OfflineState _offline = new();
    private bool _retryDisable;
    private string? _ensuredAccount;
    private bool _dcReachable = true;
    private bool _dcProbed;
    private DateTimeOffset _nextProbe = DateTimeOffset.MinValue;
    private DateTimeOffset _nextCheckIn = DateTimeOffset.MinValue;
    private int _checkInFailures;
    private string? _rejectedVersion;
    private HashSet<(int, string)> _sessions = [];
    private int _domainSessions;
    private bool _offlineSessionActive;
    private DateTimeOffset? _wipePendingSince;
    private DateTimeOffset _nextWipe = DateTimeOffset.MinValue;
    private DateTimeOffset _nextWifiApply = DateTimeOffset.MinValue;
    private DateTimeOffset _nextVeyonApply = DateTimeOffset.MinValue;
    private DateTimeOffset _nextRoomsApply = DateTimeOffset.MinValue;
    private string? _roomsTried;
    private bool _roomsStale;
    private Task<byte[]>? _wallpaperDownload;
    private string? _wallpaperTried;
    private DateTimeOffset _nextWallpaper = DateTimeOffset.MinValue;
    private DateTimeOffset _nextEnforce = DateTimeOffset.MinValue;
    private bool _showWallpaper;
    private bool _giveBackWallpaper;
    private Task<string?>? _languageSet;
    private string? _languageTried;
    private string? _languageWaiting;
    private DateTimeOffset _nextLanguage = DateTimeOffset.MinValue;
    private bool _updatesResumed;
    private IReadOnlyList<InstalledApp>? _installed;
    private DateTimeOffset _nextInventory = DateTimeOffset.MinValue;
    private string? _appsAcked;
    private string? _appsSending;
    private IReadOnlyList<StartProgram>? _programs;
    private string? _programsAcked;
    private string? _programsSending;
    private AppConfig? _appInstalling;
    private Task<int>? _appInstall;
    private readonly Dictionary<string, DateTimeOffset> _appRetry = new(StringComparer.OrdinalIgnoreCase);
    private Task<string?>? _updateDownload;
    private AgentUpdateConfig? _updateTried;
    private string? _updateReady;              // the hash of the exe that's downloaded and checked
    private DateTimeOffset _nextUpdate = DateTimeOffset.MinValue;
    private bool _updateFailureRead;
    private bool _checkedIn;
    private Task<bool>? _probe;
    private SweepTarget? _sweepDue;
    private Task<SweepResult>? _sweep;
    private DateTimeOffset _nextReopen = DateTimeOffset.MinValue;
    private Task<CheckInResponse>? _checkIn;
    private List<AgentEvent> _checkInSent = [];
    private List<ActivityRecord> _activitySent = [];
    private readonly ActivityLog _activity = new();
    private DateTimeOffset _nextWebLog = DateTimeOffset.MinValue;
    private readonly SemaphoreSlim _wake = new(0, 1);
    private readonly Lock _wakeLock = new();

    public TimeSpan TickInterval { get; init; } = TimeSpan.FromSeconds(5);
    public TimeSpan ProbeInterval { get; init; } = TimeSpan.FromSeconds(15);
    public TimeSpan WipeRetry { get; init; } = TimeSpan.FromSeconds(30);
    public TimeSpan WipeGiveUp { get; init; } = TimeSpan.FromMinutes(10);
    public TimeSpan ApplyRetry { get; init; } = TimeSpan.FromMinutes(5);
    /// <summary>How long the language waits when Windows Update has updates to install: asking it
    /// means a search online.</summary>
    public TimeSpan LanguageWait { get; init; } = TimeSpan.FromMinutes(30);
    /// <summary>How often the installed-programs list is read (also right after each install).</summary>
    public TimeSpan InventoryEvery { get; init; } = TimeSpan.FromMinutes(1);
    /// <summary>A failed app install is tried again after this.</summary>
    public TimeSpan AppRetry { get; init; } = TimeSpan.FromMinutes(15);
    /// <summary>An agent update that failed on this PC is tried again after these, then left alone.</summary>
    public IReadOnlyList<TimeSpan> UpdateRetries { get; init; } = [TimeSpan.FromHours(1), TimeSpan.FromHours(6)];
    /// <summary>How often to retry Wi-Fi notifications when the WLAN service isn't available.</summary>
    public TimeSpan WatchRetry { get; init; } = TimeSpan.FromMinutes(1);
    /// <summary>After a wake-up, how long to let Windows settle before looking.</summary>
    public TimeSpan WakeSettle { get; init; } = TimeSpan.FromMilliseconds(200);

    public AgentState State => _state;
    public bool OfflineModeOn => _offline.Phase == OfflinePhase.Offline;

    /// <summary>Loads the saved state and schedules the startup wipe.</summary>
    public void Start()
    {
        _state = p.Store.Load();
        _wipePendingSince = time.GetUtcNow();
        StartRemote();
    }

    public async Task RunAsync(CancellationToken ct)
    {
        Start();
        IDisposable? watch = null;
        var nextWatch = DateTimeOffset.MinValue;
        try
        {
            while (true)
            {
                // Best effort: without notifications the loop still polls every tick. At boot the
                // WLAN service may not be up yet, so keep trying.
                if (watch is null && time.GetUtcNow() >= nextWatch)
                {
                    watch = Get<IDisposable?>(() => p.Wifi.WatchChanges(Wake), null, "watch for Wi-Fi changes");
                    nextWatch = time.GetUtcNow() + WatchRetry;
                }
                try
                {
                    Step(ct);
                }
                catch (Exception e) when (!ct.IsCancellationRequested)
                {
                    log.LogError(e, "Agent step failed");
                }
                await WaitAsync(ct);
            }
        }
        finally
        {
            // Stop first: at shutdown Windows gives services a few seconds, and closing the
            // WLAN handle can wait on a WLAN service that is shutting down too.
            Stop(SystemShutdown());
            watch?.Dispose();
        }
    }

    /// <summary>Tells <see cref="RunAsync"/> whether Windows is shutting down as the loop ends.</summary>
    public Func<bool> SystemShutdown { get; init; } = static () => false;

    /// <summary>
    /// Runs as the service stops, shutdown included. Until the agent runs again nobody watches
    /// the DC or rotates the code, and the profile wipe waits for its next start, so the shared
    /// offline account must not stay open: whoever knew the last code could sign in to the last
    /// student's profile. A session still in progress is left alone when only the service stops,
    /// as everywhere else; at shutdown every session is ending, so the account is closed
    /// regardless. The outcome goes into an event and the state file, because at shutdown the
    /// event log may already be gone.
    /// </summary>
    public void Stop(bool systemShutdown = false)
    {
        var now = time.GetUtcNow();
        var name = _state.Config?.Offline?.Account ?? _state.OfflineAccount;
        var outcome = name is null ? "none" : CloseOfflineAccount(name, systemShutdown, now);
        // At shutdown every session ends. A plain service stop (an upgrade) leaves them running,
        // and the next start picks up where this one left off.
        if (systemShutdown && _state.Config?.Activity is { } activity && activity.Any)
            AddActivity(_activity.Shutdown(activity, now));
        StopRemote(now);
        AddEvent(AgentEvent.Create("agent-stopped", now,
            ("reason", systemShutdown ? "shutdown" : "service stop"), ("offline-account", outcome)));
        Try(() => p.Store.Save(_state), "save state", now);
    }

    string CloseOfflineAccount(string name, bool systemShutdown, DateTimeOffset now)
    {
        if (!systemShutdown)
        {
            var sessions = Get<IReadOnlyList<SessionInfo>?>(() => p.Sessions.List(), null, "list sessions");
            if (sessions is null) return "left open: sessions unknown";
            if (sessions.Any(s => IsLocal(s) && Same(s.User, name))) return "left open: in use";
        }
        try
        {
            p.Account.Disable(name);
        }
        catch (Exception e)
        {
            log.LogWarning("Couldn't disable the offline account: {Error}", e.Message);
            return "failed: " + e.Message;
        }
        if (OfflineModeOn) AddEvent(AgentEvent.Create("offline-mode-off", now, ("reason", "agent stopped")));
        return "closed";
    }

    /// <summary>Runs the next step now rather than at the next tick. Safe from any thread; wake-ups
    /// that arrive together give one step.</summary>
    public void Wake()
    {
        lock (_wakeLock)
            if (_wake.CurrentCount == 0) _wake.Release();
    }

    async Task WaitAsync(CancellationToken ct)
    {
        using var stop = CancellationTokenSource.CreateLinkedTokenSource(ct);
        var tick = Task.Delay(TickInterval, time, stop.Token);
        var woken = _wake.WaitAsync(stop.Token);
        var first = await Task.WhenAny(tick, woken);
        await stop.CancelAsync();
        ct.ThrowIfCancellationRequested();
        if (first == woken) await Task.Delay(WakeSettle, time, ct);
    }

    public void Step(CancellationToken ct)
    {
        var now = time.GetUtcNow();
        var cfg = _state.Config;
        var sessions = Get(() => p.Sessions.List(), [], "list sessions");
        TrackSessions(sessions, cfg, now);

        if (_probe is null && now >= _nextProbe)
        {
            _probe = Begin(() => p.Dc.IsReachableAsync(ct));
            _nextProbe = now + ProbeInterval;
        }
        if (_probe is { IsCompleted: true } probe)
        {
            _probe = null;
            if (probe.IsCompletedSuccessfully)
            {
                // Windows looks for the DC's time at boot, usually before the Wi-Fi is up, and then
                // waits 15 minutes. So the clock is synced whenever the DC answers after start or
                // after an outage.
                var cameBack = probe.Result && (!_dcProbed || !_dcReachable);
                (_dcReachable, _dcProbed) = (probe.Result, true);
                if (cameBack) Try(p.Dc.SyncClock, "sync the clock", now);
            }
            else if (!ct.IsCancellationRequested)
                log.LogWarning("DC probe failed: {Error}", probe.Exception?.GetBaseException().Message ?? "canceled");
        }

        RunOffline(cfg, now);
        RunSignIn(cfg, now);
        RunAdmins(cfg, now);
        RunWipe(cfg, now);
        RunShared(cfg, now, ct);
        var interfaces = Get(() => p.Wifi.Interfaces(), [], "list Wi-Fi interfaces");
        RunWifi(cfg, interfaces, now);
        RunVeyon(cfg, now);
        RunWallpaper(cfg, sessions, now, ct);
        RunLanguage(cfg, now, ct);
        RunRecovery(cfg, now, ct);
        RunApps(cfg, now, ct);
        RunActivity(cfg, sessions, now);
        RunPcLog(now);
        RunShell(now, ct);
        RunSsh(cfg, now, ct);
        RunAwake(cfg, now);
        if (_checkIn is null && now >= _nextCheckIn) BeginCheckIn(sessions, interfaces, now, ct);
        if (_checkIn is { IsCompleted: true }) FinishCheckIn(now, ct);
        RunWindowsUpdates(_state.Config, sessions, now, ct);
        RunUpdate(_state.Config, sessions, now, ct);

        if (_dirty && Try(() => p.Store.Save(_state), "save state", now)) _dirty = false;
    }

    /// <summary>Starts a background call; a call that throws before it starts becomes a failed task.</summary>
    static Task<T> Begin<T>(Func<Task<T>> start)
    {
        try
        {
            return start();
        }
        catch (Exception e)
        {
            return Task.FromException<T>(e);
        }
    }

    // --- Sessions ---------------------------------------------------------------------------

    void TrackSessions(IReadOnlyList<SessionInfo> sessions, AgentConfig? cfg, DateTimeOffset now)
    {
        var current = sessions.Select(s => (s.Id, $"{s.Domain}\\{s.User}".ToUpperInvariant())).ToHashSet();
        if (_sessions.Except(current).Any())
        {
            _wipePendingSince ??= now;
            _nextWipe = DateTimeOffset.MinValue;
        }
        _sessions = current;
        _domainSessions = sessions.Count(s => !IsLocal(s));

        var account = cfg?.Offline?.Account ?? _state.OfflineAccount;
        var active = account is not null && sessions.Any(s => IsLocal(s) && Same(s.User, account));
        if (active != _offlineSessionActive)
        {
            AddEvent(AgentEvent.Create(active ? "offline-session-start" : "offline-session-end", now,
                ("room", cfg?.Offline?.Room)));
            _offlineSessionActive = active;
        }
    }

    bool IsLocal(SessionInfo s) => Same(s.Domain, p.ComputerName);

    static bool Same(string a, string b) => string.Equals(a, b, StringComparison.OrdinalIgnoreCase);

    // --- Offline unlock (ADR 0005) ----------------------------------------------------------

    void RunOffline(AgentConfig? cfg, DateTimeOffset now)
    {
        var account = cfg?.Offline?.Account;
        if (account is not null && _state.OfflineAccount is { } old && !Same(old, account) && !_offlineSessionActive)
        {
            Try(() => p.Account.Disable(old), $"disable the old offline account {old}", now, "offline");
            _state.OfflineAccount = null;
            _dirty = true;
        }

        var settings = OfflineSettings.From(cfg?.Offline);
        if (settings is not null && account != _ensuredAccount)
        {
            if (Try(() => p.Account.Ensure(account!), "create the offline account", now, "offline"))
            {
                _ensuredAccount = account;
                if (_state.OfflineAccount != account)
                {
                    _state.OfflineAccount = account;
                    _dirty = true;
                }
            }
            else settings = null;
        }

        var name = account ?? _state.OfflineAccount;
        var before = _offline.Phase;
        (_offline, var actions) = OfflineMode.Decide(_offline, settings, now, _dcReachable, _offlineSessionActive);
        if (_retryDisable && _offline.Phase == OfflinePhase.Online && !actions.Any(a => a is OfflineAction.Disable))
            actions = [.. actions, new OfflineAction.Disable()];
        _retryDisable = false;

        foreach (var action in actions)
        {
            if (name is null) break;
            var ok = action switch
            {
                OfflineAction.Enable e => Try(() => p.Account.Enable(name, e.Password), "enable the offline account", now, "offline"),
                OfflineAction.SetPassword s => Try(() => p.Account.SetPassword(name, s.Password), "rotate the offline code", now, "offline"),
                OfflineAction.Disable => Try(() => p.Account.Disable(name), "disable the offline account", now, "offline"),
                _ => true,
            };
            if (ok) continue;
            if (action is OfflineAction.Disable) _retryDisable = true;
            else _offline = _offline with { PasswordStep = null }; // retry next tick
        }

        if (before != _offline.Phase)
            AddEvent(AgentEvent.Create(OfflineModeOn ? "offline-mode-on" : "offline-mode-off", now,
                ("room", cfg?.Offline?.Room)));
    }

    // --- Profile wipe -----------------------------------------------------------------------

    void RunWipe(AgentConfig? cfg, DateTimeOffset now)
    {
        if (_wipePendingSince is null || now < _nextWipe) return;
        if (cfg?.Wipe is not { Any: true } wipe)
        {
            _wipePendingSince = null;
            return;
        }
        _nextWipe = now + WipeRetry;

        var keep = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var unresolved = new List<string>();
        // On a general PC (ADR 0029) only the offline account's profile goes: no keep list to look up.
        foreach (var account in wipe.Enabled ? wipe.Keep : [])
        {
            // Until the first probe answers, a cached SID beats asking a DC that may be down: the
            // lookup can take over 10 s to fail, and holds up the whole step.
            var ask = _dcReachable && (_dcProbed || !_state.KeepSids.ContainsKey(account));
            var sid = ask ? Get(() => p.Profiles.ResolveSid(account), null, $"resolve {account}") : null;
            if (sid is not null)
            {
                if (!_state.KeepSids.TryGetValue(account, out var cached) || cached != sid)
                {
                    _state.KeepSids[account] = sid;
                    _dirty = true;
                }
            }
            else if (!_state.KeepSids.TryGetValue(account, out sid))
            {
                unresolved.Add(account);
                continue;
            }
            keep.Add(sid);
        }
        if (unresolved.Count > 0)
        {
            // Never guess: without the keep list resolved, an admin's profile could be deleted.
            Report("wipe-keep", AgentEvent.Create("wipe-skipped", now,
                ("reason", "can't resolve the keep list: " + string.Join(", ", unresolved))), now);
            return;
        }

        var domainSid = wipe.Enabled ? Get<string?>(() => p.Profiles.DomainSid, null, "read the domain SID") : null;
        var offlineName = cfg.Offline?.Account ?? _state.OfflineAccount;
        var offlineSid = offlineName is null ? null : Get(() => p.Account.Sid(offlineName), null, "read the offline account SID");
        var profiles = Get<IReadOnlyList<ProfileInfo>?>(() => p.Profiles.List(), null, "list profiles");
        if (profiles is null) return;

        var students = new StudentFilter(domainSid, keep, offlineSid);
        var plan = ProfileWipe.Plan(profiles, students);
        int deleted = 0, failed = 0;
        foreach (var profile in plan.Delete)
        {
            if (Try(() => p.Profiles.Delete(profile.Sid), $"delete the profile {profile.LocalPath}", now)) deleted++;
            else failed++;
        }
        if (deleted + failed > 0)
            AddEvent(AgentEvent.Create("wipe", now, ("deleted", deleted.ToString()), ("failed", failed.ToString())));

        // Loaded profiles beyond the signed-in users are still unloading after a logoff: come back for them.
        var waiting = plan.Busy > (wipe.Enabled ? _domainSessions : _offlineSessionActive ? 1 : 0);
        if (failed == 0 && !waiting)
            _wipePendingSince = null;
        else if (now - _wipePendingSince >= WipeGiveUp)
        {
            _wipePendingSince = null;
            if (failed > 0) AddEvent(AgentEvent.Create("wipe-gave-up", now, ("failed", failed.ToString())));
        }
        // The pass is over, so the student's session is gone: clean up outside the profiles too,
        // leaving alone whoever is still signed in.
        if (_wipePendingSince is null)
            _sweepDue = new(students, domainSid,
                profiles.Where(p => p.Loaded).Select(p => p.Sid).ToHashSet(StringComparer.OrdinalIgnoreCase));
    }

    // --- Shared folders ---------------------------------------------------------------------

    sealed record SweepTarget(StudentFilter Students, string? DomainSid, IReadOnlySet<string> SignedIn);

    void RunShared(AgentConfig? cfg, DateTimeOffset now, CancellationToken ct)
    {
        if (_sweep is { IsCompleted: true } done)
        {
            _sweep = null;
            if (done.IsCompletedSuccessfully)
            {
                var r = done.Result;
                if (r.Deleted + r.Failed + r.TasksRemoved > 0)
                    AddEvent(AgentEvent.Create("shared-sweep", now, ("deleted", r.Deleted.ToString()),
                        ("failed", r.Failed.ToString()), ("tasks-removed", r.TasksRemoved.ToString())));
            }
            else if (!ct.IsCancellationRequested)
                log.LogWarning("Shared-folder sweep failed: {Error}", done.Exception?.GetBaseException().Message);
        }
        if (cfg is null) return; // nothing to go on yet
        var closes = cfg.Wipe is { Enabled: true, Shared: true };
        var on = cfg.Wipe is { Any: true, Shared: true };
        var keepPaths = cfg.Wipe?.KeepPaths ?? [];
        Reopen(closes, keepPaths, now);
        // A sweep that comes due while the cleanup is off is dropped: one kept until it's turned
        // on would run with a stale list of who's signed in.
        // So is one for students' files, on a PC that has become a general one meanwhile.
        if (!on || (!closes && _sweepDue?.DomainSid is not null)) _sweepDue = null;
        if (_sweepDue is not { } target || _sweep is not null) return;
        _sweepDue = null;

        var groups = SharedFolders.StudentGroups(target.DomainSid);
        if (closes) Close(keepPaths, groups, now);
        var shared = p.Shared;
        var roots = shared.SweepRoots;
        var alwaysCheck = shared.CloseRoots.Concat(shared.AlwaysCheck).ToList();
        var skip = shared.NeverSweep.Concat(keepPaths).ToList();
        bool IsStudent(string? sid) => target.Students.Matches(sid) && !target.SignedIn.Contains(sid!);
        _sweep = Begin(() => Task.Run(() =>
        {
            var result = SharedSweep.Run(shared.Files, roots, alwaysCheck, skip, groups, IsStudent, ct);
            return result with { TasksRemoved = RemoveStudentTasks(IsStudent) };
        }, ct));
    }

    /// <summary>Runs on the sweep's thread: logs, and touches no state.</summary>
    int RemoveStudentTasks(Func<string?, bool> isStudent)
    {
        var removed = 0;
        foreach (var task in Get(() => p.Shared.Tasks(), [], "list scheduled tasks"))
        {
            if (!isStudent(task.UserSid)) continue;
            try
            {
                p.Shared.DeleteTask(task.Path);
                removed++;
            }
            catch (Exception e)
            {
                log.LogWarning("Couldn't remove the scheduled task {Task}: {Error}", task.Path, e.Message);
            }
        }
        return removed;
    }

    /// <summary>Takes students' write rights off the top level of the shared folders. The access
    /// list from before is saved first: never change what can't be put back.</summary>
    void Close(IReadOnlyList<string> keepPaths, IReadOnlySet<string> groups, DateTimeOffset now)
    {
        foreach (var folder in p.Shared.CloseRoots)
        {
            if (SharedFolders.IsAtOrUnder(folder, keepPaths)) continue;
            var acl = Get<IReadOnlyList<AceInfo>?>(() => p.Shared.ReadAcl(folder), null, $"read the permissions of {folder}");
            if (acl is null || SharedFolders.CloseTopLevel(acl, groups) is not { } closed) continue;
            if (!_state.ClosedFolders.ContainsKey(folder))
            {
                var before = Get<string?>(() => p.Shared.ReadSddl(folder), null, $"read the permissions of {folder}");
                if (before is null) continue;
                _state.ClosedFolders[folder] = before;
                if (!Try(() => p.Store.Save(_state), "save state", now))
                {
                    _state.ClosedFolders.Remove(folder);
                    continue;
                }
            }
            if (Try(() => p.Shared.WriteAcl(folder, closed), $"close {folder} to students", now, "shared"))
                AddEvent(AgentEvent.Create("shared-closed", now, ("folder", folder)));
        }
    }

    /// <summary>Puts back the permissions of closed folders once the cleanup is off for them.</summary>
    void Reopen(bool on, IReadOnlyList<string> keepPaths, DateTimeOffset now)
    {
        if (_state.ClosedFolders.Count == 0 || now < _nextReopen) return;
        foreach (var (folder, before) in _state.ClosedFolders.ToList())
        {
            if (on && !SharedFolders.IsAtOrUnder(folder, keepPaths)) continue;
            if (Try(() => p.Shared.WriteSddl(folder, before), $"reopen {folder}", now, "shared"))
            {
                _state.ClosedFolders.Remove(folder);
                _dirty = true;
                AddEvent(AgentEvent.Create("shared-reopened", now, ("folder", folder)));
            }
            else _nextReopen = now + ApplyRetry;
        }
    }

    // --- Wi-Fi lock -------------------------------------------------------------------------

    void RunWifi(AgentConfig? cfg, IReadOnlyList<WifiInterface> interfaces, DateTimeOffset now)
    {
        var wifi = cfg?.Wifi;
        if (wifi is not null && interfaces.Count > 0 && now >= _nextWifiApply)
        {
            var xml = WlanProfileXml.Build(wifi);
            var fingerprint = Json.Fingerprint(xml);
            if (fingerprint != _state.AppliedWifiProfile)
            {
                if (Try(() => p.Wifi.SetProfile(xml), "write the Wi-Fi profile", now, "wifi-profile"))
                {
                    _state.AppliedWifiProfile = fingerprint;
                    _dirty = true;
                    AddEvent(AgentEvent.Create("wifi-profile", now, ("ssid", wifi.Ssid)));
                }
                else _nextWifiApply = now + ApplyRetry;
            }
        }

        var desired = wifi is { Lock: true } ? wifi.AllowedOrSsid : null;
        var locked = _state.LockedSsids;
        if (desired is not null && (locked is null || !locked.SequenceEqual(desired)) && now >= _nextWifiApply)
        {
            // Lock only to networks this PC has been seen on, or by widening the current lock.
            // A wrong network name must never cut a PC off from the server that could fix it.
            var proven = interfaces.Any(i => i.Connected && i.Ssid is not null && desired.Contains(i.Ssid))
                || (locked is not null && locked.All(desired.Contains));
            if (proven)
            {
                if (Try(() => p.Wifi.SetFilters(desired, locked), "set the Wi-Fi filter", now, "wifi-lock"))
                {
                    _state.LockedSsids = [.. desired];
                    _dirty = true;
                    AddEvent(AgentEvent.Create("wifi-locked", now, ("allowed", string.Join(", ", desired))));
                }
                else _nextWifiApply = now + ApplyRetry;
            }
        }
        else if (desired is null && locked is not null && now >= _nextWifiApply)
        {
            if (Try(() => p.Wifi.ClearFilters(locked), "clear the Wi-Fi filter", now, "wifi-lock"))
            {
                _state.LockedSsids = null;
                _dirty = true;
                AddEvent(AgentEvent.Create("wifi-unlocked", now));
            }
            else _nextWifiApply = now + ApplyRetry;
        }

        if (wifi is null || _state.LockedSsids is null || InMaintenance(now)) return;
        var (actions, events) = _watchdog.Check(interfaces, wifi, now);
        foreach (var e in events) AddEvent(e);
        foreach (var action in actions)
        {
            switch (action)
            {
                case WifiAction.RadioOn r:
                    Try(() => p.Wifi.RadioOn(r.Interface), "turn the Wi-Fi radio on", now);
                    break;
                case WifiAction.Connect c:
                    Try(() => p.Wifi.Connect(c.Interface, c.Profile), "reconnect to the school network", now);
                    break;
            }
        }
    }

    bool InMaintenance(DateTimeOffset now) => _state.MaintenanceUntil is { } until && now < until;

    // --- Veyon ------------------------------------------------------------------------------

    void RunVeyon(AgentConfig? cfg, DateTimeOffset now)
    {
        if (cfg?.Veyon is { } veyon && veyon.Version != _state.AppliedVeyonVersion && now >= _nextVeyonApply)
        {
            _nextVeyonApply = now + ApplyRetry;
            if (Get(() => p.Veyon.Installed, false, "check for Veyon")
                && Try(() => p.Veyon.Apply(veyon), "apply the Veyon config", now, "veyon"))
            {
                _state.AppliedVeyonVersion = veyon.Version;
                // The import may carry a room list of its own: put ours back over it (or clear it).
                _roomsStale = true;
                _roomsTried = null;
                _dirty = true;
                AddEvent(AgentEvent.Create("veyon-config", now, ("version", veyon.Version)));
            }
        }
        RunVeyonRooms(cfg, now);
    }

    /// <summary>
    /// Keeps Veyon Master's room list in step with the server's, on a teacher PC. A PC that stops
    /// being a teacher PC gets an empty list. Master picks the list up by itself within a minute,
    /// and a PC added to a room the teacher has ticked arrives ticked.
    /// </summary>
    void RunVeyonRooms(AgentConfig? cfg, DateTimeOffset now)
    {
        if (cfg is null) return;
        var rooms = cfg.VeyonRooms;
        // A lab PC that never had a list has nothing to do.
        if (rooms is null && _state.AppliedVeyonRooms is null) return;
        var wanted = rooms?.Version ?? "none"; // "none": write an empty list
        if (wanted == _state.AppliedVeyonRooms && !_roomsStale) return;
        // A new list goes in at once; one that failed is tried again after ApplyRetry.
        if (wanted == _roomsTried && now < _nextRoomsApply) return;
        _roomsTried = wanted;
        _nextRoomsApply = now + ApplyRetry;
        if (!Get(() => p.Veyon.Installed, false, "check for Veyon")) return;
        if (!Try(() => p.Veyon.SetRooms(rooms?.Objects ?? []), "set Veyon's room list", now, "veyon")) return;
        _state.AppliedVeyonRooms = rooms?.Version;
        _roomsStale = false;
        _dirty = true;
        AddEvent(AgentEvent.Create("veyon-rooms", now, ("version", rooms?.Version ?? "none"),
            ("rooms", (rooms?.Objects.Count(o => o.Type == VeyonNetworkObject.LocationType) ?? 0).ToString()),
            ("pcs", (rooms?.Objects.Count(o => o.Type == VeyonNetworkObject.HostType) ?? 0).ToString())));
    }

    // --- Wallpaper --------------------------------------------------------------------------

    const string DefaultWallpaper = "default";

    /// <summary>
    /// Keeps the wallpaper file in step with the config: the server's image when it sets one,
    /// Windows' default otherwise (also before the first check-in), so the GPO's wallpaper policy
    /// never points at a missing file. An image an admin gave this PC (ADR 0035) is also made everyone's here.
    /// </summary>
    void RunWallpaper(AgentConfig? cfg, IReadOnlyList<SessionInfo> sessions, DateTimeOffset now, CancellationToken ct)
    {
        if (_wallpaperDownload is { IsCompleted: true } download)
        {
            _wallpaperDownload = null;
            FinishWallpaper(download, now, ct);
        }
        var wanted = cfg?.Wallpaper?.Sha256 ?? DefaultWallpaper;
        var enforce = cfg?.Wallpaper?.Enforce ?? false;
        // Given back before the file changes, so that nobody sees Windows' default instead of their own. Made
        // everyone's only once the right image is there.
        if (_state.WallpaperEnforced && !enforce) EnforceWallpaper(false, now);
        KeepWallpaper(wanted, now, ct);
        if (enforce && !_state.WallpaperEnforced && _state.AppliedWallpaper == wanted) EnforceWallpaper(true, now);

        if (!_showWallpaper) return;
        foreach (var session in sessions)
            Try(() => p.Wallpaper.Show(session.Id, _giveBackWallpaper), "show the wallpaper", now, "wallpaper-show");
        (_showWallpaper, _giveBackWallpaper) = (false, false);
    }

    void EnforceWallpaper(bool on, DateTimeOffset now)
    {
        if (now < _nextEnforce) return;
        if (!Try(() => p.Wallpaper.Enforce(on), on ? "set the wallpaper" : "give the wallpaper back", now, "wallpaper"))
        {
            _nextEnforce = now + ApplyRetry;
            return;
        }
        _state.WallpaperEnforced = on;
        _dirty = true;
        (_showWallpaper, _giveBackWallpaper) = (true, !on);
    }

    void KeepWallpaper(string wanted, DateTimeOffset now, CancellationToken ct)
    {
        if (wanted == _state.AppliedWallpaper || _wallpaperDownload is not null) return;
        // A new image is fetched at once; a failed one is retried after ApplyRetry.
        if (wanted == _wallpaperTried && now < _nextWallpaper) return;
        _wallpaperTried = wanted;
        _nextWallpaper = now + ApplyRetry;
        if (wanted == DefaultWallpaper)
        {
            if (Try(p.Wallpaper.InstallDefault, "put the default wallpaper in place", now, "wallpaper"))
                WallpaperApplied(DefaultWallpaper, now);
        }
        else _wallpaperDownload = Begin(() => p.Server.GetWallpaperAsync(ct));
    }

    void FinishWallpaper(Task<byte[]> download, DateTimeOffset now, CancellationToken ct)
    {
        if (!download.IsCompletedSuccessfully)
        {
            if (ct.IsCancellationRequested) return;
            var error = download.Exception?.GetBaseException().Message ?? "canceled";
            log.LogWarning("Couldn't download the wallpaper: {Error}", error);
            Report("wallpaper", AgentEvent.Create("error", now, ("what", "download the wallpaper"), ("error", error)), now);
            return;
        }
        var image = download.Result;
        var hash = Convert.ToHexStringLower(SHA256.HashData(image));
        if (hash != _wallpaperTried)
        {
            // The server's file changed since the config was built: the next check-in brings its hash.
            log.LogWarning("The wallpaper downloaded doesn't match the config's hash");
            Report("wallpaper", AgentEvent.Create("error", now, ("what", "download the wallpaper"),
                ("error", "the image doesn't match the config's hash")), now);
            return;
        }
        if (Try(() => p.Wallpaper.Install(image), "install the wallpaper", now, "wallpaper")) WallpaperApplied(hash, now);
    }

    void WallpaperApplied(string applied, DateTimeOffset now)
    {
        _state.AppliedWallpaper = applied;
        _dirty = true;
        _showWallpaper = true;
        AddEvent(AgentEvent.Create("wallpaper", now, ("image", applied == DefaultWallpaper ? applied : applied[..16])));
    }

    // --- Language ----------------------------------------------------------------------------

    /// <summary>
    /// Makes the config's language Windows' own, once per change. The first time it downloads the
    /// language, so it runs in the background; a failure is tried again after ApplyRetry. A config
    /// without a language leaves Windows as it is: nothing is undone. It runs only while Windows
    /// Update has nothing to do, and a missing language is installed first, in a run of its own,
    /// so that Windows is never switched while an update waits for its restart (0.9.3).
    /// </summary>
    void RunLanguage(AgentConfig? cfg, DateTimeOffset now, CancellationToken ct)
    {
        if (!_updatesResumed)
        {
            _updatesResumed = true;
            Try(p.Language.ResumeUpdates, "resume Windows Update", now);
        }
        if (_languageSet is { IsCompleted: true } done)
        {
            _languageSet = null;
            if (done.IsCompletedSuccessfully && done.Result is { } waiting)
            {
                if (waiting != _languageWaiting) log.LogInformation("Setting the language once Windows is done: {Busy}", waiting);
                _languageWaiting = waiting;
                _nextLanguage = now + LanguageWait;
            }
            else if (done.IsCompletedSuccessfully)
            {
                _languageWaiting = null;
                _state.AppliedLanguage = _languageTried;
                _dirty = true;
                AddEvent(AgentEvent.Create("language", now, ("language", _languageTried)));
            }
            else if (!ct.IsCancellationRequested)
            {
                var error = done.Exception?.GetBaseException().Message ?? "canceled";
                log.LogWarning("Couldn't set the language: {Error}", error);
                Report("language", AgentEvent.Create("error", now, ("what", "set the language"), ("error", error)), now);
            }
        }
        var wanted = cfg?.Language;
        if (wanted is null || wanted == _state.AppliedLanguage || _languageSet is not null || _updateGet is not null || _updateSearch is not null || ct.IsCancellationRequested) return;
        if (wanted == _languageTried && now < _nextLanguage) return;
        _languageTried = wanted;
        _nextLanguage = now + ApplyRetry;
        if (p.Language.Busy() is { } busy)
        {
            if (busy != _languageWaiting) log.LogInformation("Setting the language once Windows is done: {Busy}", busy);
            _languageWaiting = busy;
            return;
        }
        _languageSet = Begin(() => p.Language.SetAsync(wanted, ct));
    }

    // --- Apps (ADR 0007) ---------------------------------------------------------------------

    /// <summary>
    /// Reads the installed-programs list (the check-in sends it when it changed) and installs the
    /// config's apps one at a time, in the background: download from the server, check the hash,
    /// run silently as SYSTEM. An app already on the PC (put there by hand) is taken as it is,
    /// unless its version is older than the catalog's; one the agent installed is upgraded when the
    /// catalog's installer changes.
    /// </summary>
    void RunApps(AgentConfig? cfg, DateTimeOffset now, CancellationToken ct)
    {
        if (_appInstall is { IsCompleted: true } done)
        {
            _appInstall = null;
            FinishApp(done, now, ct);
        }
        if (now >= _nextInventory)
        {
            _installed = Get(() => p.Apps.List(), _installed, "list installed programs");
            _programs = Get(() => p.Apps.StartMenu(), _programs, "read the Start menu");
            _nextInventory = now + InventoryEvery;
        }
        if (cfg is null || _installed is null || _appInstall is not null || (_updateGet is not null && _updateInstalling) || ct.IsCancellationRequested) return;

        // Apps that left the catalog stay installed: uninstalling isn't supported yet.
        var gone = _state.InstalledApps.Keys.Where(id => !cfg.Apps.Any(a => Same(a.Id, id))).ToList();
        foreach (var id in gone) _state.InstalledApps.Remove(id);
        if (gone.Count > 0) _dirty = true;

        foreach (var app in cfg.Apps)
        {
            var mine = _state.InstalledApps.TryGetValue(app.Id, out var sha);
            if (mine && sha == app.Sha256) continue;
            if (_appRetry.TryGetValue(app.Sha256, out var retry) && now < retry) continue;
            if (!mine && app.Detect is { } key && _installed.FirstOrDefault(i => Same(i.Key, key)) is { } found
                && !AppVersions.IsOlder(found.Version, app.Version))
            {
                AppInstalled(app, "already installed", now);
                continue;
            }
            _appInstalling = app;
            _appInstall = Begin(() => InstallAsync(app, ct));
            AddEvent(AgentEvent.Create("app-installing", now, ("id", app.Id), ("version", app.Version)));
            return;
        }
    }

    /// <summary>Runs in the background: touches no agent state.</summary>
    async Task<int> InstallAsync(AppConfig app, CancellationToken ct)
    {
        var file = p.Apps.InstallerPath(app);
        try
        {
            var got = await p.Server.DownloadAppAsync(app.Sha256, file, ct);
            if (got != app.Sha256) throw new InvalidDataException("the installer doesn't match the config's hash");
            return await p.Apps.RunAsync(app, file, ct);
        }
        finally
        {
            try
            {
                p.Apps.Delete(file);
            }
            catch (Exception e)
            {
                log.LogWarning("Couldn't delete the installer {File}: {Error}", file, e.Message);
            }
        }
    }

    void FinishApp(Task<int> install, DateTimeOffset now, CancellationToken ct)
    {
        var app = _appInstalling!;
        _appInstalling = null;
        _nextInventory = DateTimeOffset.MinValue; // what it installed shows up in the next report
        if (!install.IsCompletedSuccessfully)
        {
            if (ct.IsCancellationRequested) return;
            AppFailed(app, install.Exception?.GetBaseException().Message ?? "canceled", now);
            return;
        }
        // 3010 and 1641: installed, and Windows wants a restart to finish.
        switch (install.Result)
        {
            case 0:
                AppInstalled(app, "installed", now);
                break;
            case 3010 or 1641:
                AppInstalled(app, "installed, restart needed", now);
                break;
            default:
                AppFailed(app, $"the installer exited with code {install.Result}", now);
                break;
        }
    }

    void AppInstalled(AppConfig app, string result, DateTimeOffset now)
    {
        _state.InstalledApps[app.Id] = app.Sha256;
        _dirty = true;
        AddEvent(AgentEvent.Create("app-installed", now, ("id", app.Id), ("version", app.Version), ("result", result)));
    }

    void AppFailed(AppConfig app, string error, DateTimeOffset now)
    {
        _appRetry[app.Sha256] = now + AppRetry;
        log.LogWarning("Couldn't install {App} {Version}: {Error}", app.Id, app.Version, error);
        AddEvent(AgentEvent.Create("app-failed", now, ("id", app.Id), ("version", app.Version), ("error", error)));
    }

    // --- Agent update (ADR 0017) ---------------------------------------------------------------

    /// <summary>
    /// Replaces the agent with the version the server offers, if it's newer: downloads and checks it
    /// in the background, then hands over while nobody is signed in and nothing else is running. The
    /// old version puts itself back if the new one doesn't check in; that comes back here as a failure.
    /// </summary>
    void RunUpdate(AgentConfig? cfg, IReadOnlyList<SessionInfo> sessions, DateTimeOffset now, CancellationToken ct)
    {
        if (!_updateFailureRead)
        {
            _updateFailureRead = true;
            if (Get(() => p.Update.TakeFailure(), null, "read the last update's result") is { } failure)
                UpdateFailed(failure.Version, failure.Sha256, failure.Error, now);
        }
        if (_updateDownload is { IsCompleted: true } done)
        {
            var tried = _updateTried!;
            _updateDownload = null;
            if (done.IsCompletedSuccessfully)
            {
                if (done.Result is { } wrong) UpdateFailed(tried.Version, tried.Sha256, wrong, now);
                else _updateReady = tried.Sha256;
            }
            else if (!ct.IsCancellationRequested)
            {
                // Not the version's fault: the server or the Wi-Fi.
                _nextUpdate = now + AppRetry;
                log.LogWarning("Couldn't download agent {Version}: {Error}", tried.Version,
                    done.Exception?.GetBaseException().Message ?? "canceled");
            }
        }
        if (cfg?.Agent is not { } update || !AppVersions.IsOlder(version, update.Version)
            || _updateDownload is not null || now < _nextUpdate || ct.IsCancellationRequested) return;
        if (_state.FailedUpdates.TryGetValue(update.Sha256, out var failed)
            && (failed.Count > UpdateRetries.Count || now < failed.Retry)) return;

        if (_updateReady != update.Sha256)
        {
            _updateReady = null;
            _updateTried = update;
            _updateDownload = Begin(() => FetchAgentAsync(update, ct));
            return;
        }
        if (!Quiet(sessions)) return;
        // If it doesn't stop this version, something is wrong with the hand-over: download again later.
        _updateReady = null;
        _nextUpdate = now + UpdateRetries[0];
        AddEvent(AgentEvent.Create("agent-updating", now, ("from", version), ("to", update.Version)));
        Try(() => p.Store.Save(_state), "save state", now);
        try
        {
            p.Update.Start(update);
        }
        catch (Exception e)
        {
            UpdateFailed(update.Version, update.Sha256, $"couldn't hand over: {e.Message}", now);
        }
    }

    /// <summary>Runs in the background: touches no agent state. Null when the new exe is good, or what's
    /// wrong with it; throws when it couldn't be fetched.</summary>
    async Task<string?> FetchAgentAsync(AgentUpdateConfig update, CancellationToken ct)
    {
        var got = await p.Server.DownloadAppAsync(update.Sha256, p.Update.NewFile(), ct);
        if (got != update.Sha256) throw new InvalidDataException("the download doesn't match the config's hash");
        try
        {
            p.Update.Check(update);
            return null;
        }
        catch (Exception e)
        {
            return e.Message;
        }
    }

    void UpdateFailed(string to, string sha256, string error, DateTimeOffset now)
    {
        var count = (_state.FailedUpdates.TryGetValue(sha256, out var before) ? before.Count : 0) + 1;
        // Only this file's: an older one is never offered again.
        _state.FailedUpdates = new() { [sha256] = new(count, now + UpdateRetries[Math.Min(count, UpdateRetries.Count) - 1]) };
        _dirty = true;
        log.LogWarning("Agent {Version} didn't work on this PC ({Count}): {Error}", to, count, error);
        AddEvent(AgentEvent.Create("agent-update-failed", now, ("version", to), ("error", error)));
    }

    // --- Activity log (ADR 0008) --------------------------------------------------------------

    void RunActivity(AgentConfig? cfg, IReadOnlyList<SessionInfo> sessions, DateTimeOffset now)
    {
        var activity = cfg?.Activity is { Any: true } on ? on : null;
        var web = activity?.Web == true;
        if (web != _state.WebLogOn && now >= _nextWebLog)
        {
            _nextWebLog = now + ApplyRetry;
            if (Try(() => p.Activity.SetWebLog(web), web ? "start recording DNS lookups" : "stop recording DNS lookups", now, "activity"))
            {
                _state.WebLogOn = web;
                _dirty = true;
            }
        }

        if (activity is null)
        {
            // Off: nothing is kept, not even what the server hasn't got yet.
            _activity.Reset();
            if (_state.PendingActivity.Count > 0)
            {
                _state.PendingActivity.Clear();
                _activitySent.Clear();
                _dirty = true;
            }
            return;
        }
        // A part switched off takes its entries with it.
        var kinds = Kinds(activity);
        if (_state.PendingActivity.RemoveAll(r => !kinds.Contains(r.Kind)) > 0) _dirty = true;

        // Sites only once the DNS log is really on.
        var running = activity with { Web = web && _state.WebLogOn };
        AddActivity(Get(() => _activity.Step(running, sessions, p.Activity, now), [], "track activity"));
    }

    static HashSet<string> Kinds(ActivityConfig a)
    {
        var kinds = new HashSet<string>(StringComparer.Ordinal);
        if (a.Sessions) kinds.UnionWith(["sign-in", "sign-out"]);
        if (a.Apps) kinds.UnionWith(["app-open", "app-close"]);
        if (a.Web) kinds.Add("web");
        return kinds;
    }

    /// <summary>Kept out of the agent's own log, which every admin of the PC can read.</summary>
    void AddActivity(IReadOnlyList<ActivityRecord> records)
    {
        if (records.Count == 0) return;
        _state.PendingActivity.AddRange(records);
        if (_state.PendingActivity.Count > MaxPendingActivity)
            _state.PendingActivity.RemoveRange(0, _state.PendingActivity.Count - MaxPendingActivity);
    }

    // --- Check-in ---------------------------------------------------------------------------

    void BeginCheckIn(IReadOnlyList<SessionInfo> sessions, IReadOnlyList<WifiInterface> interfaces, DateTimeOffset now, CancellationToken ct)
    {
        _checkInSent = _state.PendingEvents.ToList();
        _activitySent = _state.PendingActivity.Take(ActivityPerCheckIn).ToList();
        _resultsSent = _state.PendingResults.Take(5).ToList();
        _checkInWifi = WifiSummary(interfaces);
        // The installed-programs list only when it changed since the server last got it.
        var apps = _installed is null ? null : Json.Fingerprint(_installed);
        _appsSending = apps != _appsAcked ? apps : null;
        var programs = _programs is null ? null : Json.Fingerprint(_programs);
        _programsSending = programs != _programsAcked ? programs : null;
        var updates = _updates is null ? null : Json.Fingerprint(_updates);
        _updatesSending = updates != _updatesAcked ? updates : null;
        var report = new StatusReport
        {
            AgentVersion = version,
            // Not after an update of the agent: the server then sends the whole config again.
            ConfigVersion = _state.ConfigSavedBy == version ? _state.Config?.Version : null,
            Time = now,
            Sessions = sessions,
            Wifi = interfaces.Select(i => new WifiStatus(i.Description, i.SoftwareRadioOn, i.HardwareRadioOn, i.Connected, i.Ssid)).ToList(),
            WifiLocked = _state.LockedSsids is not null,
            SignInLimited = _state.SignInBefore is not null,
            Admins = _adminsNow,
            OfflineMode = OfflineModeOn,
            MaintenanceUntil = _state.MaintenanceUntil,
            Events = _checkInSent,
            Apps = _appsSending is null ? null : _installed,
            Programs = _programsSending is null ? null : _programs,
            Updates = _updatesSending is null ? null : _updates,
            WindowsBuild = Get<string?>(() => p.Updates.Build(), null, "read Windows' build"),
            RestartPending = Get(() => p.Updates.RestartPending(), false, "see whether an update waits for a restart"),
            Activity = _activitySent,
            Results = _resultsSent,
            SshUntil = _sshHostKey is null ? null : _sshRequest?.Until,
            SshHostKey = _sshHostKey,
        };
        _checkIn = Begin(() => p.Server.CheckInAsync(report, ct));
    }

    void FinishCheckIn(DateTimeOffset now, CancellationToken ct)
    {
        var call = _checkIn!;
        _checkIn = null;
        if (!call.IsCompletedSuccessfully)
        {
            if (ct.IsCancellationRequested) return;
            _checkInFailures++;
            _nextCheckIn = now + TimeSpan.FromSeconds(Math.Min(300, 15 << Math.Min(_checkInFailures - 1, 5)));
            log.LogWarning("Check-in failed ({Failures} in a row): {Error}",
                _checkInFailures, call.Exception?.GetBaseException().Message ?? "canceled");
            ContactFailed(call.Exception?.GetBaseException().Message ?? "canceled", now);
            return;
        }

        var response = call.Result;
        ContactBack(now);
        _checkInFailures = 0;
        if (!_checkedIn && Try(() =>
            {
                if (p.Update.CheckedIn(version)) AddEvent(AgentEvent.Create("agent-updated", now, ("version", version)));
            }, "record the check-in", now)) _checkedIn = true;
        var sentIds = _checkInSent.Select(e => e.Id).ToHashSet();
        if (_state.PendingEvents.RemoveAll(e => sentIds.Contains(e.Id)) > 0) _dirty = true;
        var sentActivity = _activitySent.Select(r => r.Id).ToHashSet();
        _state.PendingActivity.RemoveAll(r => sentActivity.Contains(r.Id));
        if (_resultsSent.Count > 0 && _state.PendingResults.RemoveAll(_resultsSent.Contains) > 0) _dirty = true;
        if (_appsSending is not null) _appsAcked = _appsSending;
        if (_programsSending is not null) _programsAcked = _programsSending;
        if (_updatesSending is not null) _updatesAcked = _updatesSending;
        if (response.Config is { } config) ApplyConfig(config, now);
        // First, because a refused command asks for a check-in of its own right away.
        _nextCheckIn = now + TimeSpan.FromSeconds(Math.Clamp(response.NextSeconds ?? _state.Config?.CheckInSeconds ?? 30, 3, 3600));
        foreach (var command in response.Commands) RunCommand(command, now);
    }

    void ApplyConfig(AgentConfig config, DateTimeOffset now)
    {
        var errors = ConfigRules.Validate(config);
        if (errors.Count > 0)
        {
            if (_rejectedVersion != config.Version)
            {
                _rejectedVersion = config.Version;
                AddEvent(AgentEvent.Create("config-rejected", now, ("version", config.Version), ("errors", string.Join("; ", errors))));
            }
            return;
        }
        // A fresh install has no config at startup, so its startup wipe never ran: run it now.
        if (config.Wipe is { Enabled: true } && _state.Config?.Wipe is not { Enabled: true })
        {
            _wipePendingSince ??= now;
            _nextWipe = DateTimeOffset.MinValue;
        }
        _state.Config = config;
        _state.ConfigSavedBy = version;
        _dirty = true;
        _nextWifiApply = _nextVeyonApply = DateTimeOffset.MinValue;
        log.LogInformation("Config {Version} applied", config.Version);
    }

    void RunCommand(AgentCommand command, DateTimeOffset now)
    {
        switch (command.Kind)
        {
            case "maintenance":
                var until = command.Until ?? now.AddHours(1);
                _state.MaintenanceUntil = until > now + MaxMaintenance ? now + MaxMaintenance : until;
                break;
            case "end-maintenance":
                _state.MaintenanceUntil = null;
                break;
            case "wipe":
                _wipePendingSince ??= now;
                _nextWipe = DateTimeOffset.MinValue;
                break;
            case "run":
                QueueCommand(command, _state.Config, now);
                return;
            case "ssh-open":
                OpenSsh(command, _state.Config, now);
                return;
            case "ssh-close":
                if (SshBusy) _sshCloseWanted = true;
                return;
            default:
                AddEvent(AgentEvent.Create("unknown-command", now, ("kind", command.Kind)));
                return;
        }
        _dirty = true;
        AddEvent(AgentEvent.Create("command", now, ("id", command.Id), ("kind", command.Kind)));
    }

    // --- Helpers ----------------------------------------------------------------------------

    void AddEvent(AgentEvent e)
    {
        log.LogInformation("Event {Kind} {Data}", e.Kind, string.Join(", ", e.Data.Select(d => $"{d.Key}={d.Value}")));
        _state.PendingEvents.Add(e);
        if (_state.PendingEvents.Count > MaxPendingEvents)
            _state.PendingEvents.RemoveRange(0, _state.PendingEvents.Count - MaxPendingEvents);
        _dirty = true;
    }

    /// <summary>Adds an event at most once per <see cref="ReportEvery"/> for the same key.</summary>
    void Report(string key, AgentEvent e, DateTimeOffset now)
    {
        if (_reported.TryGetValue(key, out var at) && now - at < ReportEvery) return;
        _reported[key] = now;
        AddEvent(e);
    }

    bool Try(Action action, string what, DateTimeOffset now, string? reportKey = null)
    {
        try
        {
            action();
            return true;
        }
        catch (Exception e)
        {
            log.LogWarning("Couldn't {What}: {Error}", what, e.Message);
            if (reportKey is not null)
                Report(reportKey, AgentEvent.Create("error", now, ("what", what), ("error", e.Message)), now);
            return false;
        }
    }

    T Get<T>(Func<T> read, T fallback, string what)
    {
        try
        {
            return read();
        }
        catch (Exception e)
        {
            log.LogWarning("Couldn't {What}: {Error}", what, e.Message);
            return fallback;
        }
    }
}
