namespace MLab.Agent.Core;

public sealed record ProfileInfo(string Sid, string LocalPath, bool Loaded, bool Special);

/// <param name="Delete">Profiles to delete now.</param>
/// <param name="Busy">Profiles that should go but are still loaded: their user is signed in, or
/// Windows hasn't finished unloading them after a logoff.</param>
public sealed record WipePlan(IReadOnlyList<ProfileInfo> Delete, int Busy);

/// <summary>
/// Chooses which Windows profiles to delete between students (ADR 0006): accounts of the domain
/// the PC is joined to, plus the shared offline account. Errs towards keeping a profile: local
/// accounts, system and Entra ID accounts, and leftovers from another domain or an earlier
/// install are never touched.
/// </summary>
public static class ProfileWipe
{
    /// <param name="domainSid">The joined domain's SID; null if the PC isn't joined, which leaves
    /// only the offline account's profile to delete.</param>
    public static WipePlan Plan(
        IEnumerable<ProfileInfo> profiles, string? domainSid, IReadOnlySet<string> keepSids, string? offlineAccountSid)
    {
        var domainPrefix = domainSid is not null && domainSid.StartsWith("S-1-5-21-", StringComparison.OrdinalIgnoreCase)
            ? domainSid + "-"
            : null;
        var candidates = profiles.Where(p => IsCandidate(p, domainPrefix, keepSids, offlineAccountSid)).ToList();
        return new(candidates.Where(p => !p.Loaded).ToList(), candidates.Count(p => p.Loaded));
    }

    static bool IsCandidate(ProfileInfo p, string? domainPrefix, IReadOnlySet<string> keep, string? offlineSid)
    {
        if (p.Special) return false;
        if (keep.Contains(p.Sid)) return false;
        if (offlineSid is not null && string.Equals(p.Sid, offlineSid, StringComparison.OrdinalIgnoreCase)) return true;
        if (domainPrefix is null || !p.Sid.StartsWith(domainPrefix, StringComparison.OrdinalIgnoreCase)) return false;
        // The domain's built-in Administrator.
        return !p.Sid.EndsWith("-500", StringComparison.Ordinal);
    }
}
