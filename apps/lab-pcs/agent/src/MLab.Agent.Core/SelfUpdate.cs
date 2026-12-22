namespace MLab.Agent.Core;

/// <summary>The agent version the server offers this PC (ADR 0017). The exe comes from the server by its hash.</summary>
public sealed record AgentUpdateConfig
{
    public string Version { get; init; } = "";
    /// <summary>SHA-256 of the exe, in lowercase hex.</summary>
    public string Sha256 { get; init; } = "";
}

/// <summary>What the agent needs from Windows to replace itself.</summary>
public interface ISelfUpdate
{
    /// <summary>Where the new exe is downloaded to: a folder only SYSTEM and Administrators can write to.</summary>
    string NewFile();

    /// <summary>Runs the downloaded exe to see that it works here and is the version it should be.
    /// Throws if not.</summary>
    void Check(AgentUpdateConfig update);

    /// <summary>Hands over to a copy of this version (<see cref="UpdateRunner"/>), which stops the service.</summary>
    void Start(AgentUpdateConfig update);

    /// <summary>Records that this version checked in with the server. True if an update was waiting for that.</summary>
    bool CheckedIn(string version);

    /// <summary>The update that was undone since the agent last asked, if any.</summary>
    FailedUpdate? TakeFailure();
}

public sealed record FailedUpdate(string Version, string Sha256, string Error);

/// <summary>How often an update failed on this PC, and when to try again.</summary>
public sealed record UpdateFailures(int Count, DateTimeOffset Retry);

/// <summary>An update in progress, on disk so that it survives a restart.</summary>
public sealed record UpdatePlan
{
    public string Version { get; init; } = "";
    public string Sha256 { get; init; } = "";
    /// <summary>How many times the runner started on it: more than once if the PC restarted meanwhile.</summary>
    public int Runs { get; init; }
    /// <summary>Why it's being undone; null while the new version still has its chance.</summary>
    public string? Undo { get; init; }
}

/// <summary>What the runner needs from Windows.</summary>
public interface IUpdateHost
{
    /// <summary>The plan, or null when there's none (left): an install by hand removes it.</summary>
    UpdatePlan? Load();
    void Save(UpdatePlan plan);
    /// <summary>Whether the exe in place has this hash.</summary>
    bool Installed(string sha256);
    /// <summary>Forgets earlier check-ins, stops the service, puts the new exe in place and starts it.</summary>
    void InstallNew();
    /// <summary>The same with this copy of the old exe.</summary>
    void InstallOld();
    bool CheckedIn(string version);
    /// <summary>Removes the plan, the scheduled task and the new exe, and keeps the failure for the agent.</summary>
    void Finish(FailedUpdate? failure);
}

/// <summary>
/// Swaps the agent for the new version and puts the old one back unless the new one checks in with
/// the server (ADR 0017). Runs in a copy of the old version, from a scheduled task that also runs at
/// startup, so it picks up where a restart or a power cut left it.
/// </summary>
public sealed class UpdateRunner(IUpdateHost host, TimeProvider time)
{
    /// <summary>A PC that restarts this often during one update isn't getting anywhere with it.</summary>
    public const int MaxRuns = 5;
    public TimeSpan CheckInWithin { get; init; } = TimeSpan.FromMinutes(10);
    public TimeSpan Poll { get; init; } = TimeSpan.FromSeconds(5);
    /// <summary>Between tries at putting the old version back: without an agent the PC is out of reach.</summary>
    public TimeSpan UndoRetry { get; init; } = TimeSpan.FromSeconds(30);

    public async Task RunAsync(CancellationToken ct)
    {
        if (host.Load() is not { } plan)
        {
            host.Finish(null);
            return;
        }
        plan = plan with { Runs = plan.Runs + 1 };
        if (plan.Undo is null && plan.Runs > MaxRuns) plan = plan with { Undo = "the PC kept restarting during the update" };
        host.Save(plan);

        if (plan.Undo is null)
        {
            var error = await TryNewAsync(plan, ct);
            if (host.Load() is null) return;   // someone installed an agent by hand meanwhile: theirs stays
            if (error is null)
            {
                host.Finish(null);
                return;
            }
            plan = plan with { Undo = error };
            host.Save(plan);
        }

        for (var attempt = 1; ; attempt++)
        {
            try
            {
                host.InstallOld();
                break;
            }
            catch (Exception) when (attempt < 20)
            {
                await Task.Delay(UndoRetry, time, ct);
                if (host.Load() is null) return;
            }
        }
        host.Finish(new FailedUpdate(plan.Version, plan.Sha256, plan.Undo!));
    }

    /// <summary>Null once the new version has checked in, else why it's no good.</summary>
    async Task<string?> TryNewAsync(UpdatePlan plan, CancellationToken ct)
    {
        try
        {
            if (!host.Installed(plan.Sha256)) host.InstallNew();
        }
        catch (Exception e)
        {
            return $"couldn't start the new version: {e.Message}";
        }
        var deadline = time.GetUtcNow() + CheckInWithin;
        while (true)
        {
            if (host.CheckedIn(plan.Version) || host.Load() is null) return null;
            if (time.GetUtcNow() >= deadline) return $"the new version didn't check in within {CheckInWithin.TotalMinutes:0} minutes";
            await Task.Delay(Poll, time, ct);
        }
    }
}
