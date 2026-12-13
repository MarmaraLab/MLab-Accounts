using System.Text;
using System.Xml.Linq;

namespace MLab.Agent.Core;

public sealed record WifiInterface(
    Guid Id, string Description, bool SoftwareRadioOn, bool HardwareRadioOn, bool Connected, string? Ssid);

public abstract record WifiAction
{
    public sealed record RadioOn(Guid Interface) : WifiAction;

    public sealed record Connect(Guid Interface, string Profile) : WifiAction;
}

/// <summary>
/// Puts the Wi-Fi back when a student turns it off or leaves the school network (ADR 0006).
/// Reports each change of condition once. A fix is tried at once, then again after
/// <see cref="FirstRetry"/>, doubling up to <see cref="MaxRetry"/> while the problem lasts.
/// </summary>
public sealed class WifiWatchdog
{
    private readonly Dictionary<Guid, string> _condition = [];
    private readonly Dictionary<Guid, (DateTimeOffset Next, TimeSpan Wait)> _retry = [];

    public TimeSpan FirstRetry { get; init; } = TimeSpan.FromSeconds(2);
    public TimeSpan MaxRetry { get; init; } = TimeSpan.FromSeconds(15);

    public static string ConditionOf(WifiInterface i, IReadOnlyCollection<string> allowed) =>
        !i.HardwareRadioOn ? "radio-off-hardware"
        : !i.SoftwareRadioOn ? "radio-off"
        : !i.Connected ? "disconnected"
        : i.Ssid is null || !allowed.Contains(i.Ssid) ? "other-network"
        : "ok";

    public (IReadOnlyList<WifiAction> Actions, IReadOnlyList<AgentEvent> Events) Check(
        IReadOnlyList<WifiInterface> interfaces, WifiConfig config, DateTimeOffset now)
    {
        var actions = new List<WifiAction>();
        var events = new List<AgentEvent>();
        var allowed = config.AllowedOrSsid.ToHashSet(StringComparer.Ordinal);

        foreach (var i in interfaces)
        {
            var condition = ConditionOf(i, allowed);
            var known = _condition.TryGetValue(i.Id, out var last);
            if (known ? last != condition : condition != "ok")
                events.Add(AgentEvent.Create("wifi", now,
                    ("interface", i.Description), ("condition", condition), ("ssid", i.Ssid)));
            _condition[i.Id] = condition;

            if (condition == "ok")
            {
                _retry.Remove(i.Id);
                continue;
            }
            // A hardware switch can't be undone from software; it's reported, nothing more.
            if (condition == "radio-off-hardware") continue;

            // A radio that has just gone off is a new student action, and turning it back on can't
            // disturb a connection in progress: fix it at once. Anything else waits out the retry,
            // which also gives Windows a moment to reconnect by itself once the radio is back.
            var fresh = condition == "radio-off" && last != "radio-off";
            var pending = _retry.TryGetValue(i.Id, out var retry);
            if (pending && !fresh && now < retry.Next) continue;
            var wait = !pending || fresh ? FirstRetry : TimeSpan.FromTicks(Math.Min(retry.Wait.Ticks * 2, MaxRetry.Ticks));
            _retry[i.Id] = (now + wait, wait);
            actions.Add(condition == "radio-off"
                ? new WifiAction.RadioOn(i.Id)
                : new WifiAction.Connect(i.Id, config.Ssid));
        }
        return (actions, events);
    }
}

/// <summary>Builds the all-user WLAN profile for the school network.</summary>
public static class WlanProfileXml
{
    static readonly XNamespace V1 = "http://www.microsoft.com/networking/WLAN/profile/v1";
    static readonly XNamespace V3 = "http://www.microsoft.com/networking/WLAN/profile/v3";

    public static string Build(WifiConfig c)
    {
        var auth = c.Security == "open"
            ? new XElement(V1 + "authEncryption",
                new XElement(V1 + "authentication", "open"),
                new XElement(V1 + "encryption", "none"),
                new XElement(V1 + "useOneX", "false"))
            : new XElement(V1 + "authEncryption",
                new XElement(V1 + "authentication", "WPA2PSK"),
                new XElement(V1 + "encryption", "AES"),
                new XElement(V1 + "useOneX", "false"));

        var security = new XElement(V1 + "security", auth);
        if (c.Security != "open")
            security.Add(new XElement(V1 + "sharedKey",
                new XElement(V1 + "keyType", c.Key!.Length == 64 ? "networkKey" : "passPhrase"),
                new XElement(V1 + "protected", "false"),
                new XElement(V1 + "keyMaterial", c.Key)));

        var doc = new XDocument(new XElement(V1 + "WLANProfile",
            new XElement(V1 + "name", c.Ssid),
            new XElement(V1 + "SSIDConfig",
                new XElement(V1 + "SSID",
                    new XElement(V1 + "hex", Convert.ToHexString(Encoding.UTF8.GetBytes(c.Ssid))),
                    new XElement(V1 + "name", c.Ssid)),
                new XElement(V1 + "nonBroadcast", c.Hidden ? "true" : "false")),
            new XElement(V1 + "connectionType", "ESS"),
            new XElement(V1 + "connectionMode", "auto"),
            new XElement(V1 + "MSM", security),
            // The school whitelists MAC addresses (ADR 0003): random hardware addresses must stay off.
            new XElement(V3 + "MacRandomization",
                new XElement(V3 + "enableRandomization", "false"))));
        return doc.Declaration + doc.ToString(SaveOptions.DisableFormatting);
    }
}
