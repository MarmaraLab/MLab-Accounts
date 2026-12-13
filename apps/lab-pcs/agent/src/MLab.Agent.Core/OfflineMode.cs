namespace MLab.Agent.Core;

public enum OfflinePhase { Online, Offline }

public sealed record OfflineState
{
    /// <summary>False until the first decision after the agent starts.</summary>
    public bool Started { get; init; }
    public OfflinePhase Phase { get; init; }
    public DateTimeOffset? UnreachableSince { get; init; }
    public DateTimeOffset? ReachableSince { get; init; }
    /// <summary>The step whose code is currently the account's password.</summary>
    public long? PasswordStep { get; init; }
}

public abstract record OfflineAction
{
    /// <summary>Set the password and enable the account.</summary>
    public sealed record Enable(string Password) : OfflineAction;

    public sealed record SetPassword(string Password) : OfflineAction;

    /// <summary>Set a random password and disable the account.</summary>
    public sealed record Disable : OfflineAction;
}

public sealed record OfflineSettings(
    byte[] Secret, int StepSeconds, int Digits, string Prefix, TimeSpan EnterAfter, TimeSpan LeaveAfter)
{
    /// <summary>Null when the config has no usable offline section.</summary>
    public static OfflineSettings? From(OfflineConfig? c)
    {
        if (c is null) return null;
        try
        {
            return new OfflineSettings(OfflineCode.DecodeSecret(c.Secret), c.StepSeconds, c.Digits, c.Prefix,
                TimeSpan.FromSeconds(c.EnterAfterSeconds), TimeSpan.FromSeconds(c.LeaveAfterSeconds));
        }
        catch (FormatException)
        {
            return null;
        }
    }

    public string CodeFor(long step) => OfflineCode.ForStep(Secret, step, Digits, Prefix);
}

/// <summary>
/// Decides when the shared offline account is enabled and what its password is (ADR 0005).
/// Pure: the agent loop feeds it the time, DC reachability and whether someone is signed in to
/// the offline account, and carries out the actions it returns.
/// </summary>
public static class OfflineMode
{
    public static (OfflineState State, IReadOnlyList<OfflineAction> Actions) Decide(
        OfflineState s, OfflineSettings? settings, DateTimeOffset now, bool dcReachable, bool offlineSessionActive)
    {
        var actions = new List<OfflineAction>();
        s = dcReachable
            ? s with { ReachableSince = s.ReachableSince ?? now, UnreachableSince = null }
            : s with { UnreachableSince = s.UnreachableSince ?? now, ReachableSince = null };

        if (settings is null)
        {
            // No secret, so no codes. Never end a lesson in progress: wait for the logoff.
            if (offlineSessionActive) return (s with { Started = true }, actions);
            if (!s.Started || s.Phase == OfflinePhase.Offline) actions.Add(new OfflineAction.Disable());
            return (s with { Started = true, Phase = OfflinePhase.Online, PasswordStep = null }, actions);
        }

        if (!s.Started)
        {
            // After a restart: adopt a session already in progress, otherwise make sure the account is off.
            s = s with { Started = true, Phase = offlineSessionActive ? OfflinePhase.Offline : OfflinePhase.Online };
            if (!offlineSessionActive) actions.Add(new OfflineAction.Disable());
        }

        if (s.Phase == OfflinePhase.Online)
        {
            if (!dcReachable && now - s.UnreachableSince >= settings.EnterAfter)
            {
                var step = OfflineCode.StepOf(now, settings.StepSeconds);
                actions.Add(new OfflineAction.Enable(settings.CodeFor(step)));
                return (s with { Phase = OfflinePhase.Offline, PasswordStep = step }, actions);
            }
            return (s, actions);
        }

        if (dcReachable && now - s.ReachableSince >= settings.LeaveAfter && !offlineSessionActive)
        {
            actions.Add(new OfflineAction.Disable());
            return (s with { Phase = OfflinePhase.Online, PasswordStep = null }, actions);
        }

        var current = OfflineCode.StepOf(now, settings.StepSeconds);
        if (current != s.PasswordStep)
        {
            var code = settings.CodeFor(current);
            actions.Add(s.PasswordStep is null ? new OfflineAction.Enable(code) : new OfflineAction.SetPassword(code));
            s = s with { PasswordStep = current };
        }
        return (s, actions);
    }
}
