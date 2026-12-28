namespace MLab.Agent.Core;

/// <summary>A signed-in Windows session. <see cref="Domain"/> is the computer name for local accounts.</summary>
public sealed record SessionInfo(int Id, string Domain, string User, string State);

public sealed record AgentEvent(string Id, DateTimeOffset Time, string Kind, IReadOnlyDictionary<string, string?> Data)
{
    public static AgentEvent Create(string kind, DateTimeOffset time, params (string Key, string? Value)[] data) =>
        new(Guid.NewGuid().ToString("N"), time, kind, data.ToDictionary(d => d.Key, d => d.Value));
}

/// <summary>An entry of Windows' installed-programs list. <see cref="Key"/> is its registry key's
/// name, which winget calls the product code.</summary>
public sealed record InstalledApp(string Key, string Name, string? Version, string? Publisher);

/// <summary>
/// An entry of the activity log (ADR 0008). <see cref="Kind"/> is <c>sign-in</c>, <c>sign-out</c>,
/// <c>app-open</c>, <c>app-close</c> or <c>web</c>. <see cref="Name"/> is the user (sign-ins), the
/// app or the site; <see cref="Detail"/> is the app's file, or the app a site was looked up from.
/// </summary>
public sealed record ActivityRecord(string Id, DateTimeOffset Time, string User, string Kind, string Name, string? Detail)
{
    public static ActivityRecord Create(DateTimeOffset time, string user, string kind, string name, string? detail = null) =>
        new(Guid.NewGuid().ToString("N"), time, user, kind, name, detail);
}

public sealed record WifiStatus(string Interface, bool RadioOn, bool HardwareRadioOn, bool Connected, string? Ssid);

/// <summary>Sent to the server on every check-in.</summary>
public sealed record StatusReport
{
    public string AgentVersion { get; init; } = "";
    public string? ConfigVersion { get; init; }
    public DateTimeOffset Time { get; init; }
    public IReadOnlyList<SessionInfo> Sessions { get; init; } = [];
    public IReadOnlyList<WifiStatus> Wifi { get; init; } = [];
    public bool WifiLocked { get; init; }
    /// <summary>Only the server's groups may sign in here (ADR 0029).</summary>
    public bool SignInLimited { get; init; }
    /// <summary>Those of <see cref="AgentConfig.Admins"/> who are administrators of this PC now.</summary>
    public IReadOnlyList<string> Admins { get; init; } = [];
    public bool OfflineMode { get; init; }
    public DateTimeOffset? MaintenanceUntil { get; init; }
    public IReadOnlyList<AgentEvent> Events { get; init; } = [];
    /// <summary>The installed-programs list, sent only when it changed since the server last got it.</summary>
    public IReadOnlyList<InstalledApp>? Apps { get; init; }
    /// <summary>What the Start menu can start (ADR 0016), sent like <see cref="Apps"/>.</summary>
    public IReadOnlyList<StartProgram>? Programs { get; init; }
    /// <summary>The Windows updates this PC lacks (ADR 0018), sent like <see cref="Apps"/>.</summary>
    public IReadOnlyList<WindowsUpdate>? Updates { get; init; }
    public string? WindowsBuild { get; init; }
    public bool RestartPending { get; init; }
    /// <summary>Activity log entries not yet delivered (ADR 0008): empty while the log is off.</summary>
    public IReadOnlyList<ActivityRecord> Activity { get; init; } = [];
    /// <summary>Remote commands that ended (ADR 0032).</summary>
    public IReadOnlyList<CommandResult> Results { get; init; } = [];
    /// <summary>Until when SSH is open, and the key it identifies itself with. Null: it isn't.</summary>
    public DateTimeOffset? SshUntil { get; init; }
    public string? SshHostKey { get; init; }
}

/// <summary>The server's answer: a new config when the agent's is out of date, and commands.</summary>
public sealed record CheckInResponse
{
    public AgentConfig? Config { get; init; }
    public IReadOnlyList<AgentCommand> Commands { get; init; } = [];
    /// <summary>Check in again after this: an admin is at work in this PC. Null: as the config says.</summary>
    public int? NextSeconds { get; init; }
}

public sealed record AgentCommand
{
    public string Id { get; init; } = "";
    /// <summary><c>maintenance</c> (until <see cref="Until"/>), <c>end-maintenance</c>, <c>wipe</c>, and for remote
    /// access (ADR 0032) <c>run</c>, <c>ssh-open</c> or <c>ssh-close</c>.</summary>
    public string Kind { get; init; } = "";
    public DateTimeOffset? Until { get; init; }
    /// <summary><c>run</c>: what to run in PowerShell, and for how long at most. Not started after <see cref="Until"/>.</summary>
    public string? Script { get; init; }
    public int? Seconds { get; init; }
    /// <summary><c>ssh-open</c>: who may connect, from where, and the OpenSSH archive's hash.</summary>
    public string? PublicKey { get; init; }
    public string? From { get; init; }
    public string? Sha256 { get; init; }
}
