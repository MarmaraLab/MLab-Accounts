namespace MLab.Agent.Core;

/// <summary>Windows updates under the server's control (ADR 0018). Absent: Windows updates itself.</summary>
public sealed record UpdatesConfig
{
    /// <summary>The updates this PC may install now, by Windows Update's own IDs.</summary>
    public IReadOnlyList<string> Install { get; init; } = [];
    /// <summary>When the agent may restart the PC to finish an update, local time. It may cross midnight.</summary>
    public string RestartFrom { get; init; } = "17:00";
    public string RestartTo { get; init; } = "07:00";
}

/// <summary>An update Windows offers this PC. <see cref="Build"/> is the Windows build a monthly
/// update brings (26300.10251); null for the others.</summary>
public sealed record WindowsUpdate(string Id, string Title, string? Kb, string? Build, string? Published, bool Security);

/// <summary>What came of one update. <see cref="Error"/> is null if it worked.</summary>
public sealed record UpdateResult(string Id, string? Error);

public interface IWindowsUpdates
{
    /// <summary>Turns Windows' automatic updates off (by policy), or gives them back to Windows.</summary>
    void SetManaged(bool on);

    /// <summary>Asks Windows Update what this PC lacks. Installs antivirus definitions on the way: they never wait, and aren't listed.</summary>
    Task<IReadOnlyList<WindowsUpdate>> SearchAsync(CancellationToken ct);

    /// <summary>Downloads the updates, and installs them if asked.</summary>
    Task<IReadOnlyList<UpdateResult>> GetAsync(IReadOnlyList<string> ids, bool install, CancellationToken ct);

    /// <summary>Whether Windows waits for a restart to finish an update.</summary>
    bool RestartPending();

    /// <summary>The Windows build with its update number, such as 26300.10251.</summary>
    string Build();

    void Restart();
}
