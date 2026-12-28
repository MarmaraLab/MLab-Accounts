using System.Text;
using System.Text.RegularExpressions;

namespace MLab.Agent.Core;

/// <summary>
/// Checks a config before the agent accepts it. A rejected config is reported and the previous
/// one stays in force: a bad SSID or secret must never cut a PC off or lock a room out.
/// </summary>
public static partial class ConfigRules
{
    public static IReadOnlyList<string> Validate(AgentConfig c)
    {
        var errors = new List<string>();
        if (c.CheckInSeconds is < 10 or > 3600) errors.Add("checkInSeconds must be 10-3600");
        if (c.Offline is { } o) ValidateOffline(o, errors);
        if (c.Wifi is { } w) ValidateWifi(w, errors);
        if (c.Wallpaper is { } wallpaper && !Sha256Hex().IsMatch(wallpaper.Sha256))
            errors.Add("wallpaper.sha256 must be 64 lowercase hex digits");
        ValidateApps(c.Apps, errors);
        if (c.Updates is { } updates)
        {
            if (updates.Install.Count > 200 || updates.Install.Any(id => !UpdateId().IsMatch(id))) errors.Add("updates.install has an invalid ID");
            if (!TimeOnly.TryParseExact(updates.RestartFrom, "HH:mm", out _) || !TimeOnly.TryParseExact(updates.RestartTo, "HH:mm", out _))
                errors.Add("updates.restartFrom and restartTo must be times such as 17:00");
        }
        if (c.Agent is { } agent)
        {
            if (!Sha256Hex().IsMatch(agent.Sha256)) errors.Add("agent.sha256 must be 64 lowercase hex digits");
            if (!AgentVersion().IsMatch(agent.Version)) errors.Add("agent.version must be a version such as 0.10.0");
        }
        if (c.Veyon is { } veyon) ValidateVeyon(veyon, errors);
        if (c.VeyonRooms is { } rooms) ValidateRooms(rooms, errors);
        if (c.SignIn is { } signIn && (signIn.Groups.Count is 0 or > 50 || signIn.Groups.Any(g => !GroupName().IsMatch(g))))
            errors.Add("signIn.groups must hold 1-50 group names");
        if (c.Admins.Count > 100 || c.Admins.Any(a => !AccountName().IsMatch(a))) errors.Add("admins must hold at most 100 account names");
        if (c.Language is { } language && !LanguageTag().IsMatch(language))
            errors.Add("language must be a language tag such as tr-TR");
        if (c.Activity is { } activity)
        {
            if (activity.IgnoreSites.Count > 100) errors.Add("activity.ignoreSites may list at most 100 domains");
            if (activity.IgnoreSites.Any(d => !Domain().IsMatch(d))) errors.Add("activity.ignoreSites has an invalid domain");
        }
        if (c.Wipe is { } wipe)
        {
            foreach (var k in wipe.Keep)
                if (string.IsNullOrWhiteSpace(k)) errors.Add("wipe.keep has an empty entry");
            foreach (var path in wipe.KeepPaths)
                if (!LocalPath().IsMatch(path)) errors.Add("wipe.keepPaths must hold absolute paths such as C:\\Folder");
        }
        return errors;
    }

    [GeneratedRegex(@"^[A-Za-z]:\\(?:[^\\/:*?""<>|\x00-\x1f]+(?:\\[^\\/:*?""<>|\x00-\x1f]+)*\\?)?$")]
    private static partial Regex LocalPath();

    [GeneratedRegex(@"^[\p{L}\p{N}][\p{L}\p{N}._-]{0,63}$")]
    private static partial Regex AccountName();

    [GeneratedRegex("^[0-9a-f]{64}$")]
    private static partial Regex Sha256Hex();

    [GeneratedRegex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")]
    public static partial Regex UpdateId();

    [GeneratedRegex(@"^\d{1,5}\.\d{1,5}\.\d{1,5}$")]
    private static partial Regex AgentVersion();

    /// <summary>Also keeps the tag safe to put in the script that applies it.</summary>
    [GeneratedRegex("^[a-z]{2,3}-[A-Z]{2}$")]
    public static partial Regex LanguageTag();

    static void ValidateVeyon(VeyonConfig v, List<string> errors)
    {
        // The names and the group go on veyon-cli command lines.
        if (v.PublicKeys.Keys.Concat(v.PrivateKeys.Keys).Any(name => !VeyonKeyName().IsMatch(name)))
            errors.Add("veyon key names must be 1-64 letters, digits, - or _");
        if (v.PublicKeys.Values.Any(pem => !pem.StartsWith("-----BEGIN PUBLIC KEY-----", StringComparison.Ordinal)))
            errors.Add("veyon.publicKeys must be PEM public keys");
        if (v.PrivateKeys.Values.Any(pem => !pem.StartsWith("-----BEGIN PRIVATE KEY-----", StringComparison.Ordinal)))
            errors.Add("veyon.privateKeys must be PEM private keys");
        if (v.PrivateKeys.Count > 0 && (v.KeyGroup is null || !GroupName().IsMatch(v.KeyGroup)))
            errors.Add("veyon.keyGroup must name the group that may read the private keys");
    }

    [GeneratedRegex("^[A-Za-z0-9_-]{1,64}$")]
    public static partial Regex VeyonKeyName();

    /// <summary>A Windows group, optionally DOMAIN\group, with nothing that could leave its quotes.</summary>
    [GeneratedRegex(@"^[^""\x00-\x1f/\[\]:;|=,+*?<>]{1,256}(?<!\\)$")]
    public static partial Regex GroupName();

    static void ValidateRooms(VeyonRoomsConfig rooms, List<string> errors)
    {
        if (rooms.Objects.Count > 5000) errors.Add("veyonRooms may list at most 5000 rooms and PCs");
        var locations = rooms.Objects.Where(o => o.Type == VeyonNetworkObject.LocationType).Select(o => o.Uid).ToHashSet();
        foreach (var o in rooms.Objects)
        {
            if (!VeyonUid().IsMatch(o.Uid)) { errors.Add("veyonRooms has an invalid Uid"); continue; }
            if (o.Name.Length is 0 or > 256 || o.Name.Any(char.IsControl)) errors.Add($"veyonRooms.{o.Uid} has an invalid name");
            switch (o.Type)
            {
                case VeyonNetworkObject.LocationType:
                    break;
                case VeyonNetworkObject.HostType:
                    if (o.HostAddress is null || !HostAddress().IsMatch(o.HostAddress))
                        errors.Add($"veyonRooms.{o.Uid} needs a host name or IP address");
                    if (o.ParentUid is null || !locations.Contains(o.ParentUid))
                        errors.Add($"veyonRooms.{o.Uid} must be in one of the list's rooms");
                    break;
                default:
                    errors.Add($"veyonRooms.{o.Uid} must be a room (2) or a PC (3)");
                    break;
            }
        }
        if (rooms.Objects.GroupBy(o => o.Uid).Any(g => g.Count() > 1)) errors.Add("veyonRooms lists a Uid twice");
    }

    [GeneratedRegex(@"^\{[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\}$")]
    private static partial Regex VeyonUid();

    [GeneratedRegex(@"^[A-Za-z0-9.:_-]{1,255}$")]
    private static partial Regex HostAddress();

    [GeneratedRegex(@"^[a-z0-9]([a-z0-9-]{0,62}\.)*[a-z0-9-]{1,63}$")]
    private static partial Regex Domain();

    static void ValidateApps(IReadOnlyList<AppConfig> apps, List<string> errors)
    {
        if (apps.Count > 200) errors.Add("apps may list at most 200 apps");
        foreach (var a in apps)
        {
            if (!AppId().IsMatch(a.Id)) { errors.Add("apps has an invalid id"); continue; }
            if (!Sha256Hex().IsMatch(a.Sha256)) errors.Add($"apps.{a.Id}.sha256 must be 64 lowercase hex digits");
            if (a.Type is not ("msi" or "exe")) errors.Add($"apps.{a.Id}.type must be msi or exe");
            if (!AppText().IsMatch(a.Args)) errors.Add($"apps.{a.Id}.args must be at most 1000 characters on one line");
            if (a.Name.Length > 256 || a.Version.Length > 64) errors.Add($"apps.{a.Id} has too long a name or version");
            if (a.Detect is { } d && (d.Length is 0 or > 256 || d.Contains('\\') || d.Any(char.IsControl)))
                errors.Add($"apps.{a.Id}.detect is not a registry key name");
        }
        if (apps.GroupBy(a => a.Id, StringComparer.OrdinalIgnoreCase).Any(g => g.Count() > 1))
            errors.Add("apps lists an id twice");
    }

    [GeneratedRegex(@"^[A-Za-z0-9][A-Za-z0-9.+_-]{0,127}$")]
    private static partial Regex AppId();

    [GeneratedRegex(@"^[^\x00-\x1f]{0,1000}$")]
    private static partial Regex AppText();

    static void ValidateOffline(OfflineConfig o, List<string> errors)
    {
        if (!LocalAccountName().IsMatch(o.Account)) errors.Add("offline.account is not a valid local account name");
        if (!PrefixPattern().IsMatch(o.Prefix)) errors.Add("offline.prefix must be 0-16 letters, digits or -_.!");
        if (o.StepSeconds is < 60 or > 86400) errors.Add("offline.stepSeconds must be 60-86400");
        if (o.Digits is < 6 or > 8) errors.Add("offline.digits must be 6-8");
        if (o.EnterAfterSeconds is < 0 or > 3600) errors.Add("offline.enterAfterSeconds must be 0-3600");
        if (o.LeaveAfterSeconds is < 0 or > 3600) errors.Add("offline.leaveAfterSeconds must be 0-3600");
        try
        {
            if (OfflineCode.DecodeSecret(o.Secret).Length < 16) errors.Add("offline.secret must be at least 128 bits");
        }
        catch (Exception)
        {
            errors.Add("offline.secret is not valid base32");
        }
    }

    static void ValidateWifi(WifiConfig w, List<string> errors)
    {
        if (!IsValidSsid(w.Ssid)) errors.Add("wifi.ssid is not a valid network name");
        foreach (var s in w.Allowed)
            if (!IsValidSsid(s)) errors.Add($"wifi.allowed has an invalid network name");
        if (w.Allowed.Count > 0 && !w.Allowed.Contains(w.Ssid, StringComparer.Ordinal))
            errors.Add("wifi.allowed must include wifi.ssid");
        switch (w.Security)
        {
            case "open":
                if (w.Key is not null) errors.Add("wifi.key must be empty for an open network");
                break;
            case "wpa2-psk":
                if (w.Key is null || !(PassPhrase().IsMatch(w.Key) || HexKey().IsMatch(w.Key)))
                    errors.Add("wifi.key must be 8-63 printable ASCII characters or 64 hex digits");
                break;
            default:
                errors.Add("wifi.security must be wpa2-psk or open");
                break;
        }
    }

    /// <summary>
    /// 1-32 bytes, and nothing that could break out of a quoted netsh argument or an XML text node.
    /// </summary>
    public static bool IsValidSsid(string? ssid) =>
        !string.IsNullOrEmpty(ssid)
        && Encoding.UTF8.GetByteCount(ssid) <= 32
        && !ssid.Any(ch => char.IsControl(ch) || ch == '"');

    // Windows rejects these characters in local account names; 20 characters is the SAM limit.
    [GeneratedRegex(@"^[^""/\\\[\]:;|=,+*?<>@\s][^""/\\\[\]:;|=,+*?<>@]{0,19}$")]
    private static partial Regex LocalAccountName();

    [GeneratedRegex(@"^[A-Za-z0-9\-_.!]{0,16}$")]
    private static partial Regex PrefixPattern();

    [GeneratedRegex(@"^[\x20-\x7E]{8,63}$")]
    private static partial Regex PassPhrase();

    [GeneratedRegex(@"^[0-9A-Fa-f]{64}$")]
    private static partial Regex HexKey();
}
