using System.Diagnostics;
using System.Text.Json;
using MLab.Agent.Core;

namespace MLab.Agent.Tests;

/// <summary>
/// The agent and the Python server (apps/lab-pcs/server) share a JSON contract. This is a response
/// exactly as the server builds it (agentconfig.build plus a queued command); if a field is renamed
/// on either side, this breaks.
/// </summary>
public class ContractTests
{
    const string ServerResponse = """
        {"commands": [{"id": "c1", "kind": "maintenance", "until": "2026-12-13T15:00:00Z"}], "config": {"checkInSeconds": 30, "offline": {"account": "ogrenci", "prefix": "Lab", "secret": "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", "stepSeconds": 600, "digits": 6, "enterAfterSeconds": 120, "leaveAfterSeconds": 30, "room": "lab-1"}, "wifi": {"ssid": "Okul", "security": "wpa2-psk", "hidden": false, "allowed": ["Okul", "Okul-5G"], "lock": true, "key": "synthetic-pass-123"}, "wipe": {"enabled": true, "keep": ["MLAB\\yonetici"], "shared": true, "keepPaths": ["C:\\ProgramData\\Vendor"]}, "wallpaper": {"sha256": "6c8e3f1b2a4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f708192a3b4c5d6e7", "enforce": true}, "apps": [{"id": "Example.Zipper", "name": "Zipper", "version": "2.1", "sha256": "1b3694f6f1449fb5ee98cbdae5b3dcce4a86e7f4929e8543dc28b89b55b89187", "type": "msi", "args": "ALLUSERS=1", "detect": "{11111111-2222-3333-4444-555555555555}"}, {"id": "Example.Editor", "name": "Editor", "version": "8.9", "sha256": "2b3694f6f1449fb5ee98cbdae5b3dcce4a86e7f4929e8543dc28b89b55b89187", "type": "exe", "args": "/S"}], "veyonRooms": {"version": "9f1c0a2b3c4d5e6f", "objects": [{"Type": 2, "Uid": "{11111111-2222-3333-4444-555555555555}", "Name": "lab-1"}, {"Type": 3, "Uid": "{11111111-2222-3333-4444-666666666666}", "Name": "LAB1-PC01", "HostAddress": "10.0.0.11", "ParentUid": "{11111111-2222-3333-4444-555555555555}"}]}, "activity": {"sessions": true, "apps": false, "web": true, "ignoreSites": ["ad.mlab.test", "msftconnecttest.com"]}, "language": "tr-TR", "recoveryOff": true, "version": "1c8288cdc0a27a2c"}}
        """;

    /// <summary>A teacher PC's Veyon part, as agentconfig.build makes it (keys shortened).</summary>
    const string TeacherVeyon = """
        {"config": "{}", "publicKeys": {"server": "-----BEGIN PUBLIC KEY-----\nsynthetic\n-----END PUBLIC KEY-----\n"}, "privateKeys": {"room-lab-1": "-----BEGIN PRIVATE KEY-----\nsynthetic\n-----END PRIVATE KEY-----\n"}, "keyGroup": "MLab Teachers", "version": "0a1b2c3d4e5f6071"}
        """;

    [Fact]
    public void Parses_a_teacher_pcs_room_key()
    {
        var v = JsonSerializer.Deserialize<VeyonConfig>(TeacherVeyon, Json.Options)!;
        Assert.Equal(["server"], v.PublicKeys.Keys);
        Assert.StartsWith("-----BEGIN PRIVATE KEY-----", v.PrivateKeys["room-lab-1"]);
        Assert.Equal("MLab Teachers", v.KeyGroup);
        Assert.Empty(ConfigRules.Validate(new AgentConfig { Veyon = v }));
    }

    /// <summary>As remote.offer makes them (ADR 0032).</summary>
    const string RemoteCommands = """
        {"commands": [{"id": "c1", "kind": "run", "script": "hostname", "seconds": 90, "until": "2026-12-28T07:00:00Z"}, {"id": "c2", "kind": "ssh-open", "publicKey": "ssh-ed25519 AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", "from": "10.0.0.2", "sha256": "1b3694f6f1449fb5ee98cbdae5b3dcce4a86e7f4929e8543dc28b89b55b89187", "until": "2026-12-28T08:00:00Z"}], "nextSeconds": 5}
        """;

    [Fact]
    public void Parses_remote_commands_and_answers_in_the_servers_terms()
    {
        var r = JsonSerializer.Deserialize<CheckInResponse>(RemoteCommands, Json.Options)!;
        Assert.Equal(5, r.NextSeconds);
        Assert.Equal(("run", "hostname", 90), (r.Commands[0].Kind, r.Commands[0].Script, r.Commands[0].Seconds));
        Assert.NotNull(RemoteRules.Ssh(r.Commands[1], new DateTimeOffset(2026, 12, 28, 7, 0, 0, TimeSpan.Zero)));

        var report = JsonSerializer.Serialize(new StatusReport
        {
            Results = [new CommandResult { Id = "c1", ExitCode = 0, Output = "x" }], SshHostKey = "k", SshUntil = DateTimeOffset.UnixEpoch,
        }, Json.Options);
        using var json = JsonDocument.Parse(report);
        var result = json.RootElement.GetProperty("results")[0];
        Assert.Equal(("c1", 0, "x"), (result.GetProperty("id").GetString(), result.GetProperty("exitCode").GetInt32(), result.GetProperty("output").GetString()));
        Assert.Equal("k", json.RootElement.GetProperty("sshHostKey").GetString());
        Assert.StartsWith("1970-01-01T00:00:00", json.RootElement.GetProperty("sshUntil").GetString());
    }

    [Fact]
    public void Parses_the_servers_response()
    {
        var r = JsonSerializer.Deserialize<CheckInResponse>(ServerResponse, Json.Options)!;

        var command = Assert.Single(r.Commands);
        Assert.Equal(("c1", "maintenance"), (command.Id, command.Kind));
        Assert.Equal(new DateTimeOffset(2026, 12, 13, 15, 0, 0, TimeSpan.Zero), command.Until);

        var c = r.Config!;
        Assert.Equal("1c8288cdc0a27a2c", c.Version);
        Assert.Equal(30, c.CheckInSeconds);
        Assert.True(c.RecoveryOff);
        Assert.Equal(new OfflineConfig { Secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", Room = "lab-1" }, c.Offline);
        Assert.Equal("Okul", c.Wifi!.Ssid);
        Assert.Equal("synthetic-pass-123", c.Wifi.Key);
        Assert.Equal(["Okul", "Okul-5G"], c.Wifi.Allowed);
        Assert.True(c.Wifi.Lock);
        Assert.Equal([@"MLAB\yonetici"], c.Wipe!.Keep);
        Assert.True(c.Wipe.Shared);
        Assert.Equal([@"C:\ProgramData\Vendor"], c.Wipe.KeepPaths);
        Assert.Equal("6c8e3f1b2a4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f708192a3b4c5d6e7", c.Wallpaper!.Sha256);
        Assert.True(c.Wallpaper.Enforce);
        Assert.Equal(new AppConfig
        {
            Id = "Example.Zipper", Name = "Zipper", Version = "2.1", Sha256 = "1b3694f6f1449fb5ee98cbdae5b3dcce4a86e7f4929e8543dc28b89b55b89187",
            Type = "msi", Args = "ALLUSERS=1", Detect = "{11111111-2222-3333-4444-555555555555}",
        }, c.Apps[0]);
        Assert.Equal(("exe", "/S", null), (c.Apps[1].Type, c.Apps[1].Args, c.Apps[1].Detect));
        Assert.Equal("9f1c0a2b3c4d5e6f", c.VeyonRooms!.Version);
        Assert.Equal(new VeyonNetworkObject
        {
            Type = 3, Uid = "{11111111-2222-3333-4444-666666666666}", Name = "LAB1-PC01", HostAddress = "10.0.0.11", ParentUid = "{11111111-2222-3333-4444-555555555555}",
        }, c.VeyonRooms.Objects[1]);
        Assert.Equal((true, false, true), (c.Activity!.Sessions, c.Activity.Apps, c.Activity.Web));
        Assert.Equal(["ad.mlab.test", "msftconnecttest.com"], c.Activity.IgnoreSites);
        Assert.Equal("tr-TR", c.Language);
        Assert.Empty(ConfigRules.Validate(c));
        Assert.NotEmpty(ConfigRules.Validate(c with { Activity = c.Activity with { IgnoreSites = ["bad domain"] } }));
        Assert.NotEmpty(ConfigRules.Validate(c with { Language = "tr-TR'; calc" }));
    }

    [Fact]
    public void Sends_the_field_names_the_server_reads()
    {
        var report = new StatusReport
        {
            AgentVersion = "0.1.0",
            ConfigVersion = "v1",
            Sessions = [new SessionInfo(2, "MLAB", "25-1409", "active")],
            Wifi = [new WifiStatus("Wi-Fi", true, true, true, "Okul")],
            Events = [AgentEvent.Create("wifi", DateTimeOffset.UnixEpoch, ("condition", "ok"))],
            Apps = [new InstalledApp("Zipper", "Zipper 2.0", "2.0", "Example")],
            Programs = [new StartProgram("Zipper", "\"C:\\Zipper\\zipper.exe\"")],
            Activity = [ActivityRecord.Create(DateTimeOffset.UnixEpoch, @"MLAB\25-1409", "web", "youtube.com", "Google Chrome")],
        };
        var json = JsonDocument.Parse(JsonSerializer.Serialize(report, Json.Options)).RootElement;
        // The keys mlab_pcs.app.parse_report reads.
        foreach (var key in new[] { "agentVersion", "configVersion", "time", "sessions", "wifi", "wifiLocked", "offlineMode", "events", "apps", "programs", "activity" })
            Assert.True(json.TryGetProperty(key, out _), key);
        var app = json.GetProperty("apps")[0];
        Assert.Equal(("Zipper", "Zipper 2.0", "2.0", "Example"), (app.GetProperty("key").GetString(), app.GetProperty("name").GetString(),
            app.GetProperty("version").GetString(), app.GetProperty("publisher").GetString()));
        var program = json.GetProperty("programs")[0];
        Assert.Equal(("Zipper", "\"C:\\Zipper\\zipper.exe\""), (program.GetProperty("name").GetString(), program.GetProperty("command").GetString()));
        Assert.Equal("25-1409", json.GetProperty("sessions")[0].GetProperty("user").GetString());
        Assert.True(json.GetProperty("wifi")[0].GetProperty("hardwareRadioOn").GetBoolean());
        var e = json.GetProperty("events")[0];
        Assert.Equal("ok", e.GetProperty("data").GetProperty("condition").GetString());
        Assert.True(e.TryGetProperty("id", out _) && e.TryGetProperty("time", out _) && e.TryGetProperty("kind", out _));
        // The keys mlab_pcs.app._activity reads.
        var a = json.GetProperty("activity")[0];
        Assert.Equal((@"MLAB\25-1409", "web", "youtube.com", "Google Chrome", "1970-01-01T00:00:00+00:00"),
            (a.GetProperty("user").GetString(), a.GetProperty("kind").GetString(), a.GetProperty("name").GetString(),
             a.GetProperty("detail").GetString(), a.GetProperty("time").GetString()));
        Assert.Equal(32, a.GetProperty("id").GetString()!.Length);
    }
}

public class HttpServerClientTests
{
    sealed class SilentServer : HttpMessageHandler
    {
        protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken ct)
        {
            await Task.Delay(Timeout.Infinite, ct);
            throw new UnreachableException();
        }
    }

    sealed class FileServer(HttpContent content) : HttpMessageHandler
    {
        public string? Path;
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken ct)
        {
            Path = request.RequestUri!.AbsolutePath;
            return Task.FromResult(new HttpResponseMessage(System.Net.HttpStatusCode.OK) { Content = content });
        }
    }

    static HttpClient Client(HttpMessageHandler handler) =>
        new(handler) { BaseAddress = new Uri("https://pcs.example/"), Timeout = Timeout.InfiniteTimeSpan };

    [Fact]
    public async Task A_server_that_never_answers_is_reported_as_a_timeout()
    {
        using var http = Client(new SilentServer());
        var client = new HttpServerClient(http) { CheckInTimeout = TimeSpan.FromMilliseconds(50), DownloadTimeout = TimeSpan.FromMilliseconds(50) };
        var e = await Assert.ThrowsAsync<TimeoutException>(() => client.CheckInAsync(new StatusReport(), CancellationToken.None));
        Assert.Contains("no answer from the server", e.Message);
        await Assert.ThrowsAsync<TimeoutException>(() => client.GetWallpaperAsync(CancellationToken.None));
    }

    [Fact]
    public async Task Downloads_the_wallpaper_up_to_20_MiB()
    {
        var server = new FileServer(new ByteArrayContent([0xFF, 0xD8, 0xFF, 1, 2, 3]));
        using var http = Client(server);
        Assert.Equal([0xFF, 0xD8, 0xFF, 1, 2, 3], await new HttpServerClient(http).GetWallpaperAsync(CancellationToken.None));
        Assert.Equal("/api/agent/wallpaper", server.Path);

        using var big = Client(new FileServer(new ByteArrayContent(new byte[HttpServerClient.MaxWallpaperBytes + 1])));
        await Assert.ThrowsAsync<InvalidDataException>(() => new HttpServerClient(big).GetWallpaperAsync(CancellationToken.None));
        // Without a length up front, the limit holds while reading.
        using var chunked = Client(new FileServer(new StreamContent(new MemoryStream(new byte[HttpServerClient.MaxWallpaperBytes + 1]))));
        await Assert.ThrowsAsync<InvalidDataException>(() => new HttpServerClient(chunked).GetWallpaperAsync(CancellationToken.None));
    }

    [Fact]
    public async Task Downloads_an_installer_to_a_file_and_returns_its_hash()
    {
        var data = new byte[300_000];
        Random.Shared.NextBytes(data);
        var server = new FileServer(new StreamContent(new MemoryStream(data)));
        using var http = Client(server);
        var file = Path.GetTempFileName();
        try
        {
            var hash = await new HttpServerClient(http).DownloadAppAsync(new string('a', 64), file, CancellationToken.None);
            Assert.Equal(Convert.ToHexStringLower(System.Security.Cryptography.SHA256.HashData(data)), hash);
            Assert.Equal(data, await File.ReadAllBytesAsync(file));
            Assert.Equal($"/api/agent/apps/{new string('a', 64)}", server.Path);
        }
        finally
        {
            File.Delete(file);
        }
    }

    [Fact]
    public async Task Stopping_the_agent_is_still_a_cancellation()
    {
        using var http = new HttpClient(new SilentServer()) { BaseAddress = new Uri("https://pcs.example/") };
        using var stop = new CancellationTokenSource(TimeSpan.FromMilliseconds(50));
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => new HttpServerClient(http).CheckInAsync(new StatusReport(), stop.Token));
    }
}
