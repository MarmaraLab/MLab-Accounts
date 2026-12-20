using System.Net.Http.Json;
using System.Security.Authentication;
using System.Text.Json;

namespace MLab.Teacher.Core;

/// <summary>
/// The server address a teacher types, the one the program was downloaded from, and the check that
/// an address is an MLab server.
/// </summary>
public static class ServerAddress
{
    /// <summary>The PC server's port (ADR 0011), tried first when none is typed.</summary>
    public const int DefaultPort = 8443;

    /// <summary>Where the dashboard hands out the program; the server has the same path.</summary>
    public const string DownloadPath = "/api/manage/teacher-app";

    /// <summary>
    /// The servers an address may mean, as origins ending in "/": <c>panel.okul.example</c> means
    /// port 8443, then 443. Only https, and no user name in it. Empty when it can't be an address.
    /// </summary>
    public static IReadOnlyList<Uri> Candidates(string? typed)
    {
        var text = typed?.Trim() ?? "";
        if (text.Length == 0 || text.Any(char.IsWhiteSpace)) return [];
        var hasScheme = text.Contains("://", StringComparison.Ordinal);
        if (!Uri.TryCreate(hasScheme ? text : "https://" + text, UriKind.Absolute, out var uri)
            || uri.Scheme != Uri.UriSchemeHttps || !string.IsNullOrEmpty(uri.UserInfo) || uri.Host.Length == 0)
            return [];
        if (hasScheme || HasPort(text)) return [Root(uri)];
        return [Root(new UriBuilder(uri) { Port = DefaultPort }.Uri), Root(uri)];
    }

    /// <summary>
    /// The server the program was downloaded from: the browser's "mark of the web" (the file's
    /// Zone.Identifier stream) names the address. Only the dashboard's own download address counts,
    /// so a copy from elsewhere (GitHub, a USB stick) gives nothing.
    /// </summary>
    public static Uri? FromDownload(string? zoneIdentifier)
    {
        if (zoneIdentifier is null) return null;
        foreach (var line in zoneIdentifier.Split('\n'))
        {
            var text = line.Trim();
            if (!text.StartsWith("HostUrl=", StringComparison.OrdinalIgnoreCase)) continue;
            if (Uri.TryCreate(text["HostUrl=".Length..], UriKind.Absolute, out var uri) && uri.Scheme == Uri.UriSchemeHttps
                && string.IsNullOrEmpty(uri.UserInfo) && uri.AbsolutePath == DownloadPath)
                return Root(uri);
        }
        return null;
    }

    /// <summary>
    /// Whether <paramref name="server"/> answers as an MLab PC server: its <c>/api/manage/app</c>,
    /// which needs no sign-in, gives a list of origins. A certificate the PC doesn't trust is
    /// told apart, since it's the usual trouble on a teacher's own laptop.
    /// </summary>
    public static async Task<Probe> CheckAsync(HttpClient http, Uri server, CancellationToken cancel = default)
    {
        try
        {
            using var response = await http.GetAsync(new Uri(server, "api/manage/app"), cancel);
            if (!response.IsSuccessStatusCode) return Probe.NotMLab;
            var body = await response.Content.ReadFromJsonAsync<JsonElement>(cancel);
            return body.ValueKind == JsonValueKind.Object && body.TryGetProperty("origins", out var origins)
                   && origins.ValueKind == JsonValueKind.Array ? Probe.Ok : Probe.NotMLab;
        }
        catch (HttpRequestException e) when (e.InnerException is AuthenticationException)
        {
            return Probe.Certificate;
        }
        catch (Exception e) when (e is HttpRequestException or TaskCanceledException)
        {
            return Probe.Unreachable;
        }
        catch (Exception e) when (e is JsonException or NotSupportedException)
        {
            return Probe.NotMLab;
        }
    }

    /// <summary>The first of the candidates that answers; otherwise the first candidate's trouble.</summary>
    public static async Task<(Uri? Server, Probe Result)> FindAsync(HttpClient http, string? typed,
                                                                   CancellationToken cancel = default)
    {
        var candidates = Candidates(typed);
        if (candidates.Count == 0) return (null, Probe.Invalid);
        Probe? first = null;
        foreach (var candidate in candidates)
        {
            var result = await CheckAsync(http, candidate, cancel);
            if (result == Probe.Ok) return (candidate, result);
            first ??= result;
        }
        return (null, first!.Value);
    }

    /// <summary>What to tell the teacher.</summary>
    public static string Message(Probe probe) => probe switch
    {
        Probe.Invalid => "Geçersiz adres.",
        Probe.Unreachable => "Sunucuya ulaşılamadı.",
        Probe.Certificate => "Sunucunun sertifikasına güvenilmiyor.",
        Probe.NotMLab => "Bu adreste MLab sunucusu yok.",
        _ => "",
    };

    static Uri Root(Uri uri) => new(uri.GetLeftPart(UriPartial.Authority) + "/");

    /// <summary>A port typed after the host (the brackets of an IPv6 address aside).</summary>
    static bool HasPort(string text)
    {
        var host = text.Split('/', 2)[0];
        var colon = host.LastIndexOf(':');
        return colon > host.LastIndexOf(']') && colon < host.Length - 1;
    }
}

public enum Probe { Ok, Invalid, Unreachable, Certificate, NotMLab }
