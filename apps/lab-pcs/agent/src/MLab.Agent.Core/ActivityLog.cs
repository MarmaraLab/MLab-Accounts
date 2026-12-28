using System.Net;
using System.Text.RegularExpressions;

namespace MLab.Agent.Core;

/// <summary>
/// The activity log (ADR 0008): sign-ins and sign-outs, apps opened and closed, and sites looked
/// up, each with the user and the time. The agent runs it only for the parts the server switches
/// on. It keeps only what it needs to notice a change, and starts quietly: whoever is signed in
/// and whatever is open when it starts, or is switched on, isn't logged as new.
/// </summary>
public sealed partial class ActivityLog
{
    /// <summary>A site looked up again within this time, from the same session, isn't logged again.</summary>
    public static readonly TimeSpan SiteRepeat = TimeSpan.FromSeconds(30);

    private Dictionary<int, string>? _sessions;                               // session -> DOMAIN\user
    private Dictionary<(int Session, string App), (string User, string Path)>? _apps;
    private Dictionary<int, UserProcess> _processes = [];
    private Dictionary<int, UserProcess> _previous = [];
    private readonly Dictionary<(int Session, string Site), DateTimeOffset> _sites = [];

    /// <summary>Forgets everything, as when the log is switched off.</summary>
    public void Reset()
    {
        (_sessions, _apps) = (null, null);
        (_processes, _previous) = ([], []);
        _sites.Clear();
    }

    public List<ActivityRecord> Step(ActivityConfig cfg, IReadOnlyList<SessionInfo> sessions, IActivitySource source, DateTimeOffset now)
    {
        // Lookups before processes: a program that just started and looked a name up is then
        // already in the process list.
        var lookups = cfg.Web ? source.Lookups() : [];
        var records = new List<ActivityRecord>();
        var current = new Dictionary<int, string>();
        foreach (var s in sessions) current.TryAdd(s.Id, $"{s.Domain}\\{s.User}");

        // In the order things happen: sign-ins, then apps and sites, then sign-outs.
        var signOuts = new List<ActivityRecord>();
        if (cfg.Sessions && _sessions is not null)
        {
            foreach (var (id, user) in current)
                if (!_sessions.TryGetValue(id, out var before) || !Same(before, user))
                    records.Add(ActivityRecord.Create(now, user, "sign-in", user));
            foreach (var (id, user) in _sessions)
                if (!current.TryGetValue(id, out var still) || !Same(still, user))
                    signOuts.Add(ActivityRecord.Create(now, user, "sign-out", user));
        }
        _sessions = current;

        if (cfg.Apps || cfg.Web)
        {
            _previous = _processes;
            _processes = [];
            foreach (var p in source.Processes())
                if (current.TryGetValue(p.SessionId, out var user) && Same(user, p.User) && IsApp(p))
                    _processes.TryAdd(p.Pid, p);
        }
        else (_processes, _previous) = ([], []);

        if (cfg.Apps) TrackApps(current, records, now);
        else _apps = null;

        if (cfg.Web) TrackSites(cfg, current, lookups, records);
        else _sites.Clear();
        records.AddRange(signOuts);
        return records;
    }

    /// <summary>At shutdown: every session signs out and every app closes.</summary>
    public List<ActivityRecord> Shutdown(ActivityConfig cfg, DateTimeOffset now)
    {
        var records = new List<ActivityRecord>();
        if (cfg.Apps && _apps is not null)
            records.AddRange(_apps.Select(a => ActivityRecord.Create(now, a.Value.User, "app-close", a.Key.App, a.Value.Path)));
        if (cfg.Sessions && _sessions is not null)
            records.AddRange(_sessions.Values.Select(user => ActivityRecord.Create(now, user, "sign-out", user)));
        Reset();
        return records;
    }

    void TrackApps(Dictionary<int, string> sessions, List<ActivityRecord> records, DateTimeOffset now)
    {
        // An app is open while any of its processes runs: browsers run dozens. What Windows starts
        // at sign-in, nobody opened.
        var open = new Dictionary<(int Session, string App), (string User, string Path)>();
        foreach (var p in _processes.Values.Where(p => !p.AutoStart).OrderBy(p => p.Pid))
            open.TryAdd((p.SessionId, p.Name), (sessions[p.SessionId], p.Path));
        if (_apps is not null)
        {
            foreach (var (key, (user, path)) in _apps)
                if (!open.ContainsKey(key)) records.Add(ActivityRecord.Create(now, user, "app-close", key.App, path));
            foreach (var (key, (user, path)) in open)
                if (!_apps.ContainsKey(key)) records.Add(ActivityRecord.Create(now, user, "app-open", key.App, path));
        }
        _apps = open;
    }

    void TrackSites(ActivityConfig cfg, Dictionary<int, string> sessions, IReadOnlyList<DnsLookup> lookups, List<ActivityRecord> records)
    {
        foreach (var key in _sites.Keys.Where(k => !sessions.ContainsKey(k.Session)).ToList()) _sites.Remove(key);
        foreach (var lookup in lookups.OrderBy(l => l.Time))
        {
            // Only lookups by an app the user runs: Windows' own background lookups are left out.
            if (!_processes.TryGetValue(lookup.Pid, out var p) && !_previous.TryGetValue(lookup.Pid, out p)) continue;
            if (!sessions.TryGetValue(p.SessionId, out var user)) continue;
            if (SiteOf(lookup.Name, cfg.IgnoreSites) is not { } site) continue;
            var key = (p.SessionId, site);
            if (_sites.TryGetValue(key, out var last) && lookup.Time - last < SiteRepeat) continue;
            _sites[key] = lookup.Time;
            records.Add(ActivityRecord.Create(lookup.Time, user, "web", site, p.Name));
        }
    }

    // --- Which processes are apps --------------------------------------------------------------

    /// <summary>Programs in the Windows folder that are apps a student opens. Everything else there
    /// is Windows itself.</summary>
    static readonly HashSet<string> WindowsApps = new(StringComparer.OrdinalIgnoreCase)
    {
        "notepad.exe", "mspaint.exe", "cmd.exe", "powershell.exe", "powershell_ise.exe", "regedit.exe",
        "taskmgr.exe", "mstsc.exe", "control.exe", "mmc.exe", "write.exe", "charmap.exe", "magnify.exe",
        "osk.exe", "snippingtool.exe", "msinfo32.exe", "wscript.exe", "cscript.exe", "mshta.exe",
    };

    /// <summary>Helpers and background programs that run in the user's session but that nobody opens.</summary>
    static readonly HashSet<string> NotApps = new(StringComparer.OrdinalIgnoreCase)
    {
        "msedgewebview2.exe", "crashpad_handler.exe", "chrome_crashpad_handler.exe", "notification_helper.exe",
        "identity_helper.exe", "onedrive.exe", "onedrivestandaloneupdater.exe", "filecoauth.exe",
        "phoneexperiencehost.exe", "widgets.exe", "widgetservice.exe", "crossdeviceservice.exe",
        "crossdeviceresume.exe", "gamebar.exe", "gamebarftserver.exe", "msteamsupdate.exe",
        "ms-teams_modulehost.exe", "msedge_proxy.exe", "pwahelper.exe", "mlab-agent.exe",
    };

    /// <summary>
    /// Whether a process is a program the user runs, rather than part of Windows or a helper.
    /// What Windows starts at sign-in counts: it isn't logged as opened, but sites looked up from
    /// it are, since Edge's startup boost, for one, keeps Edge running from sign-in.
    /// </summary>
    public static bool IsApp(UserProcess p)
    {
        var file = p.Path.Split('\\', '/')[^1];
        if (NotApps.Contains(file)) return false;
        if (WindowsFolder().IsMatch(p.Path)) return WindowsApps.Contains(file);
        return !OurFolders().IsMatch(p.Path);
    }

    [GeneratedRegex(@"^[A-Za-z]:\\Windows\\", RegexOptions.IgnoreCase)]
    private static partial Regex WindowsFolder();

    /// <summary>Veyon's and our own programs.</summary>
    [GeneratedRegex(@"^[A-Za-z]:\\Program Files( \(x86\))?\\(Veyon|MLab)\\", RegexOptions.IgnoreCase)]
    private static partial Regex OurFolders();

    // --- Which site a lookup is for ------------------------------------------------------------

    /// <summary>Second-level labels under which a country's sites register: <c>com.tr</c>, <c>co.uk</c>.</summary>
    static readonly HashSet<string> SecondLevel = new(StringComparer.Ordinal)
    {
        "com", "net", "org", "gov", "edu", "k12", "co", "ac", "gen", "web", "bel", "av", "pol", "tsk",
        "info", "biz", "name", "tv", "dr", "tel", "mil", "nhs", "sch",
    };

    static readonly string[] LocalSuffixes = [".local", ".arpa", ".lan", ".internal", ".localdomain", ".home"];

    /// <summary>
    /// The site a lookup belongs to, roughly the domain someone registered: <c>www.youtube.com</c>
    /// and <c>i.ytimg.com</c> give <c>youtube.com</c> and <c>ytimg.com</c>, <c>okul.meb.k12.tr</c>
    /// gives itself. Null for local names, addresses and ignored domains.
    /// </summary>
    public static string? SiteOf(string name, IReadOnlyList<string> ignore)
    {
        name = name.Trim().TrimEnd('.').ToLowerInvariant();
        if (name.Length is 0 or > 253 || !name.Contains('.') || IPAddress.TryParse(name, out _)) return null;
        if (LocalSuffixes.Any(s => name.EndsWith(s, StringComparison.Ordinal))) return null;
        var labels = name.Split('.');
        if (labels.Any(l => l.Length == 0)) return null;
        foreach (var domain in ignore)
            if (name == domain || name.EndsWith("." + domain, StringComparison.Ordinal)) return null;

        var keep = 2;
        if (labels.Length >= 3 && labels[^1].Length == 2 && SecondLevel.Contains(labels[^2])) keep = 3;
        if (labels.Length >= 4 && labels[^1] == "tr" && labels[^2] == "k12" && labels[^3] == "meb") keep = 4; // schools
        return string.Join('.', labels[^Math.Min(keep, labels.Length)..]);
    }

    static bool Same(string a, string b) => string.Equals(a, b, StringComparison.OrdinalIgnoreCase);

    /// <summary>
    /// An event channel's access list with reading and clearing left to SYSTEM and Administrators.
    /// Windows lets signed-in users read the DNS client's channel: the next student could read
    /// the last one's lookups. Write rights stay as Windows set them, so lookups are still logged.
    /// </summary>
    public static string ReadableByAdminsOnly(string sddl)
    {
        const int Read = 0x1, Clear = 0x4;
        return Ace().Replace(sddl, m =>
        {
            var sid = m.Groups["sid"].Value;
            if (sid is "SY" or "BA" or "S-1-5-18" or "S-1-5-32-544") return m.Value;
            var text = m.Groups["mask"].Value;
            if (!text.StartsWith("0x", StringComparison.OrdinalIgnoreCase)
                || !int.TryParse(text[2..], System.Globalization.NumberStyles.HexNumber, null, out var mask))
                return ""; // rights in letters: drop the entry rather than guess what they allow
            mask &= ~(Read | Clear);
            return mask == 0 ? "" : $"(A;{m.Groups["flags"].Value};0x{mask:x};;;{sid})";
        });
    }

    [GeneratedRegex(@"\(A;(?<flags>[^;]*);(?<mask>0x[0-9A-Fa-f]+|[A-Z]+);;;(?<sid>[^)]+)\)")]
    private static partial Regex Ace();
}
