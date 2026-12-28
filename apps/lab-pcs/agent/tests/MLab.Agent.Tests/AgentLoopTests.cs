using Microsoft.Extensions.Logging.Abstractions;
using Microsoft.Extensions.Time.Testing;
using MLab.Agent.Core;

namespace MLab.Agent.Tests;

public partial class AgentLoopTests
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
        public readonly FakeShared Shared = new();
        public readonly FakeWallpaper Wallpaper = new();
        public readonly FakeApps Apps = new();
        public readonly FakeActivity Activity = new();
        public readonly FakeLanguage Language = new();
        public readonly FakeUpdate Update = new();
        public readonly FakeUpdates Updates = new();
        public readonly FakeRecovery Recovery = new();
        public readonly FakeSignIn SignIn = new();
        public readonly FakeAdmins Admins = new();
        public readonly FakeLog Log = new();
        public readonly FakeShell Shell = new();
        public readonly FakeSsh Ssh = new();
        public readonly FakePower Power = new();
        public readonly AgentLoop Loop;
        public bool ShuttingDown;

        public Fakes(AgentConfig? saved = null, Action<AgentState>? before = null)
        {
            Store.State.Config = saved;
            before?.Invoke(Store.State);
            Wifi.Account = Account;
            Loop = new AgentLoop(new Platform(Pc, Dc, Sessions, Account, Profiles, Wifi, Veyon, Server, Store, Shared, Wallpaper, Apps, Activity, Language, Update, Updates, Recovery, SignIn, Admins, Log, Shell, Ssh, Power),
                NullLogger.Instance, Time, "0.1.0") { WakeSettle = TimeSpan.Zero, UpdateSearchDelay = TimeSpan.Zero, SystemShutdown = () => ShuttingDown };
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

    // --- Shared folders -----------------------------------------------------------------

    const string OtherStudentSid = "S-1-5-21-900-800-700-1106";
    static readonly IReadOnlySet<string> StudentGroups = SharedFolders.StudentGroups("S-1-5-21-900-800-700");

    static Fakes WithStudentLeftovers(AgentConfig cfg)
    {
        var f = new Fakes(cfg);
        f.Profiles.Resolve[@"MLAB\yonetici"] = AdminSid;
        f.Shared.Tree
            .File(@"C:\ProgramData\game.exe", StudentSid)
            .File(@"C:\ProgramData\admin-notes.txt", AdminSid)
            .Dir(@"C:\ProgramData\Vendor", FakeTree.Writable, owner: FakeTree.Admins)
            .File(@"C:\ProgramData\Vendor\cheat.dll", OtherStudentSid)
            .Dir(@"C:\Users\Public\Documents", FakeTree.Writable)
            .File(@"C:\Users\Public\Documents\answers.txt", OtherStudentSid);
        return f;
    }

    static IEnumerable<AgentEvent> Events(Fakes f) => f.Server.Reports.SelectMany(r => r.Events).Concat(f.Store.State.PendingEvents);
    static AgentEvent Single(Fakes f, string kind) => Events(f).Single(e => e.Kind == kind);

    [Fact]
    public async Task After_the_startup_wipe_the_shared_folders_are_closed_and_swept()
    {
        var f = WithStudentLeftovers(Config);
        await f.Steps(1);
        foreach (var folder in f.Shared.CloseRoots)
        {
            Assert.False(SharedFolders.StudentsCanCreate(f.Shared.Tree[folder].Acl, StudentGroups));
            Assert.Equal("D:before " + folder, f.Store.State.ClosedFolders[folder]);
        }
        Assert.Equal(3, Events(f).Count(e => e.Kind == "shared-closed"));

        await Eventually(() => f.Shared.Tree.Deleted.Count == 3);
        await f.Steps(1);
        Assert.True(f.Shared.Tree.Exists(@"C:\ProgramData\admin-notes.txt"));
        var sweep = Single(f, "shared-sweep");
        Assert.Equal(("3", "0", "0"), (sweep.Data["deleted"], sweep.Data["failed"], sweep.Data["tasks-removed"]));
    }

    [Fact]
    public async Task Turning_the_cleanup_off_puts_the_permissions_back()
    {
        var f = WithStudentLeftovers(Config);
        await f.Steps(1);
        Assert.Equal(3, f.Store.State.ClosedFolders.Count);

        f.Server.Responses.Enqueue(new CheckInResponse { Config = Config with { Version = "v2", Wipe = Config.Wipe! with { Shared = false } } });
        f.Time.Advance(TimeSpan.FromSeconds(30));
        await f.Steps(3);
        Assert.Equal(3, f.Shared.Restored.Count);
        Assert.Equal("D:before C:\\ProgramData", f.Shared.Restored[@"C:\ProgramData"]);
        Assert.Empty(f.Store.State.ClosedFolders);
        Assert.Equal(3, Events(f).Count(e => e.Kind == "shared-reopened"));
    }

    [Fact]
    public async Task Turning_the_cleanup_on_waits_for_the_next_wipe()
    {
        var f = WithStudentLeftovers(Config with { Wipe = Config.Wipe! with { Shared = false } });
        await f.Steps(1); // the startup wipe, with the cleanup off

        // A student signs in, then the cleanup is turned on: their session is left alone.
        f.Sessions.Current = [new SessionInfo(2, "MLAB", "25-1105", "active")];
        f.Profiles.Current = [new(StudentSid, @"C:\Users\25-1105", true, false)];
        f.Server.Responses.Enqueue(new CheckInResponse { Config = Config with { Version = "v2" } });
        f.Time.Advance(TimeSpan.FromSeconds(30));
        await f.Steps(3);
        Assert.Empty(f.Store.State.ClosedFolders);
        Assert.Empty(f.Shared.Tree.Deleted);

        // The wipe after they sign out closes the folders and sweeps.
        f.Sessions.Current = [];
        f.Profiles.Current = [new(StudentSid, @"C:\Users\25-1105", false, false)];
        await f.Steps(2);
        Assert.Equal(3, f.Store.State.ClosedFolders.Count);
        await Eventually(() => f.Shared.Tree.Deleted.Count == 3);
    }

    [Fact]
    public async Task Keep_paths_are_neither_closed_nor_swept()
    {
        var f = WithStudentLeftovers(Config with { Wipe = Config.Wipe! with { KeepPaths = [@"C:\ProgramData"] } });
        await f.Steps(1);
        Assert.Equal(SharedFoldersTests.ProgramData, f.Shared.Tree[@"C:\ProgramData"].Acl);
        Assert.False(f.Store.State.ClosedFolders.ContainsKey(@"C:\ProgramData"));

        await Eventually(() => f.Shared.Tree.Deleted.Count == 1);
        await f.Steps(1);
        Assert.Equal([@"C:\Users\Public\Documents\answers.txt"], f.Shared.Tree.Deleted);
    }

    [Fact]
    public async Task A_signed_in_students_things_are_left_alone()
    {
        var f = WithStudentLeftovers(Config);
        f.Sessions.Current = [new SessionInfo(2, "MLAB", "25-1105", "active")];
        f.Profiles.Current = [new(StudentSid, @"C:\Users\25-1105", true, false)];
        await f.Steps(1);
        await Eventually(() => f.Shared.Tree.Deleted.Count == 2);
        await f.Steps(1);
        Assert.True(f.Shared.Tree.Exists(@"C:\ProgramData\game.exe"));
    }

    [Fact]
    public async Task Removes_scheduled_tasks_that_run_as_a_student()
    {
        var f = WithStudentLeftovers(Config);
        f.Shared.TaskList = [new(@"\StudentTask", StudentSid), new(@"\AdminTask", AdminSid), new(@"\Microsoft\Windows\Defrag", null)];
        await f.Steps(1);
        await Eventually(() => f.Shared.DeletedTasks.Count == 1);
        await f.Steps(1);
        Assert.Equal([@"\StudentTask"], f.Shared.DeletedTasks);
        Assert.Equal("1", Single(f, "shared-sweep").Data["tasks-removed"]);
    }

    [Fact]
    public async Task Without_the_keep_list_nothing_outside_the_profiles_is_touched_either()
    {
        var f = WithStudentLeftovers(Config);
        f.Profiles.Resolve.Clear();
        await f.Steps(3);
        await Task.Delay(50);
        Assert.Empty(f.Store.State.ClosedFolders);
        Assert.Empty(f.Shared.Tree.Deleted);
        Assert.Equal(SharedFoldersTests.DriveRoot, f.Shared.Tree[@"C:\"].Acl);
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
    public async Task Syncs_the_clock_when_the_dc_answers_after_start_or_an_outage()
    {
        var f = new Fakes(Config);
        await f.Steps(2);
        Assert.Equal(1, f.Dc.ClockSyncs); // the first answer after start

        await f.Steps(12); // 60 s, still up
        Assert.Equal(1, f.Dc.ClockSyncs);

        f.Dc.Reachable = false;
        await f.Steps(12);
        Assert.Equal(1, f.Dc.ClockSyncs);
        f.Dc.Reachable = true;
        await f.Steps(6);
        Assert.Equal(2, f.Dc.ClockSyncs); // back after an outage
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
    public async Task Stopping_closes_the_offline_account()
    {
        var f = new Fakes(Config);
        f.Dc.Reachable = false;
        await f.Steps(30);
        Assert.True(f.Account.Enabled);

        f.Loop.Stop();
        Assert.False(f.Account.Enabled);
        Assert.DoesNotMatch("^Lab[0-9]{6}$", f.Account.Password);
        var saved = f.Store.State.PendingEvents.Single(e => e.Kind == "offline-mode-off");
        Assert.Equal("agent stopped", saved.Data["reason"]);
        var stopped = f.Store.State.PendingEvents.Single(e => e.Kind == "agent-stopped");
        Assert.Equal("service stop", stopped.Data["reason"]);
        Assert.Equal("closed", stopped.Data["offline-account"]);
    }

    [Fact]
    public async Task Stopping_leaves_a_lesson_in_progress_alone()
    {
        var f = new Fakes(Config);
        f.Dc.Reachable = false;
        await f.Steps(30);
        f.Sessions.Current = [new SessionInfo(3, Pc, "ogrenci", "active")];

        f.Loop.Stop();
        Assert.True(f.Account.Enabled);
        Assert.Equal("left open: in use",
            f.Store.State.PendingEvents.Single(e => e.Kind == "agent-stopped").Data["offline-account"]);
    }

    [Fact]
    public async Task At_shutdown_the_offline_account_closes_even_with_a_session_listed()
    {
        var f = new Fakes(Config);
        f.Dc.Reachable = false;
        await f.Steps(30);
        f.Sessions.Current = [new SessionInfo(3, Pc, "ogrenci", "active")];

        f.Loop.Stop(systemShutdown: true);
        Assert.False(f.Account.Enabled);
        var stopped = f.Store.State.PendingEvents.Single(e => e.Kind == "agent-stopped");
        Assert.Equal("shutdown", stopped.Data["reason"]);
        Assert.Equal("closed", stopped.Data["offline-account"]);
    }

    [Fact]
    public async Task A_failed_close_at_stop_is_kept_in_the_state_file()
    {
        var f = new Fakes(Config);
        f.Dc.Reachable = false;
        await f.Steps(30);
        f.Account.DisableFails = true;

        f.Loop.Stop(systemShutdown: true);
        Assert.True(f.Account.Enabled);
        Assert.Equal("failed: access denied",
            f.Store.State.PendingEvents.Single(e => e.Kind == "agent-stopped").Data["offline-account"]);
    }

    [Fact]
    public async Task The_run_loop_closes_the_offline_account_on_its_way_out()
    {
        var f = new Fakes(Config);
        f.Account.Enabled = true; // left open by a run that never got to stop
        using var stop = new CancellationTokenSource();
        var run = f.Loop.RunAsync(stop.Token);
        f.Account.Enabled = true;

        await stop.CancelAsync();
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => run);
        Assert.False(f.Account.Enabled);
        Assert.False(f.Wifi.ClosedWithAccountOpen); // closed before letting go of the Wi-Fi watch
    }

    [Fact]
    public async Task The_run_loop_tells_stop_when_windows_is_shutting_down()
    {
        var f = new Fakes(Config);
        using var stop = new CancellationTokenSource();
        var run = f.Loop.RunAsync(stop.Token);
        f.Account.Enabled = true;
        f.Sessions.Current = [new SessionInfo(3, Pc, "ogrenci", "active")];

        f.ShuttingDown = true;
        await stop.CancelAsync();
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => run);
        Assert.False(f.Account.Enabled);
        Assert.Equal("shutdown", f.Store.State.PendingEvents.Single(e => e.Kind == "agent-stopped").Data["reason"]);
    }

    [Fact]
    public async Task Keeps_trying_to_watch_wifi_until_the_wlan_service_is_up()
    {
        var f = new Fakes(Config);
        f.Wifi.CanWatch = false; // early in boot
        using var stop = new CancellationTokenSource();
        var run = f.Loop.RunAsync(stop.Token);
        Assert.Equal(1, f.Wifi.WatchAttempts);
        Assert.Null(f.Wifi.Changed);

        f.Wifi.CanWatch = true;
        f.Time.Advance(TimeSpan.FromSeconds(30));
        await Eventually(() => f.Sessions.Lists >= 2);
        Assert.Equal(1, f.Wifi.WatchAttempts); // not before a minute has passed
        // In steps: the loop may still be in the step that listed sessions, and a wait it starts
        // after one big jump would never end.
        await Eventually(() =>
        {
            f.Time.Advance(TimeSpan.FromSeconds(5));
            return f.Wifi.Changed is not null;
        });
        Assert.Equal(2, f.Wifi.WatchAttempts);

        await stop.CancelAsync();
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => run);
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

    const string Domain = "S-1-5-21-900-800-700";
    static readonly AgentConfig General = Config with
    {
        Wipe = new WipeConfig { Enabled = false, OfflineOnly = true, Keep = [@"MLAB\yonetici"] },
        SignIn = new SignInConfig { Groups = ["MLab General PC Users", "MLab Teachers"] },
    };

    static Fakes GeneralPc(AgentConfig? config = null)
    {
        var f = new Fakes(config ?? General);
        f.Profiles.Resolve["MLab General PC Users"] = Domain + "-1200";
        f.Profiles.Resolve["MLab Teachers"] = Domain + "-1201";
        return f;
    }

    [Fact]
    public async Task A_general_pc_lets_only_the_servers_groups_and_admins_sign_in()
    {
        var f = GeneralPc();
        await f.Steps(3);
        Assert.Equivalent(new[] { AgentLoop.Administrators, Domain + "-1200", Domain + "-1201", Machine + "-1002" }, f.SignIn.Holders, strict: true);
        Assert.Equal([AgentLoop.Administrators, "S-1-5-32-545", "S-1-5-32-551"], f.Store.State.SignInBefore);
        var writes = f.SignIn.Writes;
        await f.Steps(30);
        Assert.Equal(writes, f.SignIn.Writes); // nothing to change, nothing written

        // Somebody opened it again by hand: closed at the next look, and the first list is still the one kept.
        f.SignIn.Holders.Add("S-1-5-32-545");
        await f.Steps(13);
        Assert.DoesNotContain("S-1-5-32-545", f.SignIn.Holders);
        Assert.Equal(3, f.Store.State.SignInBefore!.Count);
    }

    [Fact]
    public async Task A_general_pc_with_an_unknown_group_changes_nothing()
    {
        var f = GeneralPc();
        f.Profiles.Resolve.Remove("MLab Teachers");
        f.Profiles.Resolve["MLab General PC Users"] = Machine + "-1005"; // a local group of that name
        await f.Steps(10);
        Assert.Equal(0, f.SignIn.Writes);
        Assert.Null(f.Loop.State.SignInBefore);
        Assert.Contains("error", f.Server.Reports.SelectMany(r => r.Events).Select(e => e.Kind).Concat(f.PendingKinds));

        f.Profiles.Resolve["MLab Teachers"] = Domain + "-1201";
        f.Profiles.Resolve["MLab General PC Users"] = Domain + "-1200";
        await f.Steps(20);
        Assert.DoesNotContain("S-1-5-32-545", f.SignIn.Holders);
    }

    [Fact]
    public async Task A_general_pc_made_a_lab_pc_lets_everyone_sign_in_again()
    {
        var f = GeneralPc();
        await f.Steps(3);
        f.SignIn.Fails = true;
        f.Server.Responses.Enqueue(new CheckInResponse { Config = Config with { Version = "v2" } });
        await f.Steps(8);
        Assert.NotNull(f.Loop.State.SignInBefore); // still to be put back
        f.SignIn.Fails = false;
        await f.Steps(15);
        Assert.Equal([AgentLoop.Administrators, "S-1-5-32-545", "S-1-5-32-551"], f.SignIn.Holders);
        Assert.Null(f.Store.State.SignInBefore);
    }

    static readonly AgentConfig WithAdmin = Config with { Version = "a1", Admins = ["ayse.kaya"] };

    static Fakes AdminPc(AgentConfig config)
    {
        var f = new Fakes(config);
        f.Profiles.Resolve["ayse.kaya"] = Domain + "-1300";
        f.Profiles.Resolve["ali.er"] = Domain + "-1301";
        return f;
    }

    [Fact]
    public async Task The_servers_admins_are_added_and_taken_out_again()
    {
        var f = AdminPc(WithAdmin);
        await f.Steps(12);
        Assert.Equal([Machine + "-500", Domain + "-512", Domain + "-1300"], f.Admins.Members);
        Assert.Equal(["ayse.kaya"], f.Server.Reports[^1].Admins);
        Assert.Equal("ayse.kaya", f.Store.State.AdminsAdded[Domain + "-1300"]);
        await f.Steps(30);
        Assert.Equal(1, f.Admins.Changes);

        // Taken out by hand: put back at the next look.
        f.Admins.Members.Remove(Domain + "-1300");
        await f.Steps(13);
        Assert.Contains(Domain + "-1300", f.Admins.Members);

        f.Server.Responses.Enqueue(new CheckInResponse { Config = Config with { Version = "a2", Admins = ["ali.er"] } });
        await f.Steps(15);
        Assert.Equal([Machine + "-500", Domain + "-512", Domain + "-1301"], f.Admins.Members);
        f.Server.Responses.Enqueue(new CheckInResponse { Config = Config with { Version = "a3" } });
        await f.Steps(15);
        Assert.Equal([Machine + "-500", Domain + "-512"], f.Admins.Members);
        Assert.Empty(f.Store.State.AdminsAdded);
        Assert.Empty(f.Server.Reports[^1].Admins);
    }

    [Fact]
    public async Task An_admin_somebody_else_added_stays()
    {
        var f = AdminPc(WithAdmin);
        f.Admins.Members.Add(Domain + "-1300");
        await f.Steps(12);
        Assert.Equal(["ayse.kaya"], f.Server.Reports[^1].Admins);
        f.Server.Responses.Enqueue(new CheckInResponse { Config = Config with { Version = "a2" } });
        await f.Steps(15);
        Assert.Contains(Domain + "-1300", f.Admins.Members);
        Assert.Equal(0, f.Admins.Changes);
    }

    [Fact]
    public async Task A_local_or_unknown_account_never_becomes_an_admin()
    {
        var f = AdminPc(Config with { Admins = ["ayse.kaya", "yok.boyle", "ali.er"] });
        f.Profiles.Resolve["ali.er"] = Machine + "-1005";
        await f.Steps(12);
        Assert.Equal([Machine + "-500", Domain + "-512", Domain + "-1300"], f.Admins.Members);
        Assert.Equal(["ayse.kaya"], f.Server.Reports[^1].Admins);
        Assert.Contains("error", f.Server.Reports.SelectMany(r => r.Events).Select(e => e.Kind).Concat(f.PendingKinds));
    }

    [Fact]
    public async Task An_admin_who_could_not_be_taken_out_is_tried_again()
    {
        var f = AdminPc(WithAdmin);
        await f.Steps(5);
        f.Admins.Fails = true;
        f.Server.Responses.Enqueue(new CheckInResponse { Config = Config with { Version = "a2" } });
        await f.Steps(15);
        Assert.NotEmpty(f.Loop.State.AdminsAdded);
        f.Admins.Fails = false;
        await f.Steps(15);
        Assert.DoesNotContain(Domain + "-1300", f.Admins.Members);
    }

    [Theory]
    [InlineData("ayse.kaya", true)]
    [InlineData("MLAB\\ayse", false)]
    [InlineData("", false)]
    [InlineData("a b", false)]
    public void Admins_are_account_names(string name, bool ok) =>
        Assert.Equal(ok, ConfigRules.Validate(new AgentConfig { Admins = [name] }).Count == 0);

    [Fact]
    public async Task A_general_pc_wipes_the_offline_account_and_nobody_else()
    {
        var f = GeneralPc();
        f.Profiles.Current = [new(StudentSid, @"C:\Users\25-1409", false, false), new(Machine + "-1002", @"C:\Users\ogrenci", false, false)];
        f.Shared.Tree.File(@"C:\Users\Public\student.txt", StudentSid).File(@"C:\Users\Public\offline.txt", Machine + "-1002");
        await f.Steps(20);
        Assert.Equal([Machine + "-1002"], f.Profiles.Deleted);
        Assert.True(f.Shared.Tree.Exists(@"C:\Users\Public\student.txt"));
        Assert.False(f.Shared.Tree.Exists(@"C:\Users\Public\offline.txt"));
        Assert.DoesNotContain("shared-closed", f.Server.Reports.SelectMany(r => r.Events).Select(e => e.Kind).Concat(f.PendingKinds));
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
    public async Task The_startup_wipe_uses_the_cached_keep_list_before_the_dc_has_answered()
    {
        var f = new Fakes(Config);
        f.Store.State.KeepSids[@"MLAB\yonetici"] = AdminSid;
        f.Dc.Hang = new();
        f.Profiles.Current = [new(StudentSid, @"C:\Users\25-1409", false, false), new(AdminSid, @"C:\Users\yonetici", false, false)];
        await f.Steps(1);
        Assert.Equal(0, f.Profiles.Resolves);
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
        Assert.Equal(["contact-lost"], f.PendingKinds); // told with the next check-in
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

    static readonly byte[] Image = [0xFF, 0xD8, 0xFF, 0xE0, 1, 2, 3];
    static readonly string ImageHash = Convert.ToHexStringLower(System.Security.Cryptography.SHA256.HashData(Image));

    [Fact]
    public async Task Sets_the_language_once_and_leaves_windows_alone_without_one()
    {
        var none = new Fakes(Config);
        await none.Steps(10);
        Assert.Empty(none.Language.Set);

        var f = new Fakes(Config with { Language = "tr-TR" });
        await f.Steps(10);
        Assert.Equal(["tr-TR"], f.Language.Set);
        Assert.Equal("tr-TR", f.Loop.State.AppliedLanguage);
        var e = Assert.Single(f.Server.Reports.SelectMany(r => r.Events).Concat(f.Loop.State.PendingEvents), e => e.Kind == "language");
        Assert.Equal("tr-TR", e.Data["language"]);
    }

    [Fact]
    public async Task Asks_for_the_whole_config_again_after_an_update()
    {
        var f = new Fakes(Config);
        f.Loop.State.ConfigSavedBy = "0.0.9";       // which didn't know every setting
        f.Server.Responses.Enqueue(new CheckInResponse { Config = Config with { RecoveryOff = true } });
        await f.Steps(10);
        Assert.Null(f.Server.Reports[0].ConfigVersion);
        Assert.Equal("v1", f.Server.Reports[^1].ConfigVersion);
        Assert.Equal([false], f.Recovery.Set);
    }

    [Fact]
    public async Task Turns_the_recovery_menu_off_and_keeps_it_off()
    {
        var f = new Fakes(Config with { RecoveryOff = true });
        await f.Steps(3);
        Assert.Equal([false], f.Recovery.Set);
        Assert.True(f.Loop.State.RecoveryOff);

        f.Recovery.On = true;                       // a large Windows update brought it back
        await f.Steps(3);
        Assert.Equal([false], f.Recovery.Set);      // looked at once an hour
        await f.Steps(3, secondsApart: 1900);
        Assert.Equal([false, false], f.Recovery.Set);
    }

    [Fact]
    public async Task Turns_the_recovery_menu_back_on_only_if_it_turned_it_off()
    {
        var off = new Fakes(Config);
        off.Recovery.On = false;
        await off.Steps(3);
        Assert.Empty(off.Recovery.Set);

        var f = new Fakes(Config);                  // a lab PC that became a teacher PC
        f.Recovery.On = false;
        f.Loop.State.RecoveryOff = true;
        await f.Steps(3);
        Assert.Equal([true], f.Recovery.Set);
        Assert.False(f.Loop.State.RecoveryOff);
    }

    [Fact]
    public async Task A_recovery_menu_that_wont_go_off_is_reported_and_tried_again()
    {
        var f = new Fakes(Config with { RecoveryOff = true });
        f.Recovery.Fails = true;
        await f.Steps(3);
        Assert.Equal([false], f.Recovery.Set);
        Assert.False(f.Loop.State.RecoveryOff);
        Assert.Contains(f.Server.Reports.SelectMany(r => r.Events).Concat(f.Loop.State.PendingEvents),
            e => e.Kind == "error" && e.Data["what"] == "change the recovery environment");

        f.Recovery.Fails = false;
        await f.Steps(5, secondsApart: 200);
        Assert.Equal([false, false], f.Recovery.Set);
        Assert.True(f.Loop.State.RecoveryOff);
    }

    [Fact]
    public async Task A_language_that_fails_is_tried_again_later()
    {
        var f = new Fakes(Config with { Language = "tr-TR" });
        f.Language.Fails = true;
        await f.Steps(12); // 1 minute
        Assert.Equal(["tr-TR"], f.Language.Set);
        Assert.Null(f.Loop.State.AppliedLanguage);
        Assert.Contains(f.Server.Reports.SelectMany(r => r.Events).Concat(f.Loop.State.PendingEvents),
            e => e.Kind == "error" && e.Data["what"] == "set the language");

        f.Language.Fails = false;
        await f.Steps(60); // past ApplyRetry
        Assert.Equal(["tr-TR", "tr-TR"], f.Language.Set);
        Assert.Equal("tr-TR", f.Loop.State.AppliedLanguage);
    }

    [Fact]
    public async Task Waits_to_set_the_language_while_windows_is_busy_with_updates()
    {
        var f = new Fakes(Config with { Language = "tr-TR" });
        f.Language.Busy = "an update waits for a restart";
        await f.Steps(120); // 10 minutes
        Assert.Empty(f.Language.Set);
        Assert.Null(f.Loop.State.AppliedLanguage);
        Assert.DoesNotContain(f.Server.Reports.SelectMany(r => r.Events).Concat(f.Loop.State.PendingEvents), e => e.Kind == "error");

        f.Language.Busy = null;
        await f.Steps(60); // past ApplyRetry
        Assert.Equal(["tr-TR"], f.Language.Set);
        Assert.Equal("tr-TR", f.Loop.State.AppliedLanguage);
    }

    [Fact]
    public async Task Waits_to_install_the_language_while_windows_update_has_work_left()
    {
        var f = new Fakes(Config with { Language = "tr-TR" });
        f.Language.Waits = "Windows Update has 2 update(s) to install";
        await f.Steps(120); // 10 minutes: asked once, not every ApplyRetry
        Assert.Empty(f.Language.Set);
        Assert.Null(f.Loop.State.AppliedLanguage);
        Assert.DoesNotContain(f.Server.Reports.SelectMany(r => r.Events).Concat(f.Loop.State.PendingEvents), e => e.Kind == "error");

        f.Language.Waits = null;
        await f.Steps(120); // 20 minutes: still inside LanguageWait
        Assert.Empty(f.Language.Set);
        await f.Steps(180); // past it
        Assert.Equal(["tr-TR"], f.Language.Set);
        Assert.Equal("tr-TR", f.Loop.State.AppliedLanguage);
    }

    [Fact]
    public async Task Resumes_windows_update_once_per_start_even_without_a_language()
    {
        var f = new Fakes();
        await f.Steps(20);
        Assert.Equal(1, f.Language.Resumed);
    }

    [Fact]
    public async Task Puts_windows_default_wallpaper_in_place_when_the_server_sets_none()
    {
        var f = new Fakes();
        await f.Steps(1);
        Assert.Equal(["default"], f.Wallpaper.Installed); // before any config arrives too
        await f.Steps(5);
        Assert.Equal(["default"], f.Wallpaper.Installed);
        Assert.Equal(0, f.Server.WallpaperFetches);
    }

    [Fact]
    public async Task Downloads_the_servers_wallpaper_once_and_checks_its_hash()
    {
        var f = new Fakes(Config with { Wallpaper = new WallpaperConfig { Sha256 = ImageHash } });
        f.Server.WallpaperImage = Image;
        await f.Steps(10);
        Assert.Equal([ImageHash], f.Wallpaper.Installed);
        Assert.Equal(1, f.Server.WallpaperFetches);
        Assert.Equal(ImageHash, f.Loop.State.AppliedWallpaper);
        var e = Assert.Single(f.Server.Reports.SelectMany(r => r.Events).Concat(f.Loop.State.PendingEvents), e => e.Kind == "wallpaper");
        Assert.Equal(ImageHash[..16], e.Data["image"]);
    }

    [Fact]
    public async Task A_wallpaper_that_fails_or_doesnt_match_is_retried_later()
    {
        var f = new Fakes(Config with { Wallpaper = new WallpaperConfig { Sha256 = ImageHash } });
        f.Server.WallpaperImage = [0xFF, 0xD8, 0xFF, 9];
        await f.Steps(12); // 1 minute
        Assert.Empty(f.Wallpaper.Installed);
        Assert.Equal(1, f.Server.WallpaperFetches);
        Assert.Contains(f.Server.Reports.SelectMany(r => r.Events).Concat(f.Loop.State.PendingEvents),
            e => e.Kind == "error" && e.Data["what"] == "download the wallpaper");

        f.Server.WallpaperFails = true;
        await f.Steps(60); // past ApplyRetry
        Assert.Equal(2, f.Server.WallpaperFetches);
        f.Server.WallpaperFails = false;
        f.Server.WallpaperImage = Image;
        await f.Steps(60);
        Assert.Equal([ImageHash], f.Wallpaper.Installed);
    }

    [Fact]
    public async Task A_new_wallpaper_is_fetched_at_once_and_removing_it_restores_the_default()
    {
        var f = new Fakes(Config with { Wallpaper = new WallpaperConfig { Sha256 = ImageHash } });
        f.Server.WallpaperImage = Image;
        await f.Steps(2);
        byte[] next = [0xFF, 0xD8, 0xFF, 0xE0, 4, 5, 6];
        var nextHash = Convert.ToHexStringLower(System.Security.Cryptography.SHA256.HashData(next));
        f.Server.WallpaperImage = next;
        f.Loop.State.Config = Config with { Wallpaper = new WallpaperConfig { Sha256 = nextHash } };
        await f.Steps(2);
        f.Loop.State.Config = Config;
        await f.Steps(2);
        Assert.Equal([ImageHash, nextHash, "default"], f.Wallpaper.Installed);
    }

    static AgentConfig Given(bool enforce = true) => Config with { Wallpaper = new WallpaperConfig { Sha256 = ImageHash, Enforce = enforce } };

    [Fact]
    public async Task A_picture_given_to_the_pc_becomes_everyones_and_shows_at_once()
    {
        var f = new Fakes(Given());
        f.Server.WallpaperImage = Image;
        f.Sessions.Current = [new SessionInfo(2, "MLAB", "ogretmen1", "active"), new SessionInfo(4, "MLAB", "ogretmen2", "disconnected")];
        await f.Steps(5);
        Assert.Equal([$"enforce {ImageHash[..7]}", "show 2", "show 4"], f.Wallpaper.Did); // never before the image is there
        Assert.True(f.Store.State.WallpaperEnforced);

        // A new image is everyone's already.
        byte[] next = [0xFF, 0xD8, 0xFF, 0xE0, 4, 5, 6];
        f.Server.WallpaperImage = next;
        f.Loop.State.Config = Config with { Wallpaper = new WallpaperConfig { Sha256 = Convert.ToHexStringLower(System.Security.Cryptography.SHA256.HashData(next)), Enforce = true } };
        f.Wallpaper.Did.Clear();
        await f.Steps(3);
        Assert.Equal(["show 2", "show 4"], f.Wallpaper.Did);

        // Taken back while the old image is still there, then everyone's own is shown.
        f.Loop.State.Config = Config;
        f.Wallpaper.Did.Clear();
        await f.Steps(3);
        Assert.Equal(3, f.Wallpaper.Did.Count);
        Assert.StartsWith("release ", f.Wallpaper.Did[0]);
        Assert.NotEqual("release default", f.Wallpaper.Did[0]);
        Assert.Equal(["show 2 own", "show 4 own"], f.Wallpaper.Did[1..]);
        Assert.Equal("default", f.Wallpaper.Installed[^1]);
        Assert.False(f.Store.State.WallpaperEnforced);
    }

    [Fact]
    public async Task The_servers_own_wallpaper_is_nobodys_unless_a_policy_says_so()
    {
        var f = new Fakes(Given(enforce: false));
        f.Server.WallpaperImage = Image;
        await f.Steps(5);
        Assert.Equal([ImageHash], f.Wallpaper.Installed);
        Assert.DoesNotContain(f.Wallpaper.Did, d => d.StartsWith("enforce"));
        Assert.False(f.Loop.State.WallpaperEnforced);

        // Given to this PC later: the same file.
        f.Loop.State.Config = Given();
        await f.Steps(1);
        Assert.Contains($"enforce {ImageHash[..7]}", f.Wallpaper.Did);
        Assert.Equal(1, f.Server.WallpaperFetches);
    }

    [Fact]
    public async Task Giving_the_wallpaper_back_is_tried_again()
    {
        var f = new Fakes(Config, s => (s.WallpaperEnforced, s.AppliedWallpaper) = (true, ImageHash));
        f.Wallpaper.EnforceFails = true;
        await f.Steps(12);
        Assert.True(f.Loop.State.WallpaperEnforced);
        f.Wallpaper.EnforceFails = false;
        await f.Steps(60); // past ApplyRetry
        Assert.False(f.Loop.State.WallpaperEnforced);
    }

    // --- Fakes -------------------------------------------------------------------------------

    // --- Activity log (ADR 0008) --------------------------------------------------------------

    static readonly ActivityConfig AllActivity = new() { Sessions = true, Apps = true, Web = true, IgnoreSites = ["ad.mlab.test"] };
    const string Chrome = @"C:\Program Files\Google\Chrome\Application\chrome.exe";

    [Fact]
    public async Task Off_by_default_it_records_nothing_and_never_touches_the_dns_log()
    {
        var f = new Fakes(Config);
        await f.Steps(2);
        f.Sessions.Current = [new SessionInfo(2, "MLAB", "25-1409", "active")];
        f.Activity.Running = [new UserProcess(10, 2, @"MLAB\25-1409", Chrome, "Google Chrome")];
        await f.Steps(10);
        Assert.Empty(f.Activity.WebLog);
        Assert.Empty(f.Loop.State.PendingActivity);
        Assert.All(f.Server.Reports, r => Assert.Empty(r.Activity));
    }

    [Fact]
    public async Task Records_a_lesson_and_sends_it_with_check_ins()
    {
        var f = new Fakes(Config with { Activity = AllActivity });
        await f.Steps(1); // starts quietly
        Assert.Equal([true], f.Activity.WebLog);
        Assert.True(f.Store.State.WebLogOn);

        f.Sessions.Current = [new SessionInfo(2, "MLAB", "25-1409", "active")];
        await f.Steps(1);
        f.Activity.Running = [new UserProcess(10, 2, @"MLAB\25-1409", Chrome, "Google Chrome"),
            new UserProcess(11, 2, @"MLAB\25-1409", Chrome, "Google Chrome")];
        await f.Steps(1);
        f.Activity.Queued.Add(new DnsLookup(f.Time.GetUtcNow(), 11, "www.youtube.com"));
        f.Activity.Queued.Add(new DnsLookup(f.Time.GetUtcNow(), 11, "i.ytimg.com"));
        f.Activity.Queued.Add(new DnsLookup(f.Time.GetUtcNow(), 11, "dc1.ad.mlab.test"));
        await f.Steps(1);
        f.Activity.Running = [];
        f.Sessions.Current = [];
        await f.Steps(10);

        var sent = f.Server.Reports.SelectMany(r => r.Activity).ToList();
        Assert.Equal([("sign-in", @"MLAB\25-1409"), ("app-open", "Google Chrome"), ("web", "youtube.com"),
            ("web", "ytimg.com"), ("app-close", "Google Chrome"), ("sign-out", @"MLAB\25-1409")],
            sent.Select(r => (r.Kind, r.Name)));
        Assert.All(sent, r => Assert.Equal(@"MLAB\25-1409", r.User));
        Assert.Equal("Google Chrome", sent[2].Detail);
        Assert.Empty(f.Loop.State.PendingActivity); // delivered
        Assert.DoesNotContain(f.Server.Reports.SelectMany(r => r.Events), e => e.Kind is "web" or "app-open");
    }

    [Fact]
    public async Task Switching_off_drops_what_is_pending_and_stops_the_dns_log()
    {
        var f = new Fakes(Config with { Activity = AllActivity });
        f.Server.Fail = true; // nothing gets delivered
        await f.Steps(1);
        f.Sessions.Current = [new SessionInfo(2, "MLAB", "25-1409", "active")];
        await f.Steps(2);
        Assert.Single(f.Loop.State.PendingActivity);

        f.Loop.State.Config = Config with { Activity = AllActivity with { Sessions = false } };
        await f.Steps(1);
        Assert.Empty(f.Loop.State.PendingActivity); // the sessions part is off: its entries go

        f.Sessions.Current = [];
        f.Loop.State.Config = Config;
        f.Time.Advance(TimeSpan.FromMinutes(10));
        await f.Steps(1);
        Assert.Equal([true, false], f.Activity.WebLog);
        Assert.False(f.Store.State.WebLogOn);
        Assert.Empty(f.Loop.State.PendingActivity);
    }

    [Fact]
    public async Task Sites_wait_until_the_dns_log_is_really_on()
    {
        var f = new Fakes(Config with { Activity = AllActivity });
        f.Activity.FailWebLog = true;
        f.Sessions.Current = [new SessionInfo(2, "MLAB", "25-1409", "active")];
        f.Activity.Running = [new UserProcess(10, 2, @"MLAB\25-1409", Chrome, "Google Chrome")];
        await f.Steps(2);
        f.Activity.Queued.Add(new DnsLookup(f.Time.GetUtcNow(), 10, "youtube.com"));
        await f.Steps(2);
        Assert.DoesNotContain(f.Loop.State.PendingActivity.Concat(f.Server.Reports.SelectMany(r => r.Activity)), r => r.Kind == "web");
        Assert.Contains(f.Loop.State.PendingEvents.Concat(f.Server.Reports.SelectMany(r => r.Events)),
            e => e.Kind == "error" && e.Data["what"] == "start recording DNS lookups");
    }

    [Fact]
    public async Task At_shutdown_sessions_sign_out_and_apps_close()
    {
        var f = new Fakes(Config with { Activity = AllActivity with { Web = false } });
        f.Server.Fail = true;
        f.Sessions.Current = [new SessionInfo(2, "MLAB", "25-1409", "active")];
        f.Activity.Running = [new UserProcess(10, 2, @"MLAB\25-1409", Chrome, "Google Chrome")];
        await f.Steps(2); // both were there at start: nothing logged
        Assert.Empty(f.Loop.State.PendingActivity);

        f.Loop.Stop(systemShutdown: false); // an upgrade: they carry on
        Assert.Empty(f.Store.State.PendingActivity);
        f.Loop.Stop(systemShutdown: true);
        Assert.Equal([("app-close", "Google Chrome"), ("sign-out", @"MLAB\25-1409")],
            f.Store.State.PendingActivity.Select(r => (r.Kind, r.Name)));
    }

    // --- Teacher PCs: Veyon Master's room list ------------------------------------------------

    static VeyonRoomsConfig Rooms(string version, int pcs) => new()
    {
        Version = version,
        Objects = [new VeyonNetworkObject { Type = 2, Uid = "{11111111-2222-3333-4444-555555555555}", Name = "lab-1" },
            .. Enumerable.Range(1, pcs).Select(i => new VeyonNetworkObject
            {
                Type = 3, Uid = $"{{11111111-2222-3333-4444-{i:D12}}}", Name = $"LAB1-PC{i:D2}",
                HostAddress = $"10.0.0.{i}", ParentUid = "{11111111-2222-3333-4444-555555555555}",
            })],
    };

    [Fact]
    public async Task Sets_the_room_list_on_a_teacher_pc_when_it_changes()
    {
        var f = new Fakes(Config with { VeyonRooms = Rooms("r1", 1) });
        f.Veyon.Installed = true;
        await f.Steps(5);
        Assert.Equal([2], f.Veyon.RoomLists);
        Assert.Equal("r1", f.Store.State.AppliedVeyonRooms);

        f.Loop.State.Config = Config with { VeyonRooms = Rooms("r2", 2) };
        await f.Steps(5);
        Assert.Equal([2, 3], f.Veyon.RoomLists);

        f.Loop.State.Config = Config; // a lab PC again: the list is emptied, once
        await f.Steps(5);
        Assert.Equal([2, 3, 0], f.Veyon.RoomLists);
        Assert.Null(f.Loop.State.AppliedVeyonRooms);
        Assert.Contains(f.Loop.State.PendingEvents.Concat(f.Server.Reports.SelectMany(r => r.Events)),
            e => e.Kind == "veyon-rooms" && e.Data["pcs"] == "2");
    }

    [Fact]
    public async Task Turning_back_into_a_lab_pc_clears_the_list_after_the_lab_veyon_config()
    {
        var teacher = new VeyonConfig { Version = "teacher", Config = "{}" };
        var f = new Fakes(Config with { Veyon = teacher, VeyonRooms = Rooms("r1", 1) });
        f.Veyon.Installed = true;
        await f.Steps(3);
        Assert.Equal([2], f.Veyon.RoomLists);

        f.Server.Responses.Enqueue(new CheckInResponse { Config = Config with { Veyon = teacher with { Version = "lab" } } });
        await f.Steps(8);
        Assert.Equal(["teacher", "lab"], f.Veyon.Applied);
        Assert.Equal([2, 0], f.Veyon.RoomLists);
        Assert.Null(f.Loop.State.AppliedVeyonRooms);
        await f.Steps(8);
        Assert.Equal([2, 0], f.Veyon.RoomLists); // and only once
    }

    [Fact]
    public async Task A_lab_pc_never_touches_the_room_list()
    {
        var f = new Fakes(Config with { Veyon = new VeyonConfig { Version = "lab", Config = "{}" } });
        f.Veyon.Installed = true;
        await f.Steps(5);
        Assert.Equal(["lab"], f.Veyon.Applied);
        Assert.Empty(f.Veyon.RoomLists);
    }

    [Fact]
    public async Task A_new_veyon_config_puts_the_room_list_back_and_waits_for_veyon()
    {
        var veyon = new VeyonConfig { Version = "c1", Config = "{}" };
        var f = new Fakes(Config with { Veyon = veyon, VeyonRooms = Rooms("r1", 1) });
        await f.Steps(3);
        Assert.Empty(f.Veyon.RoomLists); // Veyon isn't installed yet

        f.Veyon.Installed = true;
        f.Time.Advance(TimeSpan.FromMinutes(5));
        await f.Steps(3);
        Assert.Equal(["c1"], f.Veyon.Applied);
        Assert.Equal([2], f.Veyon.RoomLists);

        f.Server.Responses.Enqueue(new CheckInResponse { Config = Config with { Veyon = veyon with { Version = "c2" }, VeyonRooms = Rooms("r1", 1) } });
        await f.Steps(8); // the next check-in brings it
        Assert.Equal(["c1", "c2"], f.Veyon.Applied);
        Assert.Equal([2, 2], f.Veyon.RoomLists); // the same list, written again after the import
    }

    // --- Apps (ADR 0007) ---------------------------------------------------------------------

    static readonly AppConfig Zipper = new()
    {
        Id = "Example.Zipper", Name = "Zipper", Version = "2.1", Sha256 = new string('a', 64), Type = "msi",
        Detect = "{11111111-2222-3333-4444-555555555555}",
    };

    [Fact]
    public async Task Sends_the_installed_programs_list_only_when_it_changed()
    {
        var f = new Fakes(Config);
        f.Apps.Entries = [new InstalledApp("Notes", "Notes", "1.0", "Example")];
        await f.Steps(7); // check-ins at 0 s and 30 s
        Assert.Equal(["Notes"], f.Server.Reports[0].Apps!.Select(a => a.Key));
        Assert.Null(f.Server.Reports[1].Apps);

        f.Apps.Entries.Add(new InstalledApp("Paint", "Paint", "2.0", null));
        await f.Steps(12); // read again within a minute, sent at the next check-in
        Assert.Equal(["Notes", "Paint"], f.Server.Reports.Last(r => r.Apps is not null).Apps!.Select(a => a.Key));
        Assert.Single(f.Server.Reports, r => r.Apps is { Count: 2 });
    }

    [Fact]
    public async Task Sends_the_start_menus_programs_only_when_they_changed()
    {
        var f = new Fakes(Config);
        f.Apps.Programs = [new StartProgram("Notes", "\"C:\\Notes\\notes.exe\"")];
        await f.Steps(7);
        Assert.Equal(["Notes"], f.Server.Reports[0].Programs!.Select(a => a.Name));
        Assert.Null(f.Server.Reports[1].Programs);

        f.Apps.Programs.Clear(); // an empty list is news too
        await f.Steps(12);
        Assert.Single(f.Server.Reports, r => r.Programs is { Count: 0 });
        Assert.Single(f.Server.Reports, r => r.Apps is not null);
    }

    [Fact]
    public async Task A_list_that_couldnt_be_read_is_never_sent_as_empty()
    {
        var f = new Fakes(Config);
        f.Apps.ListFails = true;
        await f.Steps(7);
        Assert.All(f.Server.Reports, r => Assert.Null(r.Apps));
        Assert.Empty(f.Apps.Ran);
    }

    [Fact]
    public async Task Installs_an_app_from_the_server_checks_its_hash_and_deletes_the_installer()
    {
        var f = new Fakes(Config with { Apps = [Zipper] });
        await f.Steps(10);
        Assert.Equal(["Example.Zipper 2.1"], f.Apps.Ran);
        Assert.Equal([Zipper.Sha256], f.Server.AppDownloads);
        Assert.Equal([$@"C:\ProgramData\MLab\Apps\{Zipper.Sha256}.msi"], f.Apps.Deleted);
        Assert.Equal(Zipper.Sha256, f.Loop.State.InstalledApps["example.zipper"]);
        Assert.Equal(Zipper.Sha256, f.Store.State.InstalledApps["Example.Zipper"]);
        var installed = f.Loop.State.PendingEvents.Concat(f.Server.Reports.SelectMany(r => r.Events)).Single(e => e.Kind == "app-installed");
        Assert.Equal("installed", installed.Data["result"]);
    }

    [Fact]
    public async Task An_app_already_on_the_pc_is_taken_as_it_is()
    {
        var f = new Fakes(Config with { Apps = [Zipper] });
        f.Apps.Entries = [new InstalledApp(Zipper.Detect!.ToUpperInvariant(), "Zipper", "2.1", null)];
        await f.Steps(3);
        Assert.Empty(f.Server.AppDownloads);
        Assert.Empty(f.Apps.Ran);
        Assert.Equal(Zipper.Sha256, f.Loop.State.InstalledApps[Zipper.Id]);
    }

    [Fact]
    public async Task An_app_found_at_an_older_version_is_upgraded()
    {
        var exe = Zipper with { Type = "exe", Args = "/S", Detect = "Zipper" };
        var f = new Fakes(Config with { Apps = [exe] });
        f.Apps.Entries = [new InstalledApp("Zipper", "Zipper", "2.0.9", null)];
        await f.Steps(3);
        Assert.Equal(["Example.Zipper 2.1"], f.Apps.Ran);

        var newer = new Fakes(Config with { Apps = [exe] });
        newer.Apps.Entries = [new InstalledApp("Zipper", "Zipper", "2.10", null)];
        await newer.Steps(3);
        Assert.Empty(newer.Apps.Ran); // never downgraded
    }

    [Theory]
    [InlineData("26.02", "26.06", true)]
    [InlineData("8.9", "8.10", true)]
    [InlineData("3.0", "3.0.0", false)]
    [InlineData("3.0.1", "3.0", false)]
    [InlineData("2.1-beta", "2.2", false)]
    [InlineData(null, "2.2", false)]
    [InlineData("1.0", "latest", false)]
    public void Compares_versions_number_by_number(string? installed, string wanted, bool older) =>
        Assert.Equal(older, AppVersions.IsOlder(installed, wanted));

    [Fact]
    public async Task A_wrong_hash_or_a_failed_install_is_tried_again_later()
    {
        var f = new Fakes(Config with { Apps = [Zipper] });
        f.Server.AppDownloadFails = true;
        await f.Steps(10);
        Assert.Single(f.Server.AppDownloads); // not before AppRetry

        f.Server.AppDownloadFails = false;
        f.Server.AppDelivers = new string('b', 64);
        f.Time.Advance(TimeSpan.FromMinutes(15));
        await f.Steps(10);
        Assert.Empty(f.Apps.Ran); // never run
        Assert.Equal(2, f.Apps.Deleted.Count);
        Assert.Equal(2, f.Server.AppDownloads.Count);

        f.Server.AppDelivers = null;
        f.Apps.ExitCode = 1603;
        f.Time.Advance(TimeSpan.FromMinutes(15));
        await f.Steps(10);
        Assert.Equal(["Example.Zipper 2.1"], f.Apps.Ran);
        Assert.False(f.Loop.State.InstalledApps.ContainsKey(Zipper.Id));

        f.Apps.ExitCode = 3010;
        f.Time.Advance(TimeSpan.FromMinutes(15));
        await f.Steps(10);
        Assert.Equal(2, f.Apps.Ran.Count);
        Assert.True(f.Loop.State.InstalledApps.ContainsKey(Zipper.Id));
        var errors = f.Loop.State.PendingEvents.Concat(f.Server.Reports.SelectMany(r => r.Events))
            .Where(e => e.Kind == "app-failed").Select(e => e.Data["error"]).Distinct().ToList();
        Assert.Equal(["server down", "the installer doesn't match the config's hash", "the installer exited with code 1603"], errors);
    }

    [Fact]
    public async Task A_new_version_upgrades_an_app_the_agent_installed()
    {
        var f = new Fakes(Config with { Apps = [Zipper] });
        await f.Steps(3);
        var next = Zipper with { Version = "2.2", Sha256 = new string('c', 64) };
        f.Loop.State.Config = Config with { Apps = [next] };
        await f.Steps(3);
        Assert.Equal(["Example.Zipper 2.1", "Example.Zipper 2.2"], f.Apps.Ran);
        Assert.Equal(next.Sha256, f.Loop.State.InstalledApps[Zipper.Id]);
    }

    [Fact]
    public async Task An_app_removed_from_the_catalog_is_forgotten_not_uninstalled()
    {
        var f = new Fakes(Config with { Apps = [Zipper] });
        await f.Steps(3);
        f.Loop.State.Config = Config;
        await f.Steps(2);
        Assert.Empty(f.Loop.State.InstalledApps);
        Assert.Single(f.Apps.Ran);
        Assert.Single(f.Apps.Entries); // still installed
    }

    // --- Agent update (ADR 0017) ---

    static readonly string NewSha = new('a', 64);
    static readonly AgentConfig Offering = new() { Version = "v1", Agent = new() { Version = "0.2.0", Sha256 = NewSha } };

    [Fact]
    public async Task Updates_itself_once_nobody_is_signed_in()
    {
        var f = new Fakes(Offering);
        f.Sessions.Current = [new(2, "MLAB", "26-385", "active")];
        await f.Steps(60);
        Assert.Equal([NewSha], f.Server.AppDownloads);   // fetched meanwhile, once
        Assert.Empty(f.Update.Started);
        f.Sessions.Current = [];
        await f.Steps(130);                              // the sign-out's wipe first (it gives up after 10 minutes)
        Assert.Equal(["0.2.0"], f.Update.Started);
        Assert.Contains("agent-updating", f.Server.Reports.SelectMany(r => r.Events).Concat(f.Loop.State.PendingEvents).Select(e => e.Kind));
    }

    [Theory]
    [InlineData("0.1.0")]
    [InlineData("0.0.9")]
    public async Task Never_goes_back_to_the_same_or_an_older_version(string offered)
    {
        var f = new Fakes(Offering with { Agent = new() { Version = offered, Sha256 = NewSha } });
        await f.Steps(200);
        Assert.Empty(f.Server.AppDownloads);
        Assert.Empty(f.Update.Started);
    }

    [Fact]
    public async Task Doesnt_update_while_the_server_is_out_of_reach()
    {
        var f = new Fakes(Offering);
        f.Server.Fail = true;                            // the download still works, the check-ins don't
        await f.Steps(200);
        Assert.Empty(f.Update.Started);
        f.Server.Fail = false;
        await f.Steps(130);
        Assert.Equal(["0.2.0"], f.Update.Started);
    }

    [Fact]
    public async Task A_download_that_fails_or_doesnt_match_is_tried_again_and_never_used()
    {
        var f = new Fakes(Offering);
        f.Server.AppDelivers = new string('b', 64);
        await f.Steps(200);                              // 1000 s: at 0 and 900
        Assert.Equal(2, f.Server.AppDownloads.Count);
        Assert.Empty(f.Update.Started);
        Assert.Empty(f.Loop.State.FailedUpdates);        // not the version's fault
        f.Server.AppDelivers = null;
        await f.Steps(200);
        Assert.Equal(["0.2.0"], f.Update.Started);
    }

    [Fact]
    public async Task A_version_that_keeps_failing_here_is_left_alone_until_another_comes()
    {
        var f = new Fakes(Offering);
        f.Update.Broken = "won't run";
        await f.Steps(10);
        Assert.Single(f.Server.AppDownloads);
        await f.Steps(60, 61);                           // past 1 h
        Assert.Equal(2, f.Server.AppDownloads.Count);
        await f.Steps(6 * 60, 61);                       // past 6 h more
        Assert.Equal(3, f.Server.AppDownloads.Count);
        await f.Steps(48 * 60, 61);                      // two days: no more
        Assert.Equal(3, f.Server.AppDownloads.Count);
        Assert.Empty(f.Update.Started);

        f.Update.Broken = null;
        f.Server.Responses.Enqueue(new CheckInResponse { Config = Offering with { Version = "v2", Agent = new() { Version = "0.2.1", Sha256 = new string('c', 64) } } });
        await f.Steps(200);
        Assert.Equal(["0.2.1"], f.Update.Started);
    }

    [Fact]
    public async Task An_undone_update_is_reported_and_waits_before_the_next_try()
    {
        var f = new Fakes(Offering);
        f.Update.Failure = new("0.2.0", NewSha, "the new version didn't check in within 10 minutes");
        await f.Steps(200);
        Assert.Empty(f.Server.AppDownloads);
        var e = Assert.Single(f.Server.Reports.SelectMany(r => r.Events), e => e.Kind == "agent-update-failed");
        Assert.Equal("0.2.0", e.Data["version"]);
        Assert.Equal(1, f.Loop.State.FailedUpdates[NewSha].Count);
    }

    [Fact]
    public async Task The_first_check_in_that_works_is_recorded_once()
    {
        var f = new Fakes(Config);
        f.Update.Awaited = true;
        f.Server.Fail = true;
        await f.Steps(3);
        Assert.Empty(f.Update.CheckIns);
        f.Server.Fail = false;
        await f.Steps(100);
        Assert.Equal(["0.1.0"], f.Update.CheckIns);
        Assert.Single(f.Server.Reports.SelectMany(r => r.Events), e => e.Kind == "agent-updated");
    }

    [Theory]
    [InlineData("0.2", "aa")]
    [InlineData("latest", null)]
    public void A_bad_offer_is_rejected(string v, string? sha) =>
        Assert.NotEmpty(ConfigRules.Validate(new AgentConfig { Agent = new() { Version = v, Sha256 = sha ?? NewSha } }));

    // --- Windows updates (ADR 0018) ---

    static string Uid(int n) => $"00000000-0000-0000-0000-{n:000000000000}";
    static readonly WindowsUpdate November = new(Uid(1), "2026-11 (26300.9900)", "KB1", "26300.9900", "2026-11-10", true);
    static readonly WindowsUpdate December = new(Uid(2), "2026-12 (26300.10251)", "KB2", "26300.10251", "2026-12-08", true);
    static readonly WindowsUpdate DotNet = new(Uid(3), "2026-12 .NET", "KB3", null, "2026-12-08", true);

    static AgentConfig Release(params WindowsUpdate[] updates) =>
        new() { Version = "v1", Updates = new() { Install = updates.Select(u => u.Id).ToList(), RestartFrom = "00:00", RestartTo = "23:59" } };

    static Fakes WithUpdates(AgentConfig cfg)
    {
        var f = new Fakes(cfg);
        f.Updates.Offered = [November, December, DotNet];
        return f;
    }

    static IEnumerable<AgentEvent> Sent(Fakes f) => f.Server.Reports.SelectMany(r => r.Events);

    [Fact]
    public async Task Unreleased_updates_are_reported_and_left_alone()
    {
        var f = WithUpdates(Release());
        await f.Steps(200);
        Assert.Equal([true], f.Updates.Managed);
        Assert.Equal(3, Assert.Single(f.Server.Reports, r => r.Updates is not null).Updates!.Count);   // sent once
        Assert.Empty(f.Updates.Downloaded);
        Assert.Empty(f.Updates.Installed);
        Assert.Equal(0, f.Updates.Restarts);
    }

    [Fact]
    public async Task Installs_whats_released_though_a_newer_one_waits()
    {
        var f = WithUpdates(Release(November, DotNet));
        await f.Steps(100);
        Assert.Equal([November.Id, DotNet.Id], f.Updates.Installed);
        Assert.Equal(1, f.Updates.Restarts);
    }

    [Fact]
    public async Task Of_several_monthly_updates_only_the_newest_installs()
    {
        var f = WithUpdates(Release(November, December));
        await f.Steps(20);
        Assert.Equal(December.Id, f.Updates.Installed.First());
        Assert.DoesNotContain(November.Id, f.Updates.Downloaded.Take(1));
    }

    [Fact]
    public async Task Downloads_while_someone_works_but_installs_and_restarts_only_once_they_left()
    {
        var f = WithUpdates(Release(December));
        f.Sessions.Current = [new(2, "MLAB", "26-385", "active")];
        await f.Steps(100);
        Assert.Equal([December.Id], f.Updates.Downloaded);
        Assert.Empty(f.Updates.Installed);
        f.Updates.Pending = true;                 // as if one from before still waited
        await f.Steps(100);
        Assert.Equal(0, f.Updates.Restarts);
        f.Sessions.Current = [];
        f.Updates.Pending = false;
        await f.Steps(100);
        Assert.Equal([December.Id], f.Updates.Installed);
        Assert.Equal(1, f.Updates.Restarts);
    }

    [Fact]
    public async Task The_server_knows_before_the_pc_restarts()
    {
        var f = WithUpdates(Release(December));
        f.Updates.Pending = false;
        await f.Steps(8);
        var restart = Sent(f).SingleOrDefault(e => e.Kind == "update-restart");
        if (f.Updates.Restarts > 0) Assert.NotNull(restart);
        await f.Steps(50);
        Assert.Equal(1, f.Updates.Restarts);
        Assert.Equal(December.Id, Sent(f).Single(e => e.Kind == "update-restart").Data["ids"]);
    }

    [Fact]
    public async Task Restarts_though_telling_the_server_takes_a_while()
    {
        var f = WithUpdates(Release());
        await f.Steps(5);
        f.Updates.Pending = true;
        for (var i = 0; i < 40 && f.Updates.Restarts == 0; i++)
        {
            var answer = f.Server.Hang = new();   // a check-in is under way for a few steps, as over a network
            await f.Steps(3);
            answer.SetResult(new CheckInResponse());
            await f.Steps(1);
        }
        Assert.Equal(1, f.Updates.Restarts);
    }

    [Fact]
    public async Task Doesnt_restart_in_lesson_hours_nor_again_and_again()
    {
        var f = WithUpdates(Release());
        f.Updates.Pending = true;
        var local = TimeOnly.FromDateTime(f.Time.GetLocalNow().DateTime);
        f.Loop.State.Config = Release() with { Updates = new() { RestartFrom = local.AddHours(3).ToString("HH:mm"), RestartTo = local.AddHours(4).ToString("HH:mm") } };
        await f.Steps(60, 60);                    // the first hour
        Assert.Equal(0, f.Updates.Restarts);
        await f.Steps(150, 60);
        Assert.Equal(1, f.Updates.Restarts);
        f.Updates.Pending = true;                 // the restart didn't help
        await f.Steps(20, 60);
        Assert.Equal(1, f.Updates.Restarts);
    }

    [Fact]
    public async Task A_failure_is_reported_the_second_time_and_only_once()
    {
        var f = WithUpdates(Release(DotNet));
        f.Updates.InstallError = "0x800F0922";
        await f.Steps(20);
        Assert.Single(f.Updates.Installed);
        Assert.DoesNotContain(Sent(f), e => e.Kind == "update-failed");
        await f.Steps(4 * 24 * 60, 60);
        Assert.InRange(f.Updates.Installed.Count, 4, 6);
        Assert.Equal("0x800F0922", Assert.Single(Sent(f), e => e.Kind == "update-failed").Data["error"]);
    }

    [Fact]
    public async Task Without_the_setting_windows_updates_itself_again()
    {
        var f = WithUpdates(Release());
        await f.Steps(5);
        f.Server.Responses.Enqueue(new CheckInResponse { Config = new() { Version = "v2" } });
        await f.Steps(20);
        Assert.Equal([true, false], f.Updates.Managed);
        Assert.False(f.Loop.State.UpdatesManaged);
        var never = new Fakes(Config);
        await never.Steps(20);
        Assert.Empty(never.Updates.Managed);
        Assert.Equal(0, never.Updates.Searches);
    }

    [Fact]
    public void A_bad_updates_config_is_rejected()
    {
        Assert.NotEmpty(ConfigRules.Validate(new() { Updates = new() { Install = ["x'; rm"] } }));
        Assert.NotEmpty(ConfigRules.Validate(new() { Updates = new() { RestartFrom = "25:00" } }));
        Assert.Empty(ConfigRules.Validate(new() { Updates = new() { Install = [Uid(1)] } }));
    }

    sealed class FakeDc : IDcProbe
    {
        public bool Reachable = true;
        /// <summary>Set: the probe never answers, as with a DC that is down but the network up.</summary>
        public TaskCompletionSource<bool>? Hang;
        public Task<bool> IsReachableAsync(CancellationToken ct) => Hang?.Task ?? Task.FromResult(Reachable);
        public int ClockSyncs;
        public void SyncClock() => ClockSyncs++;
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
        public bool Exists, Enabled, DisableFails;
        public string Password = "";
        public void Ensure(string name) => Exists = true;
        public void Enable(string name, string password) => (Enabled, Password) = (true, password);
        public void SetPassword(string name, string password) => Password = password;
        public void Disable(string name)
        {
            if (DisableFails) throw new UnauthorizedAccessException("access denied");
            (Enabled, Password) = (false, Passwords.Random());
        }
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
        public int Resolves;
        public string? ResolveSid(string account)
        {
            Resolves++;
            return Resolve.GetValueOrDefault(account);
        }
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
        /// <summary>False: no WLAN service yet, as early in boot.</summary>
        public bool CanWatch = true;
        public int WatchAttempts;
        public IDisposable? WatchChanges(Action changed)
        {
            WatchAttempts++;
            if (!CanWatch) return null;
            Changed = changed;
            return new Unwatch(this);
        }

        /// <summary>Set by whoever hands the fake an account to watch at dispose.</summary>
        public FakeAccount? Account;
        public bool ClosedWithAccountOpen;

        sealed class Unwatch(FakeWifi wifi) : IDisposable
        {
            public void Dispose()
            {
                wifi.Changed = null;
                if (wifi.Account?.Enabled == true) wifi.ClosedWithAccountOpen = true;
            }
        }
    }

    sealed class FakeWallpaper : IWallpaper
    {
        public readonly List<string> Installed = [];
        public void Install(byte[] jpeg) => Installed.Add(Convert.ToHexStringLower(System.Security.Cryptography.SHA256.HashData(jpeg)));
        public void InstallDefault() => Installed.Add("default");
        public readonly List<string> Did = [];   // in order, with what's enforced and shown
        public bool EnforceFails;
        public void Enforce(bool on)
        {
            if (EnforceFails) throw new UnauthorizedAccessException("no");
            Did.Add($"{(on ? "enforce" : "release")} {Installed.LastOrDefault()?[..7]}");
        }
        public void Show(int session, bool giveBack) => Did.Add($"show {session}{(giveBack ? " own" : "")}");
    }

    sealed class FakeLanguage : ILanguage
    {
        public readonly List<string> Set = [];
        public bool Fails;
        public string? Busy;
        public string? Waits;   // what SetAsync says while Windows Update has work left

        public Task<string?> SetAsync(string tag, CancellationToken ct)
        {
            if (Waits is not null) return Task.FromResult<string?>(Waits);
            Set.Add(tag);
            return Fails ? Task.FromException<string?>(new InvalidOperationException("no Windows Update")) : Task.FromResult<string?>(null);
        }

        string? ILanguage.Busy() => Busy;

        public int Resumed;
        void ILanguage.ResumeUpdates() => Resumed++;
    }

    sealed class FakeSignIn : ISignInRights
    {
        public List<string> Holders = [AgentLoop.Administrators, "S-1-5-32-545", "S-1-5-32-551"];
        public int Writes;
        public bool Fails;
        public IReadOnlyList<string> Read() => [.. Holders];
        public void Write(IReadOnlyList<string> sids)
        {
            if (Fails) throw new InvalidOperationException("denied");
            Writes++;
            Holders = [.. sids];
        }
    }

    internal sealed class FakeAdmins : ILocalAdmins
    {
        public List<string> Members = [Machine + "-500", Domain + "-512"];
        public int Changes;
        public bool Fails;
        public IReadOnlyList<string> Read() => [.. Members];
        public void Add(string sid) => Change(() => Members.Add(sid));
        public void Remove(string sid) => Change(() => Members.Remove(sid));
        void Change(Action change)
        {
            if (Fails) throw new InvalidOperationException("denied");
            Changes++;
            change();
        }
    }

    sealed class FakeRecovery : IRecovery
    {
        public bool On = true;
        public bool Fails;
        public readonly List<bool> Set = [];

        public bool IsOn() => On;

        public Task SetAsync(bool on, CancellationToken ct)
        {
            Set.Add(on);
            if (Fails) return Task.FromException(new InvalidOperationException("no recovery partition"));
            On = on;
            return Task.CompletedTask;
        }
    }

    sealed class FakeUpdates : IWindowsUpdates
    {
        public List<WindowsUpdate> Offered = [];
        public readonly List<bool> Managed = [];
        public readonly List<string> Downloaded = [];
        public readonly List<string> Installed = [];
        public string? InstallError;
        public bool Pending;
        public int Searches, Restarts;
        public void SetManaged(bool on) => Managed.Add(on);
        public Task<IReadOnlyList<WindowsUpdate>> SearchAsync(CancellationToken ct)
        {
            Searches++;
            return Task.FromResult<IReadOnlyList<WindowsUpdate>>(Offered.ToList());
        }
        public Task<IReadOnlyList<UpdateResult>> GetAsync(IReadOnlyList<string> ids, bool install, CancellationToken ct)
        {
            (install ? Installed : Downloaded).AddRange(ids);
            if (install && InstallError is null) { Offered.RemoveAll(u => ids.Contains(u.Id)); Pending = true; }
            return Task.FromResult<IReadOnlyList<UpdateResult>>(ids.Select(i => new UpdateResult(i, install ? InstallError : null)).ToList());
        }
        public bool RestartPending() => Pending;
        public string Build() => "26300.10100";
        public void Restart() { Restarts++; Pending = false; }
    }

    sealed class FakeUpdate : ISelfUpdate
    {
        public readonly List<string> Started = [];
        public readonly List<string> CheckIns = [];
        public bool Awaited;
        public string? Broken;
        public FailedUpdate? Failure;
        public string NewFile() => @"C:\ProgramData\MLab\Update\mlab-agent-new.exe";
        public void Check(AgentUpdateConfig update) { if (Broken is not null) throw new InvalidDataException(Broken); }
        public void Start(AgentUpdateConfig update) => Started.Add(update.Version);
        public bool CheckedIn(string version) { CheckIns.Add(version); return Awaited; }
        public FailedUpdate? TakeFailure() { var f = Failure; Failure = null; return f; }
    }

    sealed class FakeApps : IApps
    {
        public List<InstalledApp> Entries = [];
        public readonly List<string> Ran = [];
        public readonly List<string> Deleted = [];
        public int ExitCode;
        public bool ListFails;
        public List<StartProgram> Programs = [];
        public IReadOnlyList<StartProgram> StartMenu() => Programs.ToList();

        public IReadOnlyList<InstalledApp> List() => ListFails ? throw new IOException("registry") : Entries.ToList();
        public string InstallerPath(AppConfig app) => $@"C:\ProgramData\MLab\Apps\{app.Sha256}.{app.Type}";
        public void Delete(string file) => Deleted.Add(file);

        public Task<int> RunAsync(AppConfig app, string file, CancellationToken ct)
        {
            Ran.Add($"{app.Id} {app.Version}");
            if (ExitCode is 0 or 3010 && app.Detect is { } key && !Entries.Any(e => e.Key == key))
                Entries.Add(new InstalledApp(key, app.Name, app.Version, null));
            return Task.FromResult(ExitCode);
        }
    }

    internal sealed class FakeActivity : IActivitySource
    {
        public List<UserProcess> Running = [];
        public readonly List<DnsLookup> Queued = [];
        public readonly List<bool> WebLog = [];
        public bool FailWebLog;
        public IReadOnlyList<UserProcess> Processes() => Running.ToList();
        public void SetWebLog(bool on)
        {
            if (FailWebLog) throw new InvalidOperationException("no event log");
            WebLog.Add(on);
        }
        public IReadOnlyList<DnsLookup> Lookups()
        {
            var lookups = Queued.ToList();
            Queued.Clear();
            return lookups;
        }
    }

    sealed class FakeVeyon : IVeyon
    {
        public bool Installed { get; set; }
        public readonly List<string> Applied = [];
        public void Apply(VeyonConfig config) => Applied.Add(config.Version);
        /// <summary>The number of rooms and PCs in each room list set.</summary>
        public readonly List<int> RoomLists = [];
        public void SetRooms(IReadOnlyList<VeyonNetworkObject> objects) => RoomLists.Add(objects.Count);
    }

    sealed class FakeServer : IServerClient
    {
        public readonly Queue<CheckInResponse> Responses = new();
        public readonly List<StatusReport> Reports = [];
        public bool Fail;
        public int Attempts;
        /// <summary>Set to make check-ins hang until it's completed, like an unreachable server.</summary>
        public TaskCompletionSource<CheckInResponse>? Hang;

        public byte[] WallpaperImage = [];
        public bool WallpaperFails;
        public int WallpaperFetches;

        /// <summary>The hash of what a download delivers; null delivers the right file.</summary>
        public string? AppDelivers;
        public bool AppDownloadFails;
        public readonly List<string> AppDownloads = [];

        public Task<string> DownloadAppAsync(string sha256, string file, CancellationToken ct)
        {
            AppDownloads.Add(sha256);
            return AppDownloadFails ? Task.FromException<string>(new HttpRequestException("server down")) : Task.FromResult(AppDelivers ?? sha256);
        }

        public Task<byte[]> GetWallpaperAsync(CancellationToken ct)
        {
            WallpaperFetches++;
            return WallpaperFails ? Task.FromException<byte[]>(new HttpRequestException("server down")) : Task.FromResult(WallpaperImage);
        }

        public Task<CheckInResponse> CheckInAsync(StatusReport report, CancellationToken ct)
        {
            Attempts++;
            if (Hang is not null) return Hang.Task;
            if (Fail) throw new HttpRequestException("server down");
            Reports.Add(report);
            return Task.FromResult(Responses.TryDequeue(out var r) ? r : new CheckInResponse());
        }
    }

    sealed class FakeShared : ISharedFolders
    {
        public readonly FakeTree Tree = new FakeTree()
            .Dir(@"C:\", SharedFoldersTests.DriveRoot)
            .Dir(@"C:\ProgramData", SharedFoldersTests.ProgramData)
            .Dir(@"C:\Users")
            .Dir(@"C:\Users\Public", SharedFoldersTests.Public)
            .Dir(@"C:\$Recycle.Bin");
        public readonly Dictionary<string, string> Restored = new(StringComparer.OrdinalIgnoreCase);
        public List<ScheduledTaskInfo> TaskList = [];
        public readonly List<string> DeletedTasks = [];
        public IReadOnlyList<string> CloseRoots => [@"C:\", @"C:\ProgramData", @"C:\Users\Public"];
        public IReadOnlyList<string> SweepRoots => [@"C:\", @"C:\Users\Public"];
        public IReadOnlyList<string> AlwaysCheck => [@"C:\$Recycle.Bin"];
        public IReadOnlyList<string> NeverSweep => [@"C:\Users"];
        public IFileTree Files => Tree;
        public string ReadSddl(string folder) => "D:before " + folder;
        public IReadOnlyList<AceInfo> ReadAcl(string folder) => Tree[folder].Acl;
        public void WriteAcl(string folder, IReadOnlyList<AceInfo> acl) => Tree[folder].Acl = acl;
        public void WriteSddl(string folder, string sddl) => Restored[folder] = sddl;
        public IReadOnlyList<ScheduledTaskInfo> Tasks() => TaskList;
        public void DeleteTask(string path) => DeletedTasks.Add(path);
    }

    sealed class FakeStore : IStateStore
    {
        public AgentState State = new();
        public AgentState Load() => State;
        public void Save(AgentState state) => State = state;
    }
}
