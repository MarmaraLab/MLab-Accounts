namespace MLab.Agent.Core;

public sealed record ProfileInfo(string Sid, string LocalPath, bool Loaded, bool Special);

/// <param name="Delete">Profiles to delete now.</param>
/// <param name="Busy">Profiles that should go but are still loaded: their user is signed in, or
/// Windows hasn't finished unloading them after a logoff.</param>
public sealed record WipePlan(IReadOnlyList<ProfileInfo> Delete, int Busy);

/// <summary>
/// Whose things go between students (ADR 0006): accounts of the domain the PC is joined to, plus
/// the shared offline account. Errs towards keeping: local accounts, system and Entra ID accounts,
/// the domain's built-in accounts and groups, the keep list, and accounts of another domain or an
/// earlier install never match.
/// </summary>
public sealed class StudentFilter
{
    readonly string? _domainPrefix;
    readonly IReadOnlySet<string> _keep;
    readonly string? _offlineSid;

    /// <param name="domainSid">The joined domain's SID; null if the PC isn't joined, which leaves
    /// only the offline account.</param>
    public StudentFilter(string? domainSid, IReadOnlySet<string> keepSids, string? offlineAccountSid)
    {
        _domainPrefix = domainSid is not null && domainSid.StartsWith("S-1-5-21-", StringComparison.OrdinalIgnoreCase)
            ? domainSid + "-"
            : null;
        _keep = keepSids;
        _offlineSid = offlineAccountSid;
    }

    public bool Matches(string? sid)
    {
        if (sid is null || _keep.Contains(sid)) return false;
        if (_offlineSid is not null && string.Equals(sid, _offlineSid, StringComparison.OrdinalIgnoreCase)) return true;
        if (_domainPrefix is null || !sid.StartsWith(_domainPrefix, StringComparison.OrdinalIgnoreCase)) return false;
        // A user's SID ends in one RID. Those below 1000 are the domain's built-in accounts and
        // groups: Administrator (500), Guest, Domain Admins, Domain Users, and so on. A file can be
        // owned by a group, so this matters for the shared-folder sweep.
        return uint.TryParse(sid.AsSpan(_domainPrefix.Length), System.Globalization.NumberStyles.None, null, out var rid)
            && rid >= 1000;
    }
}

/// <summary>Chooses which Windows profiles to delete between students (ADR 0006).</summary>
public static class ProfileWipe
{
    public static WipePlan Plan(IEnumerable<ProfileInfo> profiles, StudentFilter students)
    {
        var candidates = profiles.Where(p => !p.Special && students.Matches(p.Sid)).ToList();
        return new(candidates.Where(p => !p.Loaded).ToList(), candidates.Count(p => p.Loaded));
    }
}
