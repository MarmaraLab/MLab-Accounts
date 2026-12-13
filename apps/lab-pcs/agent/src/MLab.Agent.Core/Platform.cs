namespace MLab.Agent.Core;

/// <summary>Everything the agent loop needs from Windows, behind interfaces so the loop is testable.</summary>
public sealed record Platform(
    string ComputerName,
    IDcProbe Dc,
    ISessionSource Sessions,
    IOfflineAccount Account,
    IProfileStore Profiles,
    IWifi Wifi,
    IVeyon Veyon,
    IServerClient Server,
    IStateStore Store);

public interface IDcProbe
{
    /// <summary>Whether a domain controller answers. Must not throw.</summary>
    Task<bool> IsReachableAsync(CancellationToken ct);
}

public interface ISessionSource
{
    IReadOnlyList<SessionInfo> List();
}

public interface IOfflineAccount
{
    /// <summary>Creates the local standard user, disabled with a random password, if it doesn't exist.</summary>
    void Ensure(string name);

    void Enable(string name, string password);

    void SetPassword(string name, string password);

    /// <summary>Sets a random password and disables the account. Does nothing if it doesn't exist.</summary>
    void Disable(string name);

    string? Sid(string name);
}

public interface IProfileStore
{
    /// <summary>The SID of the domain this PC is joined to, or null if it isn't joined. Read
    /// locally, so it works while the DC is unreachable.</summary>
    string? DomainSid { get; }

    IReadOnlyList<ProfileInfo> List();

    void Delete(string sid);

    /// <summary>Resolves <c>DOMAIN\name</c> to a SID, or null if it can't be resolved now.</summary>
    string? ResolveSid(string account);
}

public interface IWifi
{
    IReadOnlyList<WifiInterface> Interfaces();

    /// <summary>Adds or replaces the all-user profile on every Wi-Fi interface.</summary>
    void SetProfile(string profileXml);

    /// <summary>Allows only <paramref name="allowed"/> and denies every other network.</summary>
    void SetFilters(IReadOnlyList<string> allowed, IReadOnlyList<string>? previous);

    void ClearFilters(IReadOnlyList<string> previous);

    void RadioOn(Guid iface);

    void Connect(Guid iface, string profile);

    /// <summary>Calls <paramref name="changed"/> (on any thread) when a radio, connection or filter
    /// changes, until disposed. Lets the agent react at once instead of at its next tick. Null
    /// when there's no WLAN service to watch right now: the agent tries again later.</summary>
    IDisposable? WatchChanges(Action changed);
}

public interface IVeyon
{
    bool Installed { get; }

    void Apply(VeyonConfig config);
}

public interface IServerClient
{
    Task<CheckInResponse> CheckInAsync(StatusReport report, CancellationToken ct);
}

public interface IStateStore
{
    AgentState Load();

    void Save(AgentState state);
}

/// <summary>What the agent keeps on disk between restarts. Holds secrets: the store encrypts it.</summary>
public sealed class AgentState
{
    public AgentConfig? Config { get; set; }
    /// <summary>The local account the agent manages as the offline account, so a rename can disable the old one.</summary>
    public string? OfflineAccount { get; set; }
    /// <summary>Fingerprint of the Wi-Fi profile last written.</summary>
    public string? AppliedWifiProfile { get; set; }
    /// <summary>Networks the WLAN filter currently allows; null when no lock is applied.</summary>
    public List<string>? LockedSsids { get; set; }
    public string? AppliedVeyonVersion { get; set; }
    /// <summary>Resolved SIDs of the wipe keep list, so the wipe works with no DC.</summary>
    public Dictionary<string, string> KeepSids { get; set; } = [];
    public DateTimeOffset? MaintenanceUntil { get; set; }
    public List<AgentEvent> PendingEvents { get; set; } = [];
}
