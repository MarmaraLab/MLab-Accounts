using Microsoft.Extensions.Logging;

namespace MLab.Agent.Core;

/// <summary>Who may sign in at a general PC (ADR 0029): its administrators, the offline account and the
/// groups the server names. Everyone else, Windows refuses at the sign-in screen.</summary>
public sealed partial class AgentLoop
{
    public const string Administrators = "S-1-5-32-544";
    private SignInConfig? _signInChecked;
    private DateTimeOffset _nextSignIn = DateTimeOffset.MinValue;

    /// <summary>How often it's looked at again, in case something else changed it.</summary>
    public TimeSpan SignInEvery { get; init; } = TimeSpan.FromMinutes(1);

    void RunSignIn(AgentConfig? cfg, DateTimeOffset now)
    {
        if (cfg is null || (now < _nextSignIn && ReferenceEquals(cfg.SignIn, _signInChecked))) return;
        (_signInChecked, _nextSignIn) = (cfg.SignIn, now + SignInEvery);
        if (cfg.SignIn is not { } limit)
        {
            if (_state.SignInBefore is not { } before) return;
            if (!Try(() => p.SignIn.Write(before), "let everyone sign in again", now, "sign-in")) return;
            _state.SignInBefore = null;
            _state.SignInSids.Clear();
            _dirty = true;
            AddEvent(AgentEvent.Create("sign-in-open", now));
            return;
        }

        // Groups of the joined domain only: a local group of the same name must not open the PC.
        var domain = Get<string?>(() => p.Profiles.DomainSid, null, "read the domain SID");
        if (domain is null) return;
        var wanted = new HashSet<string>(StringComparer.OrdinalIgnoreCase) { Administrators };
        var unresolved = new List<string>();
        foreach (var group in limit.Groups)
        {
            // Asked once and kept: a lookup with no DC takes seconds, and a group's SID never changes.
            if (!_state.SignInSids.TryGetValue(group, out var sid) || !InDomain(sid, domain))
            {
                sid = _dcReachable && _dcProbed ? Get(() => p.Profiles.ResolveSid(group), null, $"resolve {group}") : null;
                if (sid is null || !InDomain(sid, domain))
                {
                    unresolved.Add(group);
                    continue;
                }
                _state.SignInSids[group] = sid;
                _dirty = true;
            }
            wanted.Add(sid);
        }
        if (unresolved.Count > 0)
        {
            // All or nothing: a partial list would shut out people who may sign in.
            if (_dcReachable && _dcProbed)
                Report("sign-in", AgentEvent.Create("error", now, ("what", "limit who can sign in"),
                    ("error", "unknown groups: " + string.Join(", ", unresolved))), now);
            _nextSignIn = now + TickInterval;
            return;
        }
        // The classroom code (ADR 0005) opens these PCs too.
        if (cfg.Offline is { } offline && Get(() => p.Account.Sid(offline.Account), null, "read the offline account SID") is { } offlineSid)
            wanted.Add(offlineSid);

        if (Get<IReadOnlyList<string>?>(() => p.SignIn.Read(), null, "read who can sign in") is not { } current) return;
        if (_state.SignInBefore is not null && wanted.SetEquals(current)) return;
        if (_state.SignInBefore is null)
        {
            // Saved first: never change what can't be put back.
            _state.SignInBefore = [.. current];
            if (!Try(() => p.Store.Save(_state), "save state", now))
            {
                _state.SignInBefore = null;
                return;
            }
        }
        if (Try(() => p.SignIn.Write([.. wanted]), "limit who can sign in", now, "sign-in"))
            AddEvent(AgentEvent.Create("sign-in-limited", now, ("groups", string.Join(", ", limit.Groups))));
    }

    static bool InDomain(string sid, string domain) => sid.StartsWith(domain + "-", StringComparison.OrdinalIgnoreCase);
}
