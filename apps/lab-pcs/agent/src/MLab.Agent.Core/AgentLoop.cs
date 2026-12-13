using Microsoft.Extensions.Logging;

namespace MLab.Agent.Core;

/// <summary>
/// The agent's main loop (ADR 0006). Every tick it looks at sessions, DC reachability and Wi-Fi,
/// drives the offline unlock, the profile wipe, the Wi-Fi lock and Veyon's config, and checks in
/// with the server when due. Each part fails on its own: one broken feature never stops the rest.
/// </summary>
public sealed class AgentLoop(Platform p, ILogger log, TimeProvider time, string version)
{
    public const int MaxPendingEvents = 500;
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

    public TimeSpan TickInterval { get; init; } = TimeSpan.FromSeconds(5);
    public TimeSpan ProbeInterval { get; init; } = TimeSpan.FromSeconds(15);
    public TimeSpan WipeRetry { get; init; } = TimeSpan.FromSeconds(30);
    public TimeSpan WipeGiveUp { get; init; } = TimeSpan.FromMinutes(10);
    public TimeSpan ApplyRetry { get; init; } = TimeSpan.FromMinutes(5);

    public AgentState State => _state;
    public bool OfflineModeOn => _offline.Phase == OfflinePhase.Offline;

    /// <summary>Loads the saved state and schedules the startup wipe.</summary>
    public void Start()
    {
        _state = p.Store.Load();
        _wipePendingSince = time.GetUtcNow();
    }

    public async Task RunAsync(CancellationToken ct)
    {
        Start();
        using var timer = new PeriodicTimer(TickInterval, time);
        do
        {
            try
            {
                await StepAsync(ct);
            }
            catch (Exception e) when (!ct.IsCancellationRequested)
            {
                log.LogError(e, "Agent step failed");
            }
        } while (await timer.WaitForNextTickAsync(ct));
    }

    public async Task StepAsync(CancellationToken ct)
    {
        var now = time.GetUtcNow();
        var cfg = _state.Config;
        var sessions = Get(() => p.Sessions.List(), [], "list sessions");
        TrackSessions(sessions, cfg, now);

        if (now >= _nextProbe)
        {
            _dcReachable = await p.Dc.IsReachableAsync(ct);
            _nextProbe = now + ProbeInterval;
        }

        RunOffline(cfg, now);
        RunWipe(cfg, now);
        var interfaces = Get(() => p.Wifi.Interfaces(), [], "list Wi-Fi interfaces");
        RunWifi(cfg, interfaces, now);
        RunVeyon(cfg, now);
        if (now >= _nextCheckIn) await CheckInAsync(sessions, interfaces, now, ct);

        if (_dirty && Try(() => p.Store.Save(_state), "save state", now)) _dirty = false;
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
        if (cfg?.Wipe is not { Enabled: true } wipe)
        {
            _wipePendingSince = null;
            return;
        }
        _nextWipe = now + WipeRetry;

        var keep = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var unresolved = new List<string>();
        foreach (var account in wipe.Keep)
        {
            var sid = _dcReachable ? Get(() => p.Profiles.ResolveSid(account), null, $"resolve {account}") : null;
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

        var machineSid = Get(() => p.Profiles.MachineSid, "", "read the machine SID");
        var offlineName = cfg.Offline?.Account ?? _state.OfflineAccount;
        var offlineSid = offlineName is null ? null : Get(() => p.Account.Sid(offlineName), null, "read the offline account SID");
        var profiles = Get<IReadOnlyList<ProfileInfo>?>(() => p.Profiles.List(), null, "list profiles");
        if (profiles is null || machineSid.Length == 0) return;

        var plan = ProfileWipe.Plan(profiles, machineSid, keep, offlineSid);
        int deleted = 0, failed = 0;
        foreach (var profile in plan.Delete)
        {
            if (Try(() => p.Profiles.Delete(profile.Sid), $"delete the profile {profile.LocalPath}", now)) deleted++;
            else failed++;
        }
        if (deleted + failed > 0)
            AddEvent(AgentEvent.Create("wipe", now, ("deleted", deleted.ToString()), ("failed", failed.ToString())));

        // Loaded profiles beyond the signed-in users are still unloading after a logoff: come back for them.
        var waiting = plan.Busy > _domainSessions;
        if (failed == 0 && !waiting)
            _wipePendingSince = null;
        else if (now - _wipePendingSince >= WipeGiveUp)
        {
            _wipePendingSince = null;
            if (failed > 0) AddEvent(AgentEvent.Create("wipe-gave-up", now, ("failed", failed.ToString())));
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
        if (cfg?.Veyon is not { } veyon || veyon.Version == _state.AppliedVeyonVersion || now < _nextVeyonApply) return;
        _nextVeyonApply = now + ApplyRetry;
        if (!Get(() => p.Veyon.Installed, false, "check for Veyon")) return;
        if (Try(() => p.Veyon.Apply(veyon), "apply the Veyon config", now, "veyon"))
        {
            _state.AppliedVeyonVersion = veyon.Version;
            _dirty = true;
            AddEvent(AgentEvent.Create("veyon-config", now, ("version", veyon.Version)));
        }
    }

    // --- Check-in ---------------------------------------------------------------------------

    async Task CheckInAsync(
        IReadOnlyList<SessionInfo> sessions, IReadOnlyList<WifiInterface> interfaces, DateTimeOffset now, CancellationToken ct)
    {
        var sent = _state.PendingEvents.ToList();
        var report = new StatusReport
        {
            AgentVersion = version,
            ConfigVersion = _state.Config?.Version,
            Time = now,
            Sessions = sessions,
            Wifi = interfaces.Select(i => new WifiStatus(i.Description, i.SoftwareRadioOn, i.HardwareRadioOn, i.Connected, i.Ssid)).ToList(),
            WifiLocked = _state.LockedSsids is not null,
            OfflineMode = OfflineModeOn,
            MaintenanceUntil = _state.MaintenanceUntil,
            Events = sent,
        };

        CheckInResponse response;
        try
        {
            response = await p.Server.CheckInAsync(report, ct);
        }
        catch (Exception e) when (!ct.IsCancellationRequested)
        {
            _checkInFailures++;
            _nextCheckIn = now + TimeSpan.FromSeconds(Math.Min(300, 15 << Math.Min(_checkInFailures - 1, 5)));
            log.LogWarning("Check-in failed ({Failures} in a row): {Error}", _checkInFailures, e.Message);
            return;
        }

        _checkInFailures = 0;
        var sentIds = sent.Select(e => e.Id).ToHashSet();
        if (_state.PendingEvents.RemoveAll(e => sentIds.Contains(e.Id)) > 0) _dirty = true;
        if (response.Config is { } config) ApplyConfig(config, now);
        foreach (var command in response.Commands) RunCommand(command, now);
        _nextCheckIn = now + TimeSpan.FromSeconds(_state.Config?.CheckInSeconds ?? 30);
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
