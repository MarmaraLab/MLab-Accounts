namespace MLab.Agent.Core;

[Flags]
public enum AceInheritance
{
    None = 0,
    ObjectInherit = 1,
    ContainerInherit = 2,
    NoPropagate = 4,
    InheritOnly = 8,
}

/// <summary>One entry of a folder's access list, as the agent needs to see it.</summary>
public sealed record AceInfo(string Sid, bool Allow, int Mask, AceInheritance Flags, bool Inherited)
{
    public bool Inheritable => (Flags & (AceInheritance.ObjectInherit | AceInheritance.ContainerInherit)) != 0;
    public bool AppliesHere => (Flags & AceInheritance.InheritOnly) == 0;
}

/// <summary>
/// Places outside the profiles that students can write to, and so use to leave things behind for
/// the next student (ADR 0006). The agent closes the top level of the obvious ones and, at each
/// wipe, deletes whatever students own in every folder they can write to.
/// </summary>
public static class SharedFolders
{
    /// <summary>Add file, add subfolder.</summary>
    public const int CreateRights = 0x2 | 0x4;

    /// <summary>Every right that changes a folder or what's in it: add file and subfolder, write
    /// extended attributes and attributes, delete children, delete, change permissions or owner.</summary>
    public const int WriteRights = CreateRights | 0x10 | 0x40 | 0x100 | 0x10000 | 0x40000 | 0x80000;

    /// <summary>Groups every student's token carries, so rights granted to them are students' rights.</summary>
    public static IReadOnlySet<string> StudentGroups(string? domainSid)
    {
        var groups = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        {
            "S-1-1-0",      // Everyone
            "S-1-2-0",      // Local
            "S-1-2-1",      // Console logon
            "S-1-5-3",      // Batch: a student's own scheduled task
            "S-1-5-4",      // Interactive
            "S-1-5-11",     // Authenticated Users
            "S-1-5-14",     // Remote interactive logon
            "S-1-5-15",     // This Organization
            "S-1-5-32-545", // Users
        };
        if (domainSid is not null && domainSid.StartsWith("S-1-5-21-", StringComparison.OrdinalIgnoreCase))
            groups.Add(domainSid + "-513"); // Domain Users
        return groups;
    }

    /// <summary>Generic rights spelled out as file rights, so they can be taken apart.</summary>
    static int Specific(int mask)
    {
        const int genericRead = unchecked((int)0x80000000), genericWrite = 0x40000000, genericExecute = 0x20000000, genericAll = 0x10000000;
        var m = mask & 0x0FFFFFFF;
        if ((mask & genericAll) != 0) m |= 0x1F01FF;
        if ((mask & genericRead) != 0) m |= 0x120089;
        if ((mask & genericWrite) != 0) m |= 0x120116;
        if ((mask & genericExecute) != 0) m |= 0x1200A0;
        return m;
    }

    /// <summary>Whether a student could add a file or subfolder here.</summary>
    public static bool StudentsCanCreate(IEnumerable<AceInfo> acl, IReadOnlySet<string> studentGroups)
    {
        int allowed = 0, denied = 0;
        foreach (var ace in acl)
        {
            if (!ace.AppliesHere || !studentGroups.Contains(ace.Sid)) continue;
            if (ace.Allow) allowed |= Specific(ace.Mask);
            else denied |= Specific(ace.Mask);
        }
        return (allowed & ~denied & CreateRights) != 0;
    }

    /// <summary>
    /// The folder's access list with students' write rights taken off the folder itself, or null
    /// if there's nothing to take. What subfolders inherit stays exactly as it was: an entry they
    /// inherit is kept for them as inherit-only, so nothing below has to change and no installed
    /// software loses access. Entries inherited from above are left alone.
    /// </summary>
    public static IReadOnlyList<AceInfo>? CloseTopLevel(IReadOnlyList<AceInfo> acl, IReadOnlySet<string> studentGroups)
    {
        var result = new List<AceInfo>(acl.Count + 2);
        var changed = false;
        foreach (var ace in acl)
        {
            var mask = Specific(ace.Mask);
            if (ace.Inherited || !ace.Allow || !ace.AppliesHere || !studentGroups.Contains(ace.Sid) || (mask & WriteRights) == 0)
            {
                result.Add(ace);
                continue;
            }
            changed = true;
            var rest = mask & ~WriteRights;
            if (ace.Inheritable)
            {
                result.Add(ace with { Flags = ace.Flags | AceInheritance.InheritOnly });
                if (rest != 0) result.Add(ace with { Mask = rest, Flags = AceInheritance.None });
            }
            else if (rest != 0)
            {
                result.Add(ace with { Mask = rest });
            }
        }
        return changed ? result : null;
    }

    /// <summary>Whether <paramref name="path"/> is one of <paramref name="folders"/> or inside one.
    /// Windows paths, compared without case.</summary>
    public static bool IsAtOrUnder(string path, IEnumerable<string> folders)
    {
        var p = Trim(path);
        foreach (var f in folders)
        {
            var t = Trim(f);
            if (p.Equals(t, StringComparison.OrdinalIgnoreCase)) return true;
            var prefix = t.EndsWith('\\') ? t : t + "\\";
            if (p.StartsWith(prefix, StringComparison.OrdinalIgnoreCase)) return true;
        }
        return false;
    }

    public static bool SamePath(string a, string b) => Trim(a).Equals(Trim(b), StringComparison.OrdinalIgnoreCase);

    static string Trim(string path) => path.Length > 3 ? path.TrimEnd('\\') : path;
}

public sealed record FsEntry(string Path, bool IsDirectory, bool IsLink);

/// <summary>The file system, as the shared-folder sweep sees it.</summary>
public interface IFileTree
{
    IEnumerable<FsEntry> Children(string directory);

    IReadOnlyList<AceInfo> Acl(string directory);

    /// <summary>The owner's SID: of a link itself, never of what it points to.</summary>
    string? Owner(string path);

    /// <summary>
    /// Deletes a file, a link (never what it points to), or a folder with everything in it, never
    /// following a link inside. Refuses unless the entry is still owned by <paramref name="owner"/>:
    /// a student could swap it for something else after the sweep looked.
    /// </summary>
    void Delete(FsEntry entry, string owner);
}

public sealed record SweepResult(int Deleted, int Failed, int Folders, int TasksRemoved = 0);

/// <summary>
/// Deletes what students left in places outside their profiles. Walks every folder; where students
/// can add things, whatever a student owns goes (Windows makes whoever creates a file its owner).
/// Never follows a link, and never enters <c>skip</c>.
/// </summary>
public static class SharedSweep
{
    /// <param name="roots">Where to start: each fixed drive's root, and the Public profile.</param>
    /// <param name="alwaysCheck">Folders whose contents are checked even where students can't add
    /// things now: the folders the agent closed, which they could before, and the recycle bins.</param>
    /// <param name="skip">Folders never entered: profiles, stores Windows services manage, keep paths.</param>
    public static SweepResult Run(IFileTree fs, IEnumerable<string> roots, IReadOnlyCollection<string> alwaysCheck,
        IReadOnlyCollection<string> skip, IReadOnlySet<string> studentGroups, Func<string?, bool> isStudent,
        CancellationToken ct)
    {
        int deleted = 0, failed = 0, folders = 0;
        var rootList = roots.ToList();
        // A root inside a skipped folder, such as the Public profile inside C:\Users, is walked.
        bool Skipped(string path) => skip.Any(s => SharedFolders.IsAtOrUnder(path, [s])
            && !rootList.Any(r => SharedFolders.IsAtOrUnder(r, [s]) && !SharedFolders.SamePath(r, s) && SharedFolders.IsAtOrUnder(path, [r])));
        var pending = new Stack<string>(Enumerable.Reverse(rootList));
        while (pending.Count > 0)
        {
            ct.ThrowIfCancellationRequested();
            var dir = pending.Pop();
            folders++;
            bool check;
            try
            {
                check = alwaysCheck.Any(a => SharedFolders.SamePath(a, dir))
                    || SharedFolders.StudentsCanCreate(fs.Acl(dir), studentGroups);
            }
            catch (Exception)
            {
                check = false; // unreadable: not a place students use
            }
            List<FsEntry> children;
            try
            {
                children = fs.Children(dir).ToList();
            }
            catch (Exception)
            {
                continue;
            }
            foreach (var child in children)
            {
                if (Skipped(child.Path)) continue;
                if (check && StudentOwner(fs, child.Path, isStudent) is { } owner)
                {
                    try
                    {
                        fs.Delete(child, owner);
                        deleted++;
                    }
                    catch (Exception)
                    {
                        failed++; // in use, most likely: the next wipe tries again
                    }
                    continue;
                }
                if (child.IsDirectory && !child.IsLink) pending.Push(child.Path);
            }
        }
        return new(deleted, failed, folders);
    }

    static string? StudentOwner(IFileTree fs, string path, Func<string?, bool> isStudent)
    {
        try
        {
            return fs.Owner(path) is { } owner && isStudent(owner) ? owner : null;
        }
        catch (Exception)
        {
            return null;
        }
    }
}

/// <param name="Path">The task's full path, such as <c>\Folder\Name</c>.</param>
/// <param name="UserSid">The SID the task runs as; null for a group or if it can't be resolved.</param>
public sealed record ScheduledTaskInfo(string Path, string? UserSid);
