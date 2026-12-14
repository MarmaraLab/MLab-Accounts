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
        {"commands": [{"id": "c1", "kind": "maintenance", "until": "2026-12-13T15:00:00Z"}], "config": {"checkInSeconds": 30, "offline": {"account": "ogrenci", "prefix": "Lab", "secret": "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", "stepSeconds": 600, "digits": 6, "enterAfterSeconds": 120, "leaveAfterSeconds": 30, "room": "lab-1"}, "wifi": {"ssid": "Okul", "security": "wpa2-psk", "hidden": false, "allowed": ["Okul", "Okul-5G"], "lock": true, "key": "synthetic-pass-123"}, "wipe": {"enabled": true, "keep": ["MLAB\\yonetici"], "shared": true, "keepPaths": ["C:\\ProgramData\\Vendor"]}, "wallpaper": {"sha256": "6c8e3f1b2a4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f708192a3b4c5d6e7"}, "version": "1c8288cdc0a27a2c"}}
        """;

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
        Assert.Equal(new OfflineConfig { Secret = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", Room = "lab-1" }, c.Offline);
        Assert.Equal("Okul", c.Wifi!.Ssid);
        Assert.Equal("synthetic-pass-123", c.Wifi.Key);
        Assert.Equal(["Okul", "Okul-5G"], c.Wifi.Allowed);
        Assert.True(c.Wifi.Lock);
        Assert.Equal([@"MLAB\yonetici"], c.Wipe!.Keep);
        Assert.True(c.Wipe.Shared);
        Assert.Equal([@"C:\ProgramData\Vendor"], c.Wipe.KeepPaths);
        Assert.Equal("6c8e3f1b2a4d5e6f708192a3b4c5d6e7f8091a2b3c4d5e6f708192a3b4c5d6e7", c.Wallpaper!.Sha256);
        Assert.Empty(ConfigRules.Validate(c));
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
        };
        var json = JsonDocument.Parse(JsonSerializer.Serialize(report, Json.Options)).RootElement;
        // The keys mlab_pcs.app.parse_report reads.
        foreach (var key in new[] { "agentVersion", "configVersion", "time", "sessions", "wifi", "wifiLocked", "offlineMode", "events" })
            Assert.True(json.TryGetProperty(key, out _), key);
        Assert.Equal("25-1409", json.GetProperty("sessions")[0].GetProperty("user").GetString());
        Assert.True(json.GetProperty("wifi")[0].GetProperty("hardwareRadioOn").GetBoolean());
        var e = json.GetProperty("events")[0];
        Assert.Equal("ok", e.GetProperty("data").GetProperty("condition").GetString());
        Assert.True(e.TryGetProperty("id", out _) && e.TryGetProperty("time", out _) && e.TryGetProperty("kind", out _));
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
    public async Task Stopping_the_agent_is_still_a_cancellation()
    {
        using var http = new HttpClient(new SilentServer()) { BaseAddress = new Uri("https://pcs.example/") };
        using var stop = new CancellationTokenSource(TimeSpan.FromMilliseconds(50));
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => new HttpServerClient(http).CheckInAsync(new StatusReport(), stop.Token));
    }
}
