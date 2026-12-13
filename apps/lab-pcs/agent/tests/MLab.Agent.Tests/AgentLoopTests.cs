using Microsoft.Extensions.Logging.Abstractions;
using Microsoft.Extensions.Time.Testing;
using MLab.Agent.Core;

namespace MLab.Agent.Tests;

public class AgentLoopTests
{
    const string Pc = "LAB1-PC07";
    const string Machine = "S-1-5-21-111-222-333";
    const string StudentSid = "S-1-5-21-900-800-700-1105";
    const string AdminSid = "S-1-5-21-900-800-700-1110";
    static readonly Guid If = Guid.NewGuid();

    static readonly AgentConfig Config = new()
    {
        Version = "v1",
        Offline = new OfflineConfig { Secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", Room = "lab-1" },
        Wifi = new WifiConfig { Ssid = "Okul", Key = "synthetic-pass-123" },
        Wipe = new WipeConfig { Keep = [@"MLAB\yonetici"] },
    };

    sealed class Fakes
    {
        public readonly FakeTimeProvider Time = new(DateTimeOffset.FromUnixTimeSeconds(1765000000));
        public readonly FakeDc Dc = new();
        public readonly FakeSessions Sessions = new();
        public readonly FakeAccount Account = new();
        public readonly FakeProfiles Profiles = new();
        public readonly FakeWifi Wifi = new();
        public readonly FakeVeyon Veyon = new();
        public readonly FakeServer Server = new();
        public readonly FakeStore Store = new();
        public readonly AgentLoop Loop;

        public Fakes(AgentConfig? saved = null)
        {
            Store.State.Config = saved;
            Loop = new AgentLoop(new Platform(Pc, Dc, Sessions, Account, Profiles, Wifi, Veyon, Server, Store),
                NullLogger.Instance, Time, "0.1.0") { WakeSettle = TimeSpan.Zero };
            Loop.Start();
        }

        public Task Steps(int count, int secondsApart = 5)
        {
            for (var i = 0; i < count; i++)
            {
                Loop.Step(CancellationToken.None);
                Time.Advance(TimeSpan.FromSeconds(secondsApart));
            }
            return Task.CompletedTask;
        }

        public IEnumerable<string> PendingKinds => Loop.State.PendingEvents.Select(e => e.Kind);
    }

    [Fact]
    public async Task Takes_its_config_from_the_first_check_in_and_saves_it()
    {
        var f = new Fakes();
        f.Server.Responses.Enqueue(new CheckInResponse { Config = Config });
        await f.Steps(1);
        Assert.Equal("v1", f.Loop.State.Config?.Version);
        Assert.Equal("v1", f.Store.State.Config?.Version);
        Assert.Null(f.Server.Reports[0].ConfigVersion);
    }

    [Fact]
    public async Task Rejects_a_bad_config_and_keeps_the_old_one()
    {
        var f = new Fakes(Config);
        var bad = Config with { Version = "v2", Wifi = Config.Wifi! with { Ssid = "x\"y" } };
        f.Server.Responses.Enqueue(new CheckInResponse { Config = bad });
        f.Server.Responses.Enqueue(new CheckInResponse { Config = bad });
        await f.Steps(8);
        Assert.Equal("v1", f.Loop.State.Config?.Version);
        Assert.Equal(1, f.Server.Reports.SelectMany(r => r.Events).Count(e => e.Kind == "config-rejected"));
    }

    [Fact]
    public async Task Locks_the_wifi_only_once_the_pc_is_on_the_school_network()
    {
        var f = new Fakes(Config);
        f.Wifi.Ifaces = [new WifiInterface(If, "Wi-Fi", true, true, true, "EvAgi")];
        await f.Steps(3);
        Assert.Single(f.Wifi.Profiles);
        Assert.Null(f.Wifi.Filters);
        Assert.Empty(f.Wifi.Connects); // no watchdog before the lock

        f.Wifi.Ifaces = [new WifiInterface(If, "Wi-Fi", true, true, true, "Okul")];
        await f.Steps(1);
        Assert.Equal(["Okul"], f.Wifi.Filters);
        Assert.Contains("wifi-locked", f.Server.Reports.SelectMany(r => r.Events).Select(e => e.Kind).Concat(f.PendingKinds));

        f.Wifi.Ifaces = [new WifiInterface(If, "Wi-Fi", false, true, false, null)];
        await f.Steps(1);
        Assert.Equal([If], f.Wifi.RadioOns);
        Assert.Single(f.Wifi.Profiles); // written once
    }

    [Fact]
    public async Task A_hanging_check_in_never_holds_up_the_wifi()
    {
        var f = new Fakes(Config);
        f.Wifi.Ifaces = [new WifiInterface(If, "Wi-Fi", true, true, true, "Okul")];
        await f.Steps(1); // locked
        f.Server.Hang = new TaskCompletionSource<CheckInResponse>();
        f.Time.Advance(TimeSpan.FromSeconds(30));
        await f.Steps(1); // a check-in is now in flight, and stays there

        f.Wifi.Ifaces = [new WifiInterface(If, "Wi-Fi", false, true, false, null)];
        await f.Steps(1);
        Assert.Equal([If], f.Wifi.RadioOns);
        Assert.Equal(2, f.Server.Attempts); // no second call while one is in flight

        f.Server.Hang.SetResult(new CheckInResponse
        {
            Commands = [new AgentCommand { Id = "c1", Kind = "maintenance", Until = f.Time.GetUtcNow().AddMinutes(30) }],
        });
        await f.Steps(1);
        Assert.NotNull(f.Loop.State.MaintenanceUntil); // picked up by the next step
    }

    [Fact]
    public async Task A_wifi_change_runs_a_step_before_the_next_tick()
    {
        var f = new Fakes(Config);
        using var stop = new CancellationTokenSource();
        var run = f.Loop.RunAsync(stop.Token);
        Assert.Equal(1, f.Sessions.Lists); // the first step runs straight away
        Assert.NotNull(f.Wifi.Changed);

        f.Wifi.Changed!(); // as a WLAN notification would, without the clock moving
        await Eventually(() => f.Sessions.Lists == 2);

        await stop.CancelAsync();
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => run);
        Assert.Null(f.Wifi.Changed); // unsubscribed
    }

    static async Task Eventually(Func<bool> condition)
    {
        var until = DateTime.UtcNow.AddSeconds(5);
        while (!condition())
        {
            if (DateTime.UtcNow > until) throw new TimeoutException("condition never became true");
            await Task.Delay(10);
        }
    }

    [Fact]
    public async Task Maintenance_pauses_the_watchdog()
    {
        var f = new Fakes(Config);
        f.Wifi.Ifaces = [new WifiInterface(If, "Wi-Fi", true, true, true, "Okul")];
        f.Server.Responses.Enqueue(new CheckInResponse
        {
            Commands = [new AgentCommand { Id = "c1", Kind = "maintenance", Until = f.Time.GetUtcNow().AddMinutes(30) }],
        });
        await f.Steps(1);
        f.Wifi.Ifaces = [new WifiInterface(If, "Wi-Fi", false, true, false, null)];
        await f.Steps(3);
        Assert.Empty(f.Wifi.RadioOns);

        f.Time.Advance(TimeSpan.FromMinutes(31));
        await f.Steps(1);
        Assert.Equal([If], f.Wifi.RadioOns);
    }

    [Fact]
    public async Task Opens_the_room_when_the_dc_is_gone_and_closes_it_after()
    {
        var f = new Fakes(Config);
        f.Dc.Reachable = false;
        await f.Steps(30); // 150 s
        Assert.True(f.Loop.OfflineModeOn);
        Assert.True(f.Account.Enabled);
        Assert.Matches("^Lab[0-9]{6}$", f.Account.Password);
        Assert.Contains("offline-mode-on", f.Server.Reports.SelectMany(r => r.Events).Select(e => e.Kind).Concat(f.PendingKinds));

        f.Dc.Reachable = true;
        await f.Steps(12);
        Assert.False(f.Loop.OfflineModeOn);
        Assert.False(f.Account.Enabled);
        Assert.DoesNotMatch("^Lab[0-9]{6}$", f.Account.Password);
    }

    [Fact]
    public async Task Wipes_a_student_profile_after_logoff_once_windows_lets_go_of_it()
    {
        var f = new Fakes(Config);
        f.Profiles.Resolve[@"MLAB\yonetici"] = AdminSid;
        f.Sessions.Current = [new SessionInfo(2, "MLAB", "25-1409", "active")];
        f.Profiles.Current = [new(StudentSid, @"C:\Users\25-1409", true, false), new(AdminSid, @"C:\Users\yonetici", false, false)];
        await f.Steps(2);
        Assert.Empty(f.Profiles.Deleted);

        f.Sessions.Current = [];
        await f.Steps(1); // still loaded right after the logoff
        Assert.Empty(f.Profiles.Deleted);

        f.Profiles.Current = [new(StudentSid, @"C:\Users\25-1409", false, false), new(AdminSid, @"C:\Users\yonetici", false, false)];
        await f.Steps(7); // the retry comes 30 s later
        Assert.Equal([StudentSid], f.Profiles.Deleted);
    }

    [Fact]
    public async Task A_fresh_install_wipes_once_its_first_config_arrives()
    {
        var f = new Fakes(saved: null);
        f.Profiles.Resolve[@"MLAB\yonetici"] = AdminSid;
        f.Profiles.Current = [new(StudentSid, @"C:\Users\25-1409", false, false)];
        f.Server.Fail = true;
        await f.Steps(2); // no config yet: nothing to go on
        Assert.Empty(f.Profiles.Deleted);

        f.Server.Fail = false;
        f.Server.Responses.Enqueue(new CheckInResponse { Config = Config });
        f.Time.Advance(TimeSpan.FromSeconds(30));
        await f.Steps(2);
        Assert.Equal([StudentSid], f.Profiles.Deleted);
    }

    [Fact]
    public async Task Never_wipes_with_an_unresolved_keep_list()
    {
        var f = new Fakes(Config);
        f.Dc.Reachable = false;
        f.Profiles.Current = [new(StudentSid, @"C:\Users\25-1409", false, false), new(AdminSid, @"C:\Users\yonetici", false, false)];
        await f.Steps(2);
        Assert.Empty(f.Profiles.Deleted);
        Assert.Contains("wipe-skipped", f.Server.Reports.SelectMany(r => r.Events).Select(e => e.Kind).Concat(f.PendingKinds));
    }

    [Fact]
    public async Task Keeps_events_until_the_server_has_them_and_backs_off()
    {
        var f = new Fakes(Config);
        f.Server.Fail = true;
        f.Dc.Reachable = false;
        await f.Steps(30);
        Assert.Contains("offline-mode-on", f.PendingKinds);
        // 15 s, then 30 s, then 60 s apart: 4 attempts in 150 s, not 30.
        Assert.Equal(4, f.Server.Attempts);

        f.Server.Fail = false;
        f.Time.Advance(TimeSpan.FromMinutes(5));
        await f.Steps(1);
        Assert.Empty(f.PendingKinds);
        Assert.Contains("offline-mode-on", f.Server.Reports.Last().Events.Select(e => e.Kind));
    }

    [Fact]
    public async Task Applies_veyon_config_once_per_version()
    {
        var f = new Fakes(Config with { Veyon = new VeyonConfig { Version = "k1", Config = "{}" } });
        f.Veyon.Installed = true;
        await f.Steps(3);
        Assert.Equal(["k1"], f.Veyon.Applied);
    }

    // --- Fakes -------------------------------------------------------------------------------

    sealed class FakeDc : IDcProbe
    {
        public bool Reachable = true;
        public Task<bool> IsReachableAsync(CancellationToken ct) => Task.FromResult(Reachable);
    }

    sealed class FakeSessions : ISessionSource
    {
        public IReadOnlyList<SessionInfo> Current = [];
        public int Lists;

        public IReadOnlyList<SessionInfo> List()
        {
            Lists++;
            return Current;
        }
    }

    sealed class FakeAccount : IOfflineAccount
    {
        public bool Exists, Enabled;
        public string Password = "";
        public void Ensure(string name) => Exists = true;
        public void Enable(string name, string password) => (Enabled, Password) = (true, password);
        public void SetPassword(string name, string password) => Password = password;
        public void Disable(string name) => (Enabled, Password) = (false, Passwords.Random());
        public string? Sid(string name) => Exists ? Machine + "-1002" : null;
    }

    sealed class FakeProfiles : IProfileStore
    {
        public IReadOnlyList<ProfileInfo> Current = [];
        public readonly Dictionary<string, string> Resolve = [];
        public readonly List<string> Deleted = [];
        public string? DomainSid => "S-1-5-21-900-800-700";
        public IReadOnlyList<ProfileInfo> List() => Current.Where(p => !Deleted.Contains(p.Sid)).ToList();
        public void Delete(string sid) => Deleted.Add(sid);
        public string? ResolveSid(string account) => Resolve.GetValueOrDefault(account);
    }

    sealed class FakeWifi : IWifi
    {
        public IReadOnlyList<WifiInterface> Ifaces = [];
        public readonly List<string> Profiles = [];
        public IReadOnlyList<string>? Filters;
        public readonly List<Guid> RadioOns = [];
        public readonly List<string> Connects = [];
        public IReadOnlyList<WifiInterface> Interfaces() => Ifaces;
        public void SetProfile(string profileXml) => Profiles.Add(profileXml);
        public void SetFilters(IReadOnlyList<string> allowed, IReadOnlyList<string>? previous) => Filters = allowed;
        public void ClearFilters(IReadOnlyList<string> previous) => Filters = null;
        public void RadioOn(Guid iface) => RadioOns.Add(iface);
        public void Connect(Guid iface, string profile) => Connects.Add(profile);
        public Action? Changed;
        public IDisposable WatchChanges(Action changed)
        {
            Changed = changed;
            return new Unwatch(this);
        }

        sealed class Unwatch(FakeWifi wifi) : IDisposable
        {
            public void Dispose() => wifi.Changed = null;
        }
    }

    sealed class FakeVeyon : IVeyon
    {
        public bool Installed { get; set; }
        public readonly List<string> Applied = [];
        public void Apply(VeyonConfig config) => Applied.Add(config.Version);
    }

    sealed class FakeServer : IServerClient
    {
        public readonly Queue<CheckInResponse> Responses = new();
        public readonly List<StatusReport> Reports = [];
        public bool Fail;
        public int Attempts;
        /// <summary>Set to make check-ins hang until it's completed, like an unreachable server.</summary>
        public TaskCompletionSource<CheckInResponse>? Hang;

        public Task<CheckInResponse> CheckInAsync(StatusReport report, CancellationToken ct)
        {
            Attempts++;
            if (Hang is not null) return Hang.Task;
            if (Fail) throw new HttpRequestException("server down");
            Reports.Add(report);
            return Task.FromResult(Responses.TryDequeue(out var r) ? r : new CheckInResponse());
        }
    }

    sealed class FakeStore : IStateStore
    {
        public AgentState State = new();
        public AgentState Load() => State;
        public void Save(AgentState state) => State = state;
    }
}
