using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace MLab.Agent.Core;

/// <summary>
/// What the server tells an agent to do. The agent caches the last valid one, so the wipe, the
/// Wi-Fi lock and the offline unlock keep working while the server is unreachable.
/// </summary>
public sealed record AgentConfig
{
    public string Version { get; init; } = "";
    public int CheckInSeconds { get; init; } = 30;
    public OfflineConfig? Offline { get; init; }
    public WifiConfig? Wifi { get; init; }
    public WipeConfig? Wipe { get; init; }
    public VeyonConfig? Veyon { get; init; }
    public WallpaperConfig? Wallpaper { get; init; }
    public IReadOnlyList<AppConfig> Apps { get; init; } = [];
    /// <summary>Teacher PCs only: the rooms and PCs Veyon Master shows.</summary>
    public VeyonRoomsConfig? VeyonRooms { get; init; }
    /// <summary>The activity log's parts that are on (ADR 0008). Absent: nothing is recorded.</summary>
    public ActivityConfig? Activity { get; init; }
    /// <summary>Windows' language, as a tag such as <c>tr-TR</c>: the display language, regional
    /// format and region of the sign-in screen and of every new profile. Absent: left as it is.</summary>
    public string? Language { get; init; }
    /// <summary>Turns Windows' recovery environment off (ADR 0023). False or absent: back on, if the agent turned it off.</summary>
    public bool RecoveryOff { get; init; }
    /// <summary>The agent version this PC should run (ADR 0017). Absent: it keeps its own.</summary>
    public AgentUpdateConfig? Agent { get; init; }
    /// <summary>Windows updates (ADR 0018). Absent: Windows updates itself.</summary>
    public UpdatesConfig? Updates { get; init; }
    /// <summary>Accounts of the PC's domain that are administrators of this PC (ADR 0034), by name.</summary>
    public IReadOnlyList<string> Admins { get; init; } = [];
    /// <summary>General and teacher PCs (ADRs 0029, 0034): who may sign in. Absent: anyone, as Windows has it.</summary>
    public SignInConfig? SignIn { get; init; }
    /// <summary>Whether the server may send commands and open SSH (ADR 0032).</summary>
    public bool Remote { get; init; }
    /// <summary>The PC doesn't go to sleep by itself while it's plugged in.</summary>
    public bool KeepAwake { get; init; }
}

/// <summary>Who may sign in at this PC, besides its administrators and the offline account.</summary>
public sealed record SignInConfig
{
    /// <summary>Groups of the PC's domain, by name.</summary>
    public IReadOnlyList<string> Groups { get; init; } = [];
}

/// <summary>Which parts of the activity log (ADR 0008) the server has switched on.</summary>
public sealed record ActivityConfig
{
    /// <summary>Sign-ins and sign-outs.</summary>
    public bool Sessions { get; init; }
    /// <summary>Apps opened and closed.</summary>
    public bool Apps { get; init; }
    /// <summary>Sites visited, from the PC's DNS lookups.</summary>
    public bool Web { get; init; }
    /// <summary>Domains never logged, with their subdomains: Windows' own checks, the AD realm.</summary>
    public IReadOnlyList<string> IgnoreSites { get; init; } = [];

    public bool Any => Sessions || Apps || Web;
}

/// <summary>ADR 0005: the shared offline account and its rotating code.</summary>
public sealed record OfflineConfig
{
    public string Account { get; init; } = "ogrenci";
    public string Prefix { get; init; } = "Lab";
    /// <summary>Base32 TOTP secret of the room.</summary>
    public string Secret { get; init; } = "";
    public int StepSeconds { get; init; } = 600;
    public int Digits { get; init; } = 6;
    public int EnterAfterSeconds { get; init; } = 120;
    public int LeaveAfterSeconds { get; init; } = 30;
    public string? Room { get; init; }
}

/// <summary>ADR 0006: the school network profile and the lock that keeps PCs on it.</summary>
public sealed record WifiConfig
{
    public string Ssid { get; init; } = "";
    /// <summary><c>wpa2-psk</c> or <c>open</c>.</summary>
    public string Security { get; init; } = "wpa2-psk";
    public string? Key { get; init; }
    public bool Hidden { get; init; }
    /// <summary>Networks the PC may join. Empty means only <see cref="Ssid"/>.</summary>
    public IReadOnlyList<string> Allowed { get; init; } = [];
    public bool Lock { get; init; } = true;

    [JsonIgnore]
    public IReadOnlyList<string> AllowedOrSsid => Allowed.Count > 0 ? Allowed : [Ssid];
}

public sealed record WipeConfig
{
    /// <summary>Students' profiles and what they left in the shared folders, and the offline account's.</summary>
    public bool Enabled { get; init; } = true;
    /// <summary>With <see cref="Enabled"/> off: the same, for the offline account alone (ADR 0029).</summary>
    public bool OfflineOnly { get; init; }
    [JsonIgnore] public bool Any => Enabled || OfflineOnly;
    /// <summary>Accounts whose profiles are never deleted, as <c>DOMAIN\name</c>.</summary>
    public IReadOnlyList<string> Keep { get; init; } = [];
    /// <summary>Also clean up outside the profiles: close the top level of the shared folders
    /// and delete what students own wherever they can write.</summary>
    public bool Shared { get; init; } = true;
    /// <summary>Folders (absolute paths) that the shared-folder cleanup leaves alone, for software
    /// that needs them.</summary>
    public IReadOnlyList<string> KeepPaths { get; init; } = [];
}

/// <summary>The desktop wallpaper. The config carries only its hash; the image is downloaded.</summary>
public sealed record WallpaperConfig
{
    /// <summary>SHA-256 of the JPEG, in lowercase hex.</summary>
    public string Sha256 { get; init; } = "";
    /// <summary>An admin gave it to this PC (ADR 0035): everyone who signs in gets it and can't change it. Without
    /// this the file is only put in place, for the lab PC GPO's policy to use.</summary>
    public bool Enforce { get; init; }
}

/// <summary>
/// The room list for Veyon Master on a teacher PC: Veyon's own <c>BuiltinDirectory/NetworkObjects</c>
/// entries, with Veyon's own field names. Applied apart from <see cref="VeyonConfig"/>, without
/// restarting Veyon's service: Master reads it again by itself about once a minute.
/// </summary>
public sealed record VeyonRoomsConfig
{
    public string Version { get; init; } = "";
    public IReadOnlyList<VeyonNetworkObject> Objects { get; init; } = [];
}

/// <summary>A room (<see cref="LocationType"/>) or a PC in one (<see cref="HostType"/>).</summary>
public sealed record VeyonNetworkObject
{
    public const int LocationType = 2;
    public const int HostType = 3;

    [JsonPropertyName("Type")] public int Type { get; init; }
    [JsonPropertyName("Uid")] public string Uid { get; init; } = "";
    [JsonPropertyName("Name")] public string Name { get; init; } = "";
    [JsonPropertyName("HostAddress")] public string? HostAddress { get; init; }
    [JsonPropertyName("ParentUid")] public string? ParentUid { get; init; }
}

/// <summary>An app every lab PC installs (ADR 0007). The installer comes from the server by its hash.</summary>
public sealed record AppConfig
{
    /// <summary>The winget package ID, e.g. <c>7zip.7zip</c>.</summary>
    public string Id { get; init; } = "";
    public string Name { get; init; } = "";
    public string Version { get; init; } = "";
    /// <summary>SHA-256 of the installer, in lowercase hex.</summary>
    public string Sha256 { get; init; } = "";
    /// <summary><c>msi</c> (run with msiexec) or <c>exe</c>.</summary>
    public string Type { get; init; } = "";
    /// <summary>Silent switches for an exe; extra properties for an msi.</summary>
    public string Args { get; init; } = "";
    /// <summary>The installed-programs key the app registers: if it's there, the app is installed.</summary>
    public string? Detect { get; init; }
}

public sealed record VeyonConfig
{
    public string Version { get; init; } = "";
    /// <summary>Veyon's exported configuration (JSON), applied with <c>veyon-cli config import</c>.</summary>
    public string Config { get; init; } = "";
    /// <summary>Public keys by name, applied with <c>veyon-cli authkeys import name/public</c>.</summary>
    public IReadOnlyDictionary<string, string> PublicKeys { get; init; } = new Dictionary<string, string>();
    /// <summary>Teacher PCs only: their room's private key by name, applied with
    /// <c>veyon-cli authkeys import name/private</c>. Like the public keys, the whole set.</summary>
    public IReadOnlyDictionary<string, string> PrivateKeys { get; init; } = new Dictionary<string, string>();
    /// <summary>The group allowed to read <see cref="PrivateKeys"/> on this PC, such as MLab Teachers.</summary>
    public string? KeyGroup { get; init; }
}

public static class Json
{
    public static readonly JsonSerializerOptions Options = new(JsonSerializerDefaults.Web)
    {
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull,
    };

    /// <summary>A stable hash of a value's JSON form, used to tell whether a setting changed.</summary>
    public static string Fingerprint<T>(T value) =>
        Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(JsonSerializer.Serialize(value, Options))));
}
