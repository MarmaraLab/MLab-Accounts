using MLab.Agent.Core;

namespace MLab.Agent.Tests;

public class ActivityLogTests
{
    const string User = @"MLAB\25-1409";
    static readonly DateTimeOffset T0 = DateTimeOffset.FromUnixTimeSeconds(1765000000);
    static readonly ActivityConfig All = new() { Sessions = true, Apps = true, Web = true };
    static readonly SessionInfo[] Signed = [new(2, "MLAB", "25-1409", "active")];

    static UserProcess Proc(int pid, string path, string name, string user = User, int session = 2, bool autoStart = false) =>
        new(pid, session, user, path, name, autoStart);

    [Theory]
    [InlineData("www.youtube.com", "youtube.com")]
    [InlineData("i.ytimg.com.", "ytimg.com")]
    [InlineData("WWW.EBA.GOV.TR", "eba.gov.tr")]
    [InlineData("news.bbc.co.uk", "bbc.co.uk")]
    [InlineData("ornek-lisesi.meb.k12.tr", "ornek-lisesi.meb.k12.tr")]
    [InlineData("example.com", "example.com")]
    [InlineData("tr", null)]
    [InlineData("10.0.0.5", null)]
    [InlineData("fe80::1", null)]
    [InlineData("printer.local", null)]
    [InlineData("5.1.168.192.in-addr.arpa", null)]
    [InlineData("dc1.ad.mlab.test", null)]
    [InlineData("www.msftconnecttest.com", null)]
    [InlineData("a..b.com", null)]
    public void Site_of_a_lookup(string name, string? site) =>
        Assert.Equal(site, ActivityLog.SiteOf(name, ["ad.mlab.test", "msftconnecttest.com"]));

    [Theory]
    [InlineData(@"C:\Program Files\Google\Chrome\Application\chrome.exe", false, true)]
    [InlineData(@"C:\Users\25-1409\Downloads\game.exe", false, true)]
    [InlineData(@"C:\Windows\System32\notepad.exe", false, true)]
    [InlineData(@"c:\windows\system32\CMD.EXE", false, true)]
    [InlineData(@"C:\Windows\explorer.exe", false, false)]
    [InlineData(@"C:\Windows\SystemApps\MicrosoftWindows.Client.CBS_cw5n1h2txyewy\SearchHost.exe", false, false)]
    [InlineData(@"C:\Program Files (x86)\Microsoft\EdgeWebView\Application\131.0\msedgewebview2.exe", false, false)]
    [InlineData(@"C:\Program Files\Veyon\veyon-worker.exe", false, false)]
    [InlineData(@"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe", true, true)]
    public void Which_processes_are_apps(string path, bool autoStart, bool app) =>
        Assert.Equal(app, ActivityLog.IsApp(Proc(1, path, "x", autoStart: autoStart)));

    [Fact]
    public void The_dns_log_is_closed_to_everyone_but_system_and_administrators()
    {
        // Windows 11's own access list for the DNS client's channel, with a shortened capability SID.
        const string windows = "O:BAG:SYD:(A;;0x2;;;S-1-15-2-1)(A;;0x2;;;S-1-15-3-1024-31)(A;;0xf0007;;;SY)(A;;0x7;;;BA)"
            + "(A;;0x7;;;SO)(A;;0x3;;;IU)(A;;0x3;;;SU)(A;;0x3;;;S-1-5-3)(A;;0x3;;;S-1-5-33)(A;;0x1;;;S-1-5-32-573)";
        Assert.Equal("O:BAG:SYD:(A;;0x2;;;S-1-15-2-1)(A;;0x2;;;S-1-15-3-1024-31)(A;;0xf0007;;;SY)(A;;0x7;;;BA)"
            + "(A;;0x2;;;SO)(A;;0x2;;;IU)(A;;0x2;;;SU)(A;;0x2;;;S-1-5-3)(A;;0x2;;;S-1-5-33)",
            ActivityLog.ReadableByAdminsOnly(windows));
        Assert.Equal("O:BAG:SYD:(A;;0x7;;;BA)", ActivityLog.ReadableByAdminsOnly("O:BAG:SYD:(A;;0x7;;;BA)(A;;GA;;;WD)(A;;FA;;;IU)"));
    }

    sealed class Source : IActivitySource
    {
        public List<UserProcess> Running = [];
        public List<DnsLookup> Queued = [];
        public IReadOnlyList<UserProcess> Processes() => Running;
        public void SetWebLog(bool on) { }
        public IReadOnlyList<DnsLookup> Lookups()
        {
            var l = Queued.ToList();
            Queued.Clear();
            return l;
        }
    }

    [Fact]
    public void Starts_quietly_then_logs_changes()
    {
        var log = new ActivityLog();
        var source = new Source { Running = [Proc(10, @"C:\Apps\paint.exe", "Paint.NET")] };
        Assert.Empty(log.Step(All, Signed, source, T0)); // already signed in, already open

        source.Running = [Proc(10, @"C:\Apps\paint.exe", "Paint.NET"), Proc(11, @"C:\Apps\game.exe", "Game"),
            Proc(12, @"C:\Apps\game.exe", "Game"), Proc(13, @"C:\Apps\other.exe", "Other", user: @"MLAB\25-9999")];
        var opened = log.Step(All, Signed, source, T0.AddSeconds(5));
        Assert.Equal([("app-open", "Game", @"C:\Apps\game.exe")], opened.Select(r => (r.Kind, r.Name, r.Detail)));

        source.Running = [Proc(12, @"C:\Apps\game.exe", "Game")]; // one of two processes left: still open
        Assert.Equal([("app-close", "Paint.NET")], log.Step(All, Signed, source, T0.AddSeconds(10)).Select(r => (r.Kind, r.Name)));
    }

    [Fact]
    public void A_site_is_logged_again_only_after_thirty_seconds_and_only_for_user_apps()
    {
        var log = new ActivityLog();
        var source = new Source { Running = [Proc(10, @"C:\Apps\browser.exe", "Browser")] };
        log.Step(All, Signed, source, T0);
        source.Queued = [new(T0, 10, "www.youtube.com"), new(T0.AddSeconds(29), 10, "m.youtube.com"),
            new(T0, 4242, "www.example.com"), new(T0.AddSeconds(30), 10, "youtube.com")];
        var sites = log.Step(All, Signed, source, T0.AddMinutes(1));
        Assert.Equal([T0, T0.AddSeconds(30)], sites.Select(r => r.Time));
        Assert.All(sites, r => Assert.Equal(("web", "youtube.com", "Browser", User), (r.Kind, r.Name, r.Detail, r.User)));
    }

    [Fact]
    public void What_starts_at_sign_in_is_not_logged_as_opened_but_its_sites_are()
    {
        var log = new ActivityLog();
        var source = new Source();
        log.Step(All, [], source, T0);
        const string edge = @"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe";
        source.Running = [Proc(10, edge, "Microsoft Edge", autoStart: true)];
        Assert.Equal(["sign-in"], log.Step(All, Signed, source, T0.AddSeconds(5)).Select(r => r.Kind));
        source.Queued = [new(T0.AddSeconds(8), 10, "www.eba.gov.tr")];
        Assert.Equal([("web", "eba.gov.tr", "Microsoft Edge")],
            log.Step(All, Signed, source, T0.AddSeconds(10)).Select(r => (r.Kind, r.Name, r.Detail)));
    }

    [Fact]
    public void A_program_that_starts_and_looks_up_between_two_steps_still_counts()
    {
        var log = new ActivityLog();
        var source = new OrderedSource();
        log.Step(All, Signed, source, T0);
        source.Running = [Proc(10, @"C:\Apps\browser.exe", "Browser")];
        source.Queued = [new(T0.AddSeconds(3), 10, "example.com")];
        Assert.Contains(log.Step(All, Signed, source, T0.AddSeconds(5)), r => r.Kind == "web" && r.Name == "example.com");
    }

    /// <summary>Fails if processes are read before lookups.</summary>
    sealed class OrderedSource : IActivitySource
    {
        public List<UserProcess> Running = [];
        public List<DnsLookup> Queued = [];
        bool _lookedUp;
        public IReadOnlyList<UserProcess> Processes()
        {
            var running = _lookedUp ? Running : [];
            _lookedUp = false;
            return running;
        }
        public void SetWebLog(bool on) { }
        public IReadOnlyList<DnsLookup> Lookups()
        {
            _lookedUp = true;
            var l = Queued.ToList();
            Queued.Clear();
            return l;
        }
    }

    [Fact]
    public void A_lookup_by_a_process_that_just_ended_still_counts()
    {
        var log = new ActivityLog();
        var source = new Source { Running = [Proc(10, @"C:\Apps\browser.exe", "Browser")] };
        log.Step(All, Signed, source, T0);
        source.Running = [];
        source.Queued = [new(T0, 10, "example.com")];
        Assert.Contains(log.Step(All, Signed, source, T0.AddSeconds(5)), r => r.Kind == "web" && r.Detail == "Browser");
    }

    [Fact]
    public void Parts_that_are_off_record_nothing()
    {
        var log = new ActivityLog();
        var source = new Source();
        var appsOnly = All with { Sessions = false, Web = false };
        log.Step(appsOnly, [], source, T0);
        source.Running = [Proc(10, @"C:\Apps\game.exe", "Game")];
        source.Queued = [new(T0, 10, "example.com")];
        var records = log.Step(appsOnly, Signed, source, T0.AddSeconds(5));
        Assert.Equal(["app-open"], records.Select(r => r.Kind));
        Assert.Single(source.Queued); // the DNS log wasn't even read
    }

    [Fact]
    public void A_different_user_in_the_same_session_is_a_sign_out_and_a_sign_in()
    {
        var log = new ActivityLog();
        var source = new Source();
        log.Step(All, Signed, source, T0);
        var records = log.Step(All, [new SessionInfo(2, "MLAB", "25-2001", "active")], source, T0.AddSeconds(5));
        Assert.Equal([("sign-in", @"MLAB\25-2001"), ("sign-out", User)], records.Select(r => (r.Kind, r.User)));
    }
}
