using System.Text.Json.Nodes;
using MLab.Teacher.Core;

namespace MLab.Teacher.Tests;

public class SettingsTests
{
    static TeacherSettings Resolve(string[] args, string? envServer = null, string? agent = null, string? saved = null) =>
        TeacherSettings.Resolve(args, name => name == "MLAB_SERVER_URL" ? envServer : null, agent, saved, "/usr/bin/veyon-cli");

    [Fact]
    public void The_server_comes_from_the_argument_then_the_environment_then_the_agent_then_the_user()
    {
        var all = Resolve(["--server", "https://a.example:8443/x?y"], "https://b.example", "https://c.example", "https://d.example");
        Assert.Equal(("https://a.example:8443/", ServerSource.Option), (all.Server!.AbsoluteUri, all.Source));
        Assert.Equal(ServerSource.Environment, Resolve([], "https://b.example", "https://c.example", "https://d.example").Source);
        var agent = Resolve([], null, "https://c.example:8443", "https://d.example");
        Assert.Equal(("https://c.example:8443/", ServerSource.Agent), (agent.Server!.AbsoluteUri, agent.Source));
        Assert.Equal(ServerSource.Saved, Resolve([], saved: "https://d.example/").Source);
    }

    [Fact]
    public void Nothing_named_or_a_broken_saved_address_means_asking()
    {
        Assert.Equal((null, ServerSource.None), (Resolve([]).Server, Resolve([]).Source));
        Assert.Equal(ServerSource.None, Resolve([], saved: "http://d.example").Source);
        Assert.Equal(ServerSource.None, Resolve([], saved: "  ").Source);
    }

    [Fact]
    public void A_server_given_must_be_https()
    {
        Assert.Throws<SettingsException>(() => Resolve(["--server", "http://a.example"]));
        Assert.Throws<SettingsException>(() => Resolve(["--server", "https://user:pw@a.example"]));
        Assert.Throws<SettingsException>(() => Resolve([], agent: "pcs.ad.example"));
        Assert.Throws<SettingsException>(() => Resolve(["--unknown"]));
    }
}

public class ServerAddressTests
{
    static string[] Candidates(string typed) => ServerAddress.Candidates(typed).Select(u => u.AbsoluteUri).ToArray();

    [Fact]
    public void A_bare_name_tries_the_servers_port_then_443()
    {
        Assert.Equal(["https://panel.okul.example:8443/", "https://panel.okul.example/"], Candidates(" panel.okul.example "));
        Assert.Equal(["https://panel.okul.example:9000/"], Candidates("panel.okul.example:9000/screens/"));
        Assert.Equal(["https://panel.okul.example/"], Candidates("https://panel.okul.example/screens/"));
        Assert.Equal(["https://10.0.0.5:8443/", "https://10.0.0.5/"], Candidates("10.0.0.5"));
        Assert.Equal(["https://[fd00::5]:8443/", "https://[fd00::5]/"], Candidates("[fd00::5]"));
        Assert.Equal(["https://[fd00::5]:8443/"], Candidates("[fd00::5]:8443"));
    }

    [Theory]
    [InlineData("")]
    [InlineData("http://panel.okul.example")]
    [InlineData("ftp://panel.okul.example")]
    [InlineData("https://user:pw@panel.okul.example")]
    [InlineData("user@panel.okul.example")]
    [InlineData("panel okul")]
    public void Not_an_address(string typed) => Assert.Empty(ServerAddress.Candidates(typed));

    [Fact]
    public void The_download_address_names_the_server()
    {
        const string edge = "[ZoneTransfer]\r\nZoneId=3\r\nReferrerUrl=https://panel.okul.example:8443/screens/\r\n" +
                            "HostUrl=https://panel.okul.example:8443/api/manage/teacher-app\r\n";
        Assert.Equal("https://panel.okul.example:8443/", ServerAddress.FromDownload(edge)?.AbsoluteUri);
    }

    [Theory]
    [InlineData(null)]
    [InlineData("[ZoneTransfer]\r\nZoneId=3\r\n")]
    [InlineData("[ZoneTransfer]\r\nZoneId=3\r\nHostUrl=https://github.com/x/releases/download/v1/mlab-teacher-0.1.0.exe\r\n")]
    [InlineData("[ZoneTransfer]\r\nZoneId=3\r\nHostUrl=http://panel.okul.example:8443/api/manage/teacher-app\r\n")]
    [InlineData("[ZoneTransfer]\r\nZoneId=3\r\nHostUrl=about:internet\r\n")]
    public void Other_downloads_name_nothing(string? zone) => Assert.Null(ServerAddress.FromDownload(zone));

    sealed class Stub(Func<HttpRequestMessage, HttpResponseMessage> answer) : HttpMessageHandler
    {
        public List<string> Asked { get; } = [];

        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancel)
        {
            Asked.Add(request.RequestUri!.AbsoluteUri);
            return Task.FromResult(answer(request));
        }
    }

    static HttpResponseMessage Json(string body) => new(System.Net.HttpStatusCode.OK) { Content = new StringContent(body) };

    [Fact]
    public async Task An_mlab_server_answers_with_its_origins()
    {
        var stub = new Stub(r => r.RequestUri!.Port == 8443
            ? throw new HttpRequestException("refused")
            : Json("""{"origins":["https://auth.okul.example:9091"]}"""));
        var (server, result) = await ServerAddress.FindAsync(new HttpClient(stub), "panel.okul.example");
        Assert.Equal((Probe.Ok, "https://panel.okul.example/"), (result, server?.AbsoluteUri));
        Assert.Equal(["https://panel.okul.example:8443/api/manage/app", "https://panel.okul.example/api/manage/app"], stub.Asked);
    }

    [Fact]
    public async Task Other_answers_are_told_apart()
    {
        async Task<Probe> Check(Func<HttpRequestMessage, HttpResponseMessage> answer) =>
            (await ServerAddress.FindAsync(new HttpClient(new Stub(answer)), "panel.okul.example:8443")).Result;
        Assert.Equal(Probe.NotMLab, await Check(_ => Json("<html>router</html>")));
        Assert.Equal(Probe.NotMLab, await Check(_ => Json("""{"other":1}""")));
        Assert.Equal(Probe.NotMLab, await Check(_ => new HttpResponseMessage(System.Net.HttpStatusCode.NotFound)));
        Assert.Equal(Probe.Unreachable, await Check(_ => throw new HttpRequestException("no route")));
        Assert.Equal(Probe.Certificate, await Check(_ => throw new HttpRequestException("tls",
            new System.Security.Authentication.AuthenticationException("untrusted root"))));
        Assert.Equal(Probe.Invalid, (await ServerAddress.FindAsync(new HttpClient(new Stub(_ => Json("{}"))), "http://x")).Result);
    }
}

public class NavigationTests
{
    readonly NavigationPolicy _policy = new(new Uri("https://pcs.ad.example.org:8443/"));

    [Fact]
    public void Only_the_dashboard_and_the_sign_in_page_open_in_the_window()
    {
        Assert.Equal(Navigation.Allow, _policy.Decide(new Uri("https://PCS.ad.example.org:8443/screens/")));
        Assert.Equal(Navigation.OpenOutside, _policy.Decide(new Uri("https://pcs.ad.example.org/")));  // another port
        Assert.Equal(Navigation.OpenOutside, _policy.Decide(new Uri("https://auth.ad.example.org:9091/")));
        _policy.AllowFromServer(["https://auth.ad.example.org:9091", "http://plain.example", "https://x.example/path"]);
        Assert.Equal(Navigation.Allow, _policy.Decide(new Uri("https://auth.ad.example.org:9091/?rd=x")));
        Assert.Equal(Navigation.OpenOutside, _policy.Decide(new Uri("http://plain.example/")));
        Assert.Equal(Navigation.OpenOutside, _policy.Decide(new Uri("https://x.example/path")));
        Assert.Equal(Navigation.OpenOutside, _policy.Decide(new Uri("https://www.authelia.com/")));
    }

    [Fact]
    public void Slips_made_by_the_dashboard_stay_and_odd_schemes_are_blocked()
    {
        Assert.Equal(Navigation.Allow, _policy.Decide(new Uri("blob:https://pcs.ad.example.org:8443/0f1e2d3c")));
        Assert.Equal(Navigation.Block, _policy.Decide(new Uri("blob:https://evil.example/0f1e2d3c")));
        Assert.Equal(Navigation.Block, _policy.Decide(new Uri("file:///C:/Windows/win.ini")));
        Assert.Equal(Navigation.Block, _policy.Decide(new Uri("ms-settings:network")));
        Assert.Equal(Navigation.Allow, _policy.Decide(new Uri("about:blank")));
    }
}

public class BridgeTests
{
    const string Dashboard = "https://pcs.ad.example.org:8443/screens/";

    sealed class FakeVeyon : IVeyon
    {
        public bool Available { get; set; } = true;
        public List<(string Mode, string Host)> Opened { get; } = [];
        public void Open(string mode, string host) => Opened.Add((mode, host));
        public bool MasterAvailable { get; set; } = true;
        public int MasterOpened { get; private set; }
        public Exception? MasterFails { get; set; }
        public void OpenMaster()
        {
            if (MasterFails is not null) throw MasterFails;
            MasterOpened++;
        }
    }

    readonly FakeVeyon _veyon = new();
    readonly List<string> _log = [];
    Bridge Bridge => new(new Uri("https://pcs.ad.example.org:8443/"), _veyon, "0.1.0", _log.Add);

    static JsonNode Answer(string? json) => JsonNode.Parse(json!)!;

    [Fact]
    public void Hello_says_whether_veyon_and_master_are_here()
    {
        var hello = Answer(Bridge.Handle(Dashboard, """{"kind":"hello"}"""));
        Assert.True((bool)hello["veyon"]! && (bool)hello["master"]!);
        _veyon.Available = false;
        _veyon.MasterAvailable = false;
        var answer = Answer(Bridge.Handle(Dashboard, """{"kind":"hello"}"""));
        Assert.Equal((false, false, "0.1.0"), ((bool)answer["veyon"]!, (bool)answer["master"]!, (string)answer["version"]!));
    }

    [Fact]
    public void Starts_veyon_master_where_it_is_installed()
    {
        Assert.True((bool)Answer(Bridge.Handle(Dashboard, """{"kind":"master"}"""))["ok"]!);
        Assert.Equal(1, _veyon.MasterOpened);
        Assert.Contains("Opened Veyon Master", _log);
        Assert.Null(Bridge.Handle("https://auth.ad.example.org:9091/", """{"kind":"master"}"""));   // other pages: nothing
        Assert.Equal(1, _veyon.MasterOpened);

        _veyon.MasterFails = new System.ComponentModel.Win32Exception("synthetic");
        Assert.Equal("Veyon Master açılamadı", (string)Answer(Bridge.Handle(Dashboard, """{"kind":"master"}"""))["error"]!);
        _veyon.MasterAvailable = false;   // a teacher's own laptop: no Master
        var answer = Answer(Bridge.Handle(Dashboard, """{"kind":"master"}"""));
        Assert.Equal((false, "Veyon Master bu bilgisayarda kurulu değil"), ((bool)answer["ok"]!, (string)answer["error"]!));
        Assert.Equal(1, _veyon.MasterOpened);
    }

    [Fact]
    public void Opens_veyon_for_a_pc()
    {
        var answer = Answer(Bridge.Handle(Dashboard, """{"kind":"veyon","mode":"control","host":"lab1-pc01.ad.example.org"}"""));
        Assert.True((bool)answer["ok"]!);
        Assert.Equal([("control", "lab1-pc01.ad.example.org")], _veyon.Opened);
        Bridge.Handle(Dashboard, """{"kind":"veyon","mode":"view","host":"10.0.0.11"}""");
        Assert.Equal(("view", "10.0.0.11"), _veyon.Opened[1]);
    }

    [Fact]
    public void Other_pages_get_no_answer()
    {
        const string open = """{"kind":"veyon","mode":"control","host":"10.0.0.11"}""";
        Assert.Null(Bridge.Handle("https://auth.ad.example.org:9091/", open));
        Assert.Null(Bridge.Handle("https://pcs.ad.example.org/", open));       // another port
        Assert.Null(Bridge.Handle("http://pcs.ad.example.org:8443/", open));   // not https
        Assert.Null(Bridge.Handle(null, open));
        Assert.Empty(_veyon.Opened);
        Assert.Contains(_log, l => l.StartsWith("Ignored a message from https://auth.ad.example.org:9091", StringComparison.Ordinal));
    }

    [Theory]
    [InlineData("""{"kind":"veyon","mode":"control","host":"-o evil"}""")]
    [InlineData("""{"kind":"veyon","mode":"control","host":"--help"}""")]
    [InlineData("""{"kind":"veyon","mode":"control","host":"a b"}""")]
    [InlineData("""{"kind":"veyon","mode":"control","host":"10.0.0.011"}""")]
    [InlineData("""{"kind":"veyon","mode":"demo","host":"10.0.0.11"}""")]
    [InlineData("""{"kind":"veyon","mode":"control"}""")]
    [InlineData("""{"kind":"veyon","mode":"control","host":5}""")]
    public void Bad_requests_open_nothing(string json)
    {
        var answer = Answer(Bridge.Handle(Dashboard, json));
        Assert.False((bool)answer["ok"]!);
        Assert.Empty(_veyon.Opened);
    }

    [Fact]
    public void Without_veyon_it_says_so_and_junk_is_ignored()
    {
        _veyon.Available = false;
        Assert.Equal("Veyon bu bilgisayarda kurulu değil",
            (string)Answer(Bridge.Handle(Dashboard, """{"kind":"veyon","mode":"control","host":"10.0.0.11"}"""))["error"]!);
        Assert.Null(Bridge.Handle(Dashboard, "not json"));
        Assert.Null(Bridge.Handle(Dashboard, """{"kind":"other"}"""));
        Assert.Null(Bridge.Handle(Dashboard, "[1]"));
    }

    [Fact]
    public void Hosts_are_names_or_addresses()
    {
        Assert.True(Bridge.ValidHost("LAB1-PC01"));
        Assert.True(Bridge.ValidHost("fe80::1"));
        Assert.False(Bridge.ValidHost("1234"));          // all digits: not a name, and not written as an address
        Assert.False(Bridge.ValidHost("pc01."));
        Assert.False(Bridge.ValidHost(new string('a', 254)));
    }
}

public class VeyonCliTests
{
    [Fact]
    public void Runs_veyon_cli_with_the_host_as_its_own_argument()
    {
        if (OperatingSystem.IsWindows()) return;
        var dir = Directory.CreateTempSubdirectory();
        try
        {
            var script = Path.Combine(dir.FullName, "veyon-cli");
            var output = Path.Combine(dir.FullName, "args");
            File.WriteAllText(script, $"#!/bin/sh\nprintf '%s\\n' \"$@\" > '{output}'\n");
            File.SetUnixFileMode(script, UnixFileMode.UserRead | UnixFileMode.UserExecute | UnixFileMode.UserWrite);
            var cli = new VeyonCli(script);
            Assert.True(cli.Available);
            cli.Open("control", "lab1-pc01.ad.example.org");
            for (var i = 0; i < 50 && !File.Exists(output); i++) Thread.Sleep(50);
            Thread.Sleep(50);
            Assert.Equal(["remoteaccess", "control", "lab1-pc01.ad.example.org"], File.ReadAllLines(output));
            Assert.False(new VeyonCli(Path.Combine(dir.FullName, "missing")).Available);

            // Veyon Master is next to veyon-cli, and starts with no arguments.
            Assert.False(cli.MasterAvailable);
            var master = Path.Combine(dir.FullName, "veyon-master");
            var started = Path.Combine(dir.FullName, "master-args");
            File.WriteAllText(master, $"#!/bin/sh\nprintf '%s\\n' \"$#\" > '{started}'\n");
            File.SetUnixFileMode(master, UnixFileMode.UserRead | UnixFileMode.UserExecute | UnixFileMode.UserWrite);
            Assert.True(cli.MasterAvailable);
            cli.OpenMaster();
            for (var i = 0; i < 50 && !File.Exists(started); i++) Thread.Sleep(50);
            Thread.Sleep(50);
            Assert.Equal(["0"], File.ReadAllLines(started));
        }
        finally
        {
            dir.Delete(recursive: true);
        }
    }
}
