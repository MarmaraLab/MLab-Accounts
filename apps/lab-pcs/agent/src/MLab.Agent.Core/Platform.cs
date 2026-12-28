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
    IStateStore Store,
    ISharedFolders Shared,
    IWallpaper Wallpaper,
    IApps Apps,
    IActivitySource Activity,
    ILanguage Language,
    ISelfUpdate Update,
    IWindowsUpdates Updates,
    IRecovery Recovery,
    ISignInRights SignIn,
    ILocalAdmins Admins,
    IPcLog Log,
    IRemoteShell Shell,
    IRemoteSsh Ssh,
    IPower Power);

public interface IDcProbe
{
    /// <summary>Whether a domain controller answers. Must not throw.</summary>
    Task<bool> IsReachableAsync(CancellationToken ct);

    /// <summary>Asks Windows to take its time from the DC now, without waiting for it.</summary>
    void SyncClock();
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

/// <summary>Places outside the profiles that students can write to (ADR 0006).</summary>
public interface ISharedFolders
{
    /// <summary>Folders whose top level is closed to students: the system drive's root,
    /// ProgramData and the Public profile.</summary>
    IReadOnlyList<string> CloseRoots { get; }

    /// <summary>Where the sweep starts: each fixed drive's root, and the Public profile.</summary>
    IReadOnlyList<string> SweepRoots { get; }

    /// <summary>Checked even where students can't add things: the recycle bins.</summary>
    IReadOnlyList<string> AlwaysCheck { get; }

    /// <summary>Never entered: the profiles (the profile wipe covers them), and stores that
    /// Windows services manage: the Task Scheduler's, the print spooler's, the key stores.</summary>
    IReadOnlyList<string> NeverSweep { get; }

    IFileTree Files { get; }

    /// <summary>The folder's own access list as SDDL, to put back later.</summary>
    string ReadSddl(string folder);

    IReadOnlyList<AceInfo> ReadAcl(string folder);

    /// <summary>Sets the folder's own access list, leaving its subfolders as they are.</summary>
    void WriteAcl(string folder, IReadOnlyList<AceInfo> acl);

    /// <summary>Puts back an access list read with <see cref="ReadSddl"/>.</summary>
    void WriteSddl(string folder, string sddl);

    IReadOnlyList<ScheduledTaskInfo> Tasks();

    void DeleteTask(string path);
}

public interface IVeyon
{
    bool Installed { get; }

    void Apply(VeyonConfig config);

    /// <summary>Replaces Master's room list (an empty one clears it) without restarting the service.</summary>
    void SetRooms(IReadOnlyList<VeyonNetworkObject> objects);
}

public interface IServerClient
{
    Task<CheckInResponse> CheckInAsync(StatusReport report, CancellationToken ct);

    /// <summary>The wallpaper whose hash the config carries.</summary>
    Task<byte[]> GetWallpaperAsync(CancellationToken ct);

    /// <summary>Streams the installer with this hash into <paramref name="file"/> and returns the
    /// SHA-256 of what arrived.</summary>
    Task<string> DownloadAppAsync(string sha256, string file, CancellationToken ct);
}

/// <summary>Installed programs and app installs (ADR 0007).</summary>
public interface IApps
{
    /// <summary>The machine-wide entries of Windows' installed-programs list, both 32- and 64-bit,
    /// without system components and updates.</summary>
    IReadOnlyList<InstalledApp> List();

    /// <summary>The programs in the Start menu that every user of the PC gets.</summary>
    IReadOnlyList<StartProgram> StartMenu();

    /// <summary>Where to download this installer: a folder only SYSTEM and Administrators can
    /// write to, so nobody can swap the file between the hash check and the run.</summary>
    string InstallerPath(AppConfig app);

    /// <summary>Runs the installer silently and waits for it; returns its exit code.</summary>
    Task<int> RunAsync(AppConfig app, string file, CancellationToken ct);

    void Delete(string file);
}

/// <summary>A program running in a signed-in user's session, as that user.</summary>
/// <param name="AutoStart">Started by Windows at sign-in (a Run key or the Startup folder), not by the user.</param>
public sealed record UserProcess(int Pid, int SessionId, string User, string Path, string Name, bool AutoStart = false);

/// <summary>A DNS lookup, and the process that made it.</summary>
public sealed record DnsLookup(DateTimeOffset Time, int Pid, string Name);

/// <summary>What the activity log (ADR 0008) reads from Windows.</summary>
public interface IActivitySource
{
    /// <summary>Programs running as the user of a non-zero session: not SYSTEM's, not services'.</summary>
    IReadOnlyList<UserProcess> Processes();
    /// <summary>Starts or stops recording DNS lookups, readable only by SYSTEM and Administrators,
    /// and makes browsers use Windows' resolver so their lookups are recorded. Stopping clears
    /// what was recorded.</summary>
    void SetWebLog(bool on);
    /// <summary>The lookups recorded since the last call (none the first time).</summary>
    IReadOnlyList<DnsLookup> Lookups();
}

/// <summary>The desktop wallpaper file. The lab PC GPO's Desktop Wallpaper policy points to it,
/// which also stops students changing it. On other PCs the agent makes it everyone's when told to (ADR 0035).</summary>
public interface IWallpaper
{
    /// <summary>Puts this JPEG in place.</summary>
    void Install(byte[] jpeg);

    /// <summary>Puts Windows' own default image in place, so the policy never points at a missing file.</summary>
    void InstallDefault();

    /// <summary>Makes the file everyone's wallpaper on this PC, or gives everyone their own back.</summary>
    void Enforce(bool on);

    /// <summary>Has a signed-in session show the change now rather than from the next sign-in. giveBack: the
    /// user's own picture comes back, unless a policy still names one.</summary>
    void Show(int session, bool giveBack);
}

/// <summary>Windows' language for the whole PC.</summary>
public interface ILanguage
{
    /// <summary>Installs the language from Windows Update if it's missing (minutes, the first
    /// time) and makes it the system's: display language, non-Unicode programs' locale, region,
    /// and the settings of the sign-in screen and of new profiles. Existing profiles keep theirs.
    /// Fully in effect after a restart. Runs only while Windows Update has nothing to do, and a
    /// missing language is installed in a run of its own: otherwise it returns why it waits.
    /// Null once set.</summary>
    Task<string?> SetAsync(string tag, CancellationToken ct);

    /// <summary>Lifts the Windows Update pause that holds updates between a switch of language and
    /// the restart that applies it, once that restart has happened.</summary>
    void ResumeUpdates();

    /// <summary>Why a language can't be added now: Windows is installing updates, or an update
    /// waits for the restart that finishes it. Null when Windows is free.</summary>
    string? Busy();
}

/// <summary>Windows' recovery environment (ADR 0023): the menu behind Shift + Restart, with "Reset this PC".</summary>
public interface IRecovery
{
    bool IsOn();

    /// <summary>Takes seconds: Windows moves the recovery image in or out of place.</summary>
    Task SetAsync(bool on, CancellationToken ct);
}

/// <summary>Who may sign in at the PC: Windows' "Allow log on locally" right (ADR 0029).</summary>
public interface ISignInRights
{
    /// <summary>The SIDs of the accounts and groups that hold it.</summary>
    IReadOnlyList<string> Read();

    /// <summary>Makes these the only holders. Refuses a list without the Administrators group.</summary>
    void Write(IReadOnlyList<string> sids);
}

/// <summary>The PC's own Administrators group (ADR 0034).</summary>
public interface ILocalAdmins
{
    /// <summary>The SIDs of its members.</summary>
    IReadOnlyList<string> Read();

    void Add(string sid);

    void Remove(string sid);
}

/// <summary>What was read from one of Windows' logs, and the newest entry seen.</summary>
public sealed record PcLogRead(IReadOnlyList<PcLogEntry> Entries, long Last);

/// <summary>Windows' own logs (ADR 0032).</summary>
public interface IPcLog
{
    /// <summary>The entries <see cref="PcLogEvents.Sources"/> asks of this log, after record <paramref name="after"/>,
    /// oldest first. The first time (0), or when the log was cleared since: those after <paramref name="since"/>.</summary>
    PcLogRead Read(string log, long after, DateTimeOffset since, int max);
}

/// <summary>Runs an admin's command (ADR 0032).</summary>
public interface IRemoteShell
{
    /// <summary>In PowerShell, as SYSTEM, with no window. Stopped with all it started after <paramref name="limit"/>,
    /// and when the agent stops.</summary>
    Task<ShellOutcome> RunAsync(string script, TimeSpan limit, CancellationToken ct);
}

/// <summary>An SSH server of the agent's own (ADR 0032), apart from any Windows may have.</summary>
public interface IRemoteSsh
{
    /// <summary>Where to download the OpenSSH archive to, or null if it's here already.</summary>
    string? ArchiveFile(string sha256);

    /// <summary>Makes the account, opens the firewall for the server and starts it. Returns its public host key.
    /// It ends with the agent's process, however that ends.</summary>
    Task<string> OpenAsync(SshRequest request, CancellationToken ct);

    bool IsRunning { get; }

    /// <summary>Ends the sessions and takes back the server, the firewall rule and the account. Does nothing if
    /// there's none.</summary>
    void Close();
}

public interface IPower
{
    bool PluggedIn { get; }

    /// <summary>Whether the agent keeps Windows from going to sleep by itself. The lid and the button still work.</summary>
    void KeepAwake(bool on);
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
    /// <summary>The agent version that saved <see cref="Config"/>. An older one drops the settings it doesn't know.</summary>
    public string? ConfigSavedBy { get; set; }
    /// <summary>The local account the agent manages as the offline account, so a rename can disable the old one.</summary>
    public string? OfflineAccount { get; set; }
    /// <summary>Fingerprint of the Wi-Fi profile last written.</summary>
    public string? AppliedWifiProfile { get; set; }
    /// <summary>Networks the WLAN filter currently allows; null when no lock is applied.</summary>
    public List<string>? LockedSsids { get; set; }
    public string? AppliedVeyonVersion { get; set; }
    /// <summary>The version of the room list in Veyon's config, on a teacher PC.</summary>
    public string? AppliedVeyonRooms { get; set; }
    /// <summary>The SHA-256 of the wallpaper in place, or <c>default</c> for Windows' own.</summary>
    public string? AppliedWallpaper { get; set; }
    /// <summary>Whether the agent made it everyone's (ADR 0035), to take that back.</summary>
    public bool WallpaperEnforced { get; set; }
    /// <summary>The language last made Windows' own.</summary>
    public string? AppliedLanguage { get; set; }
    /// <summary>Apps of the catalog this PC has, by ID, with the installer hash that put them there.</summary>
    public Dictionary<string, string> InstalledApps { get; set; } = new(StringComparer.OrdinalIgnoreCase);
    /// <summary>Agent updates that didn't work on this PC (ADR 0017), by the exe's hash.</summary>
    public Dictionary<string, UpdateFailures> FailedUpdates { get; set; } = [];
    /// <summary>Whether the agent turned Windows' automatic updates off (ADR 0018), to give them back.</summary>
    public bool UpdatesManaged { get; set; }
    /// <summary>Whether the agent turned Windows' recovery environment off, to turn it back on.</summary>
    public bool RecoveryOff { get; set; }
    public Dictionary<string, UpdateFailures> UpdateFailures { get; set; } = [];
    /// <summary>Updates installed since the last restart for updates.</summary>
    public HashSet<string> UpdatesToFinish { get; set; } = [];
    public DateTimeOffset? LastUpdateRestart { get; set; }
    /// <summary>Who could sign in before the agent limited it (ADR 0029), to put back. Null: not limited.</summary>
    public List<string>? SignInBefore { get; set; }
    /// <summary>Resolved SIDs of the groups that may sign in, so the limit holds with no DC.</summary>
    public Dictionary<string, string> SignInSids { get; set; } = [];
    /// <summary>Resolved SIDs of the accounts the server makes administrators (ADR 0034).</summary>
    public Dictionary<string, string> AdminSids { get; set; } = new(StringComparer.OrdinalIgnoreCase);
    /// <summary>Whom the agent added to the Administrators group, by SID, with the name: only they are ever taken out.</summary>
    public Dictionary<string, string> AdminsAdded { get; set; } = [];
    /// <summary>Resolved SIDs of the wipe keep list, so the wipe works with no DC.</summary>
    public Dictionary<string, string> KeepSids { get; set; } = [];
    /// <summary>Folders whose top level the agent closed to students, with their access lists
    /// from before (SDDL), to put back if the cleanup is turned off or the agent uninstalled.</summary>
    public Dictionary<string, string> ClosedFolders { get; set; } = [];
    public DateTimeOffset? MaintenanceUntil { get; set; }
    public List<AgentEvent> PendingEvents { get; set; } = [];
    /// <summary>Activity log entries the server hasn't got yet. Saved with the rest of the state,
    /// but adding one doesn't force a save: at worst a crash loses a check-in's worth.</summary>
    public List<ActivityRecord> PendingActivity { get; set; } = [];
    /// <summary>Whether the agent turned the DNS log on, so it knows to turn it off again.</summary>
    public bool WebLogOn { get; set; }
    /// <summary>The newest entry read of each of Windows' logs (ADR 0032).</summary>
    public Dictionary<string, long> LogRecords { get; set; } = [];
    /// <summary>The remote command being run, to tell the server if it took the agent down.</summary>
    public string? RunningCommand { get; set; }
    public List<CommandResult> PendingResults { get; set; } = [];
    /// <summary>SSH was opened and not yet closed: whoever finds this closes it.</summary>
    public bool SshOpen { get; set; }
}
