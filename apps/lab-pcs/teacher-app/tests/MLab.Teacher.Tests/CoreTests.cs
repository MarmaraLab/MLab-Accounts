using System.Text.Json.Nodes;
using MLab.Teacher.Core;

namespace MLab.Teacher.Tests;

public class SettingsTests
{
    static TeacherSettings Resolve(string[] args, string? envServer = null, string? agent = null) =>
        TeacherSettings.Resolve(args, name => name == "MLAB_SERVER_URL" ? envServer : null, agent, "/usr/bin/veyon-cli");

    [Fact]
    public void The_server_comes_from_the_argument_then_the_environment_then_the_agent()
    {
        Assert.Equal("https://a.example:8443/", Resolve(["--server", "https://a.example:8443/x?y"], "https://b.example", "https://c.example").Server.AbsoluteUri);
        Assert.Equal("https://b.example/", Resolve([], "https://b.example", "https://c.example").Server.AbsoluteUri);
        Assert.Equal("https://c.example:8443/", Resolve([], null, "https://c.example:8443").Server.AbsoluteUri);
    }

    [Fact]
    public void The_server_must_be_https_and_given()
    {
        Assert.Throws<SettingsException>(() => Resolve([]));
        Assert.Throws<SettingsException>(() => Resolve(["--server", "http://a.example"]));
        Assert.Throws<SettingsException>(() => Resolve(["--server", "https://user:pw@a.example"]));
        Assert.Throws<SettingsException>(() => Resolve(["--unknown"]));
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
    }

    readonly FakeVeyon _veyon = new();
    readonly List<string> _log = [];
    Bridge Bridge => new(new Uri("https://pcs.ad.example.org:8443/"), _veyon, "0.1.0", _log.Add);

    static JsonNode Answer(string? json) => JsonNode.Parse(json!)!;

    [Fact]
    public void Hello_says_whether_veyon_is_here()
    {
        Assert.True((bool)Answer(Bridge.Handle(Dashboard, """{"kind":"hello"}"""))["veyon"]!);
        _veyon.Available = false;
        var answer = Answer(Bridge.Handle(Dashboard, """{"kind":"hello"}"""));
        Assert.Equal((false, "0.1.0"), ((bool)answer["veyon"]!, (string)answer["version"]!));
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
        }
        finally
        {
            dir.Delete(recursive: true);
        }
    }
}
