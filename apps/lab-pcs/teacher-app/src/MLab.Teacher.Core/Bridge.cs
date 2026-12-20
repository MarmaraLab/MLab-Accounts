using System.Net;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;

namespace MLab.Teacher.Core;

public interface IVeyon
{
    /// <summary>Whether veyon-cli is installed here.</summary>
    bool Available { get; }
    /// <summary>Opens Veyon's own window for one PC: remote control, or view only.</summary>
    void Open(string mode, string host);
}

/// <summary>
/// Messages between the dashboard and the program (ADR 0014), JSON both ways.
/// <list type="bullet">
/// <item><c>{"kind":"hello"}</c> → <c>{"kind":"hello","version":"0.1.0","veyon":true}</c>: the page learns
/// it's in the program, and whether Veyon is here.</item>
/// <item><c>{"kind":"veyon","mode":"control","host":"10.0.0.11"}</c> → <c>{"kind":"veyon","host":…,"ok":true}</c>
/// or <c>"ok":false,"error":…</c>.</item>
/// </list>
/// Only the dashboard's own pages are answered: a message from any other origin is dropped. Which
/// PCs Veyon can then reach is Veyon's business: a teacher PC holds its room's key only (ADR 0006).
/// </summary>
public sealed partial class Bridge(Uri server, IVeyon veyon, string version, Action<string>? log = null)
{
    readonly string _origin = Origins.Of(server)!;

    /// <summary>The answer to post back, or null if there's none (a message to ignore).</summary>
    public string? Handle(string? sourceUrl, string json)
    {
        if (Origins.Of(sourceUrl) != _origin)
        {
            log?.Invoke($"Ignored a message from {Origins.Of(sourceUrl) ?? "a page that isn't the dashboard"}");
            return null;
        }
        JsonObject? message;
        try
        {
            message = JsonNode.Parse(json) as JsonObject;
        }
        catch (JsonException)
        {
            return null;
        }
        return Str(message, "kind") switch
        {
            "hello" => new JsonObject { ["kind"] = "hello", ["version"] = version, ["veyon"] = veyon.Available }.ToJsonString(),
            "veyon" => OpenVeyon(Str(message, "mode"), Str(message, "host")),
            _ => null,
        };
    }

    string OpenVeyon(string? mode, string? host)
    {
        var answer = new JsonObject { ["kind"] = "veyon", ["host"] = host };
        if (mode is not ("control" or "view") || host is null || !ValidHost(host))
            return Fail(answer, "geçersiz istek");
        if (!veyon.Available) return Fail(answer, "Veyon bu bilgisayarda kurulu değil");
        try
        {
            veyon.Open(mode, host);
            log?.Invoke($"Opened Veyon ({mode}) for {host}");
            answer["ok"] = true;
            return answer.ToJsonString();
        }
        catch (Exception e) when (e is InvalidOperationException or System.ComponentModel.Win32Exception or IOException)
        {
            log?.Invoke($"Couldn't open Veyon for {host}: {e.Message}");
            return Fail(answer, "Veyon açılamadı");
        }
    }

    static string Fail(JsonObject answer, string error)
    {
        answer["ok"] = false;
        answer["error"] = error;
        return answer.ToJsonString();
    }

    static string? Str(JsonObject? o, string key) =>
        o?[key] is JsonValue v && v.TryGetValue<string>(out var s) ? s : null;

    /// <summary>A DNS name or an IP address: nothing veyon-cli could read as an option.</summary>
    public static bool ValidHost(string host) =>
        host.Length <= 253 && (HostName().IsMatch(host) || (IPAddress.TryParse(host, out var ip) && ip.ToString() == host));

    [GeneratedRegex(@"^(?=.*[A-Za-z])[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$")]
    private static partial Regex HostName();
}
