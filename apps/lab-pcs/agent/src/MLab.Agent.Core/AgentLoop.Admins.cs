using Microsoft.Extensions.Logging;

namespace MLab.Agent.Core;

/// <summary>The people the server makes administrators of this PC (ADR 0034). The agent takes out only those it
/// put in: whoever else is in the Administrators group is none of its business.</summary>
public sealed partial class AgentLoop
{
    private AgentConfig? _adminsChecked;
    private DateTimeOffset _nextAdmins = DateTimeOffset.MinValue;
    private IReadOnlyList<string> _adminsNow = [];

    void RunAdmins(AgentConfig? cfg, DateTimeOffset now)
    {
        if (cfg is null || (now < _nextAdmins && ReferenceEquals(cfg, _adminsChecked))) return;
        (_adminsChecked, _nextAdmins) = (cfg, now + SignInEvery);
        if (cfg.Admins.Count == 0 && _state.AdminsAdded.Count == 0)
        {
            _adminsNow = [];
            return;
        }

        // Asked again if someone gets the right back later.
        foreach (var name in _state.AdminSids.Keys.Where(n => !cfg.Admins.Contains(n, StringComparer.OrdinalIgnoreCase)).ToList())
        {
            _state.AdminSids.Remove(name);
            _dirty = true;
        }
        var domain = cfg.Admins.Count == 0 ? null : Get<string?>(() => p.Profiles.DomainSid, null, "read the domain SID");
        var wanted = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);   // SID -> name
        var unresolved = new List<string>();
        foreach (var name in cfg.Admins)
        {
            // The joined domain's accounts only: a local account of the same name mustn't become an administrator.
            if (!_state.AdminSids.TryGetValue(name, out var sid) || domain is null || !InDomain(sid, domain))
            {
                sid = domain is not null && _dcReachable && _dcProbed ? Get(() => p.Profiles.ResolveSid(name), null, $"resolve {name}") : null;
                if (sid is null || !InDomain(sid, domain!))
                {
                    unresolved.Add(name);
                    continue;
                }
                _state.AdminSids[name] = sid;
                _dirty = true;
            }
            wanted[sid] = name;
        }
        if (unresolved.Count > 0)
        {
            if (domain is not null && _dcReachable && _dcProbed)
                Report("admins", AgentEvent.Create("error", now, ("what", "add administrators"),
                    ("error", "unknown accounts: " + string.Join(", ", unresolved))), now);
            _nextAdmins = now + TickInterval;
        }

        if (Get<IReadOnlyList<string>?>(() => p.Admins.Read(), null, "read the administrators") is not { } read) return;
        var members = read.ToHashSet(StringComparer.OrdinalIgnoreCase);
        foreach (var (sid, name) in _state.AdminsAdded.ToList())
        {
            // While the domain can't be read, nobody is taken out for having no SID here.
            if (wanted.ContainsKey(sid) || unresolved.Contains(name, StringComparer.OrdinalIgnoreCase)) continue;
            if (members.Contains(sid))
            {
                if (!Try(() => p.Admins.Remove(sid), $"take {name} out of the administrators", now, "admins")) continue;
                members.Remove(sid);
                AddEvent(AgentEvent.Create("admin-removed", now, ("account", name)));
            }
            _state.AdminsAdded.Remove(sid);
            _dirty = true;
        }
        foreach (var (sid, name) in wanted)
        {
            if (members.Contains(sid)) continue;
            // Saved first: whoever is put in must be taken out again some day.
            _state.AdminsAdded[sid] = name;
            if (!Try(() => p.Store.Save(_state), "save state", now)) return;
            if (!Try(() => p.Admins.Add(sid), $"make {name} an administrator", now, "admins")) continue;
            members.Add(sid);
            AddEvent(AgentEvent.Create("admin-added", now, ("account", name)));
        }
        _adminsNow = [.. wanted.Where(w => members.Contains(w.Key)).Select(w => w.Value)];
    }
}
