namespace MLab.Agent.Core;

public sealed record ProfileInfo(string Sid, string LocalPath, bool Loaded, bool Special);

/// <param name="Delete">Profiles to delete now.</param>
/// <param name="Busy">Profiles that should go but are still loaded: their user is signed in, or
/// Windows hasn't finished unloading them after a logoff.</param>
public sealed record WipePlan(IReadOnlyList<ProfileInfo> Delete, int Busy);

/// <summary>
/// Chooses which Windows profiles to delete between students (ADR 0006): domain accounts, plus
/// the shared offline account. Errs towards keeping a profile.
/// </summary>
public static class ProfileWipe
{
    public static WipePlan Plan(
        IEnumerable<ProfileInfo> profiles, string machineSid, IReadOnlySet<string> keepSids, string? offlineAccountSid)
    {
        if (!machineSid.StartsWith("S-1-5-21-", StringComparison.OrdinalIgnoreCase)) return new([], 0);
        var candidates = profiles.Where(p => IsCandidate(p, machineSid, keepSids, offlineAccountSid)).ToList();
        return new(candidates.Where(p => !p.Loaded).ToList(), candidates.Count(p => p.Loaded));
    }

    static bool IsCandidate(ProfileInfo p, string machineSid, IReadOnlySet<string> keep, string? offlineSid)
    {
        if (p.Special) return false;
        if (keep.Contains(p.Sid)) return false;
        // System accounts (S-1-5-18/19/20) and Entra ID accounts (S-1-12-...) are never ours to wipe.
        if (!p.Sid.StartsWith("S-1-5-21-", StringComparison.OrdinalIgnoreCase)) return false;
        // The built-in Administrator, local or domain.
        if (p.Sid.EndsWith("-500", StringComparison.Ordinal)) return false;
        if (offlineSid is not null && string.Equals(p.Sid, offlineSid, StringComparison.OrdinalIgnoreCase)) return true;
        // Local accounts share the machine's SID prefix; everything else here is a domain account.
        return !p.Sid.StartsWith(machineSid + "-", StringComparison.OrdinalIgnoreCase);
    }
}
