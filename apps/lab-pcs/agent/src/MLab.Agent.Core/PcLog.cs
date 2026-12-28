using System.Globalization;
using System.Xml.Linq;

namespace MLab.Agent.Core;

/// <summary>An entry of one of Windows' own logs, with its data by name.</summary>
public sealed record PcLogEntry(long Record, DateTimeOffset Time, int Id, IReadOnlyDictionary<string, string> Data)
{
    static readonly XNamespace Ns = "http://schemas.microsoft.com/win/2004/08/events/event";

    /// <summary>From the event's XML: its fields' names are the same in every Windows language, its message isn't.</summary>
    public static PcLogEntry Parse(string xml)
    {
        var root = XElement.Parse(xml);
        var system = root.Element(Ns + "System") ?? throw new FormatException("no System element");
        var data = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var d in root.Element(Ns + "EventData")?.Elements(Ns + "Data") ?? [])
            if (d.Attribute("Name")?.Value is { } name) data[name] = d.Value;
        return new PcLogEntry(
            long.Parse(system.Element(Ns + "EventRecordID")!.Value, CultureInfo.InvariantCulture),
            DateTimeOffset.Parse(system.Element(Ns + "TimeCreated")!.Attribute("SystemTime")!.Value, CultureInfo.InvariantCulture,
                DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal),
            int.Parse(system.Element(Ns + "EventID")!.Value, CultureInfo.InvariantCulture),
            data);
    }
}

/// <summary>What the agent passes on from Windows' logs (ADR 0032): why the Wi-Fi dropped, and when the PC slept.</summary>
public static class PcLogEvents
{
    public const string WifiLog = "Microsoft-Windows-WLAN-AutoConfig/Operational";
    public const string SystemLog = "System";
    const int Connected = 8001, ConnectFailed = 8002, Disconnected = 8003;

    /// <summary>The logs read, and the condition on each one's entries (the part inside System[...]).</summary>
    public static readonly IReadOnlyDictionary<string, string> Sources = new Dictionary<string, string>(StringComparer.Ordinal)
    {
        [WifiLog] = $"(EventID={Connected} or EventID={ConnectFailed} or EventID={Disconnected})",
        // 42 and 107: sleep and hibernation. 506 and 507: modern standby.
        [SystemLog] = "Provider[@Name='Microsoft-Windows-Kernel-Power'] and (EventID=42 or EventID=107 or EventID=506 or EventID=507)",
    };

    /// <summary>Null for an entry that says nothing useful.</summary>
    public static AgentEvent? From(string log, PcLogEntry e)
    {
        string? Field(string name) => e.Data.TryGetValue(name, out var v) && !string.IsNullOrWhiteSpace(v) ? Cut(v.Trim()) : null;
        // The entry's own ID, so one read twice is stored once.
        AgentEvent Event(string kind, params (string Key, string? Value)[] data) =>
            AgentEvent.Create(kind, e.Time, data) with { Id = $"{(log == WifiLog ? "w" : "s")}{e.Record}-{e.Time.ToUnixTimeSeconds()}" };
        return (log, e.Id) switch
        {
            (WifiLog, Connected) => Event("wifi-connected", ("ssid", Field("SSID"))),
            (WifiLog, ConnectFailed) => Event("wifi-failed", ("ssid", Field("SSID")), ("reason", Field("FailureReason")), ("code", Field("ReasonCode"))),
            (WifiLog, Disconnected) => Event("wifi-disconnected", ("ssid", Field("SSID")), ("reason", Field("Reason")), ("code", Field("ReasonCode"))),
            (SystemLog, 42 or 506) => Event("pc-slept"),
            (SystemLog, 107 or 507) => Event("pc-woke"),
            _ => null,
        };
    }

    static string Cut(string text) => text.Length <= 300 ? text : text[..300];
}
