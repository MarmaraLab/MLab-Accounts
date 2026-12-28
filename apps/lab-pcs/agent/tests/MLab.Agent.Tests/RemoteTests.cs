using MLab.Agent.Core;

namespace MLab.Agent.Tests;

/// <summary>Wi-Fi drops, remote commands, SSH and staying awake (ADR 0032).</summary>
public partial class AgentLoopTests
{
    const string Key = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA";
    static readonly string Archive = new('a', 64);
    static readonly AgentConfig RemoteOn = new() { Version = "r1", Remote = true };

    static AgentCommand Run(string id, string script = "hostname") => new() { Id = id, Kind = "run", Script = script, Seconds = 60 };

    AgentCommand SshOpen(Fakes f, int minutes = 60) => new()
    {
        Id = "s1", Kind = "ssh-open", PublicKey = Key, From = "10.0.0.2", Sha256 = Archive,
        Until = f.Time.GetUtcNow().AddMinutes(minutes),
    };

    static IReadOnlyList<CommandResult> Results(Fakes f) => f.Server.Reports.SelectMany(r => r.Results).ToList();
    static IReadOnlyList<AgentEvent> Sent(Fakes f, string kind) =>
        f.Server.Reports.SelectMany(r => r.Events).Concat(f.Loop.State.PendingEvents).DistinctBy(e => e.Id).Where(e => e.Kind == kind).ToList();

    // --- Windows' logs ---

    [Fact]
    public void Reads_a_disconnect_from_windows_own_xml()
    {
        var entry = PcLogEntry.Parse("""
            <Event xmlns='http://schemas.microsoft.com/win/2004/08/events/event'><System><Provider Name='Microsoft-Windows-WLAN-AutoConfig'/>
            <EventID>8003</EventID><TimeCreated SystemTime='2026-01-05T06:35:03.1234567Z'/><EventRecordID>412</EventRecordID></System>
            <EventData><Data Name='InterfaceGuid'>{11111111-2222-3333-4444-555555555555}</Data><Data Name='ProfileName'>Okul</Data>
            <Data Name='SSID'>Okul</Data><Data Name='Reason'>Ağ bağlantısı sürücü tarafından kesildi. </Data><Data Name='ReasonCode'>3</Data></EventData></Event>
            """);
        Assert.Equal((412, 8003), (entry.Record, entry.Id));
        var e = PcLogEvents.From(PcLogEvents.WifiLog, entry)!;
        Assert.Equal("wifi-disconnected", e.Kind);
        Assert.Equal(entry.Time, e.Time);
        Assert.Equal("Ağ bağlantısı sürücü tarafından kesildi.", e.Data["reason"]);
        Assert.Equal(("Okul", "3"), (e.Data["ssid"], e.Data["code"]));
        Assert.Equal(e.Id, PcLogEvents.From(PcLogEvents.WifiLog, entry)!.Id); // read twice, stored once
    }

    [Fact]
    public async Task Reports_drops_with_their_own_time_and_reads_on_from_there()
    {
        var f = new Fakes(RemoteOn);
        var at = f.Time.GetUtcNow().AddHours(-1);
        f.Log.Wifi.Add(new PcLogEntry(7, at, 8003, new Dictionary<string, string> { ["SSID"] = "Okul", ["ReasonCode"] = "3" }));
        f.Log.System.Add(new PcLogEntry(90, at, 42, new Dictionary<string, string>()));
        await f.Steps(12);
        Assert.Equal(at, Assert.Single(Sent(f, "wifi-disconnected")).Time);
        Assert.Single(Sent(f, "pc-slept"));
        Assert.Equal(7, f.Store.State.LogRecords[PcLogEvents.WifiLog]);
        Assert.Equal(7, f.Log.Asked.Last(a => a.Log == PcLogEvents.WifiLog).After);
    }

    [Fact]
    public async Task Repeated_failures_to_connect_are_told_once()
    {
        var f = new Fakes(RemoteOn);
        for (var i = 0; i < 20; i++)
            f.Log.Wifi.Add(new PcLogEntry(i + 1, f.Time.GetUtcNow().AddSeconds(i * 5), 8002,
                new Dictionary<string, string> { ["SSID"] = "Okul", ["ReasonCode"] = "163851" }));
        await f.Steps(5);
        Assert.Single(Sent(f, "wifi-failed"));
    }

    [Fact]
    public async Task Tells_when_contact_was_lost_and_whether_the_wifi_was_up()
    {
        var f = new Fakes(RemoteOn);
        f.Wifi.Ifaces = [new WifiInterface(If, "Wi-Fi", true, true, true, "Okul")];
        await f.Steps(1);
        f.Server.Fail = true;
        await f.Steps(30);
        f.Server.Fail = false;
        await f.Steps(70);
        var lost = Assert.Single(Sent(f, "contact-lost"));
        Assert.Equal("connected", lost.Data["wifi"]);
        Assert.True(DateTimeOffset.Parse(lost.Data["until"]!) - lost.Time > TimeSpan.FromMinutes(2));
    }

    // --- Commands ---

    [Fact]
    public async Task Runs_a_command_and_sends_what_it_said_at_once()
    {
        var f = new Fakes(RemoteOn);
        f.Shell.Outcome = new ShellOutcome(0, "LAB1-PC07\n", false, false);
        f.Server.Responses.Enqueue(new CheckInResponse { Commands = [Run("c1")], NextSeconds = 5 });
        await f.Steps(3);
        Assert.Equal(["hostname"], f.Shell.Ran);
        Assert.Equal(new CommandResult { Id = "c1", ExitCode = 0, Output = "LAB1-PC07\n" }, Assert.Single(Results(f)));
        Assert.Empty(f.Store.State.PendingResults);
    }

    [Fact]
    public async Task Runs_nothing_unless_the_server_config_allows_it()
    {
        var f = new Fakes(Config);
        f.Server.Responses.Enqueue(new CheckInResponse { Commands = [Run("c1"), SshOpen(f)] });
        await f.Steps(3);
        Assert.Empty(f.Shell.Ran);
        Assert.Empty(f.Ssh.Opened);
        Assert.Equal("off", Assert.Single(Results(f)).Error);
        Assert.Single(Sent(f, "ssh-failed"));
    }

    [Fact]
    public async Task Keeps_a_result_until_the_server_has_it()
    {
        var f = new Fakes(RemoteOn);
        f.Shell.Hang = new();
        f.Server.Responses.Enqueue(new CheckInResponse { Commands = [Run("c1")] });
        await f.Steps(2);
        f.Server.Fail = true;
        f.Shell.Hang.SetResult(new ShellOutcome(0, "x", false, false));
        await f.Steps(20);
        Assert.Empty(Results(f));
        Assert.Single(f.Store.State.PendingResults);
        f.Server.Fail = false;
        await f.Steps(70);
        Assert.Single(Results(f));
        Assert.Single(f.Shell.Ran);
    }

    [Fact]
    public async Task Commands_run_one_after_another()
    {
        var f = new Fakes(RemoteOn);
        f.Shell.Hang = new();
        f.Server.Responses.Enqueue(new CheckInResponse { Commands = [Run("c1", "one"), Run("c2", "two")] });
        await f.Steps(4);
        Assert.Equal(["one"], f.Shell.Ran);
        f.Shell.Hang.SetResult(new ShellOutcome(0, "", false, false));
        await f.Steps(4);
        Assert.Equal(["one", "two"], f.Shell.Ran);
        Assert.Equal(["c1", "c2"], Results(f).Select(r => r.Id));
    }

    [Fact]
    public async Task A_command_that_took_the_agent_down_is_reported_and_not_run_again()
    {
        var f = new Fakes(RemoteOn, s => s.RunningCommand = "c1");
        await f.Steps(2);
        Assert.Equal("stopped", Assert.Single(Results(f)).Error);
        Assert.Empty(f.Shell.Ran);
    }

    [Theory]
    [InlineData("")]
    [InlineData(null)]
    public async Task Refuses_an_empty_command(string? script)
    {
        var f = new Fakes(RemoteOn);
        f.Server.Responses.Enqueue(new CheckInResponse { Commands = [new AgentCommand { Id = "c1", Kind = "run", Script = script }] });
        await f.Steps(2);
        Assert.Equal("bad", Assert.Single(Results(f)).Error);
    }

    [Fact]
    public async Task Doesnt_start_a_command_that_comes_too_late()
    {
        var f = new Fakes(RemoteOn);
        f.Server.Responses.Enqueue(new CheckInResponse { Commands = [Run("c1") with { Until = f.Time.GetUtcNow().AddSeconds(-1) }] });
        await f.Steps(2);
        Assert.Equal("late", Assert.Single(Results(f)).Error);
        Assert.Empty(f.Shell.Ran);
    }

    [Fact]
    public async Task Waits_with_its_own_update_while_a_command_runs()
    {
        var f = new Fakes(RemoteOn with { Agent = new AgentUpdateConfig { Version = "0.2.0", Sha256 = new string('b', 64) } });
        f.Shell.Hang = new();
        f.Server.Responses.Enqueue(new CheckInResponse { Commands = [Run("c1")] });
        await f.Steps(6);
        Assert.Empty(Sent(f, "agent-updating"));
        f.Shell.Hang.SetResult(new ShellOutcome(0, "", false, false));
        await f.Steps(6);
        Assert.Single(Sent(f, "agent-updating"));
    }

    // --- SSH ---

    static async Task Settle(Fakes f, int steps = 4)
    {
        for (var i = 0; i < steps; i++)
        {
            await f.Steps(1);
            await Task.Delay(20); // closing runs on a thread of its own
        }
    }

    [Fact]
    public async Task Opens_ssh_and_closes_it_on_time_without_the_server()
    {
        var f = new Fakes(RemoteOn);
        f.Server.Responses.Enqueue(new CheckInResponse { Commands = [SshOpen(f, minutes: 5)] });
        await Settle(f);
        Assert.Equal((Key, "10.0.0.2"), (f.Ssh.Opened.Single().PublicKey, f.Ssh.Opened.Single().From));
        Assert.Equal([Archive], f.Server.AppDownloads);
        Assert.Equal("ssh-ed25519 HOST", f.Server.Reports.Last().SshHostKey);
        Assert.True(f.Store.State.SshOpen);
        f.Server.Fail = true;
        f.Time.Advance(TimeSpan.FromMinutes(5));
        await Settle(f);
        Assert.False(f.Ssh.IsRunning);
        Assert.False(f.Store.State.SshOpen);
        Assert.Contains("ssh-closed", f.PendingKinds);
    }

    [Fact]
    public async Task Closes_ssh_when_told_or_when_the_server_switches_it_off()
    {
        var f = new Fakes(RemoteOn);
        f.Server.Responses.Enqueue(new CheckInResponse { Commands = [SshOpen(f)] });
        await Settle(f);
        f.Server.Responses.Enqueue(new CheckInResponse { Commands = [new AgentCommand { Id = "x", Kind = "ssh-close" }] });
        await Settle(f, 12);
        Assert.False(f.Ssh.IsRunning);

        f.Server.Responses.Enqueue(new CheckInResponse { Commands = [SshOpen(f)] });
        await Settle(f, 12);
        Assert.True(f.Ssh.IsRunning);
        f.Server.Responses.Enqueue(new CheckInResponse { Config = RemoteOn with { Version = "r2", Remote = false } });
        await Settle(f, 12);
        Assert.False(f.Ssh.IsRunning);
    }

    [Fact]
    public async Task Closes_ssh_an_earlier_run_left_open_and_keeps_trying()
    {
        var f = new Fakes(RemoteOn, s => s.SshOpen = true);
        f.Ssh.CloseFails = true;
        await Settle(f);
        Assert.True(f.Store.State.SshOpen);
        f.Ssh.CloseFails = false;
        await Settle(f, 10);
        Assert.False(f.Store.State.SshOpen);
    }

    [Fact]
    public async Task Closes_ssh_as_the_agent_stops()
    {
        var f = new Fakes(RemoteOn);
        f.Server.Responses.Enqueue(new CheckInResponse { Commands = [SshOpen(f)] });
        await Settle(f);
        f.Loop.Stop();
        Assert.False(f.Ssh.IsRunning);
        Assert.False(f.Store.State.SshOpen);
    }

    [Fact]
    public async Task An_archive_with_the_wrong_hash_opens_nothing()
    {
        var f = new Fakes(RemoteOn);
        f.Server.AppDelivers = new string('0', 64);
        f.Server.Responses.Enqueue(new CheckInResponse { Commands = [SshOpen(f)] });
        await Settle(f, 6);
        Assert.Empty(f.Ssh.Opened);
        Assert.Single(Sent(f, "ssh-failed"));
        Assert.False(f.Store.State.SshOpen);
    }

    [Theory]
    [InlineData("command=\"calc\" " + Key, "10.0.0.2")]
    [InlineData(Key + "\nssh-ed25519 AAAA", "10.0.0.2")]
    [InlineData(Key + "\n", "10.0.0.2")]
    [InlineData(Key, "0.0.0.0")]
    [InlineData(Key, "any")]
    [InlineData(Key, "10.0.0.2 program=x")]
    [InlineData(Key, "::1")]
    public void Refuses_keys_with_options_and_odd_addresses(string key, string from)
    {
        var now = DateTimeOffset.UnixEpoch;
        var c = new AgentCommand { Kind = "ssh-open", PublicKey = key, From = from, Sha256 = Archive, Until = now.AddHours(1) };
        Assert.Null(RemoteRules.Ssh(c, now));
        Assert.NotNull(RemoteRules.Ssh(c with { PublicKey = Key, From = "10.0.0.2" }, now));
    }

    [Fact]
    public void Ssh_never_stays_open_longer_than_its_limit()
    {
        var now = DateTimeOffset.UnixEpoch;
        var c = new AgentCommand { PublicKey = Key, From = "10.0.0.2", Sha256 = Archive, Until = now.AddDays(30) };
        Assert.Equal(now + RemoteRules.MaxSsh, RemoteRules.Ssh(c, now)!.Until);
        Assert.Null(RemoteRules.Ssh(c with { Until = now }, now));
    }

    // --- Sleep ---

    [Fact]
    public async Task Stays_awake_plugged_in_and_on_battery_only_while_a_command_runs()
    {
        var f = new Fakes(RemoteOn with { KeepAwake = true });
        await f.Steps(1);
        Assert.True(f.Power.Awake);
        f.Power.PluggedIn = false;
        await f.Steps(1);
        Assert.False(f.Power.Awake);
        f.Shell.Hang = new();
        f.Server.Responses.Enqueue(new CheckInResponse { Commands = [Run("c1")] });
        await f.Steps(8);
        Assert.True(f.Power.Awake);
        f.Shell.Hang.SetResult(new ShellOutcome(0, "", false, false));
        await f.Steps(2);
        Assert.False(f.Power.Awake);
    }

    sealed class FakeLog : IPcLog
    {
        public readonly List<PcLogEntry> Wifi = [], System = [];
        public readonly List<(string Log, long After)> Asked = [];

        public PcLogRead Read(string log, long after, DateTimeOffset since, int max)
        {
            Asked.Add((log, after));
            var all = log == PcLogEvents.WifiLog ? Wifi : System;
            var entries = all.Where(e => e.Record > after && (after > 0 || e.Time >= since)).Take(max).ToList();
            return new PcLogRead(entries, entries.Count > 0 ? entries[^1].Record : after);
        }
    }

    sealed class FakeShell : IRemoteShell
    {
        public readonly List<string> Ran = [];
        public ShellOutcome Outcome = new(0, "", false, false);
        public TaskCompletionSource<ShellOutcome>? Hang;

        public Task<ShellOutcome> RunAsync(string script, TimeSpan limit, CancellationToken ct)
        {
            Ran.Add(script);
            return Hang?.Task ?? Task.FromResult(Outcome);
        }
    }

    sealed class FakeSsh : IRemoteSsh
    {
        public readonly List<SshRequest> Opened = [];
        public bool CloseFails;
        public volatile bool Running;
        public string? ArchiveFile(string sha256) => @"C:\openssh.zip";

        public Task<string> OpenAsync(SshRequest request, CancellationToken ct)
        {
            Opened.Add(request);
            Running = true;
            return Task.FromResult("ssh-ed25519 HOST");
        }

        public bool IsRunning => Running;

        public void Close()
        {
            if (CloseFails) throw new InvalidOperationException("its profile is still in use");
            Running = false;
        }
    }

    sealed class FakePower : IPower
    {
        public bool PluggedIn { get; set; } = true;
        public bool Awake;
        public void KeepAwake(bool on) => Awake = on;
    }
}
