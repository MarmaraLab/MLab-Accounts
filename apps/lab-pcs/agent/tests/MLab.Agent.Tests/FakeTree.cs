using MLab.Agent.Core;

namespace MLab.Agent.Tests;

/// <summary>A small in-memory file system with owners, access lists and links.</summary>
sealed class FakeTree : IFileTree
{
    public sealed class Node
    {
        public required string Path;
        public bool IsDirectory, IsLink, InUse;
        public string? Owner;
        /// <summary>Who owns it by the time it's deleted: a student swapped it after the look.</summary>
        public string? SwappedTo;
        public IReadOnlyList<AceInfo> Acl = [];
        public bool Unreadable;
    }

    readonly Dictionary<string, Node> _nodes = new(StringComparer.OrdinalIgnoreCase);
    public readonly List<string> Listed = [];
    public readonly List<string> Deleted = [];

    public const string System = "S-1-5-18";
    public const string Admins = "S-1-5-32-544";

    /// <summary>What a student can add things to, like C:\ProgramData's subfolders.</summary>
    public static readonly IReadOnlyList<AceInfo> Writable =
        [new(System, true, 0x1F01FF, AceInheritance.ObjectInherit | AceInheritance.ContainerInherit, false),
         new("S-1-5-32-545", true, 0x2 | 0x4 | 0x10 | 0x100, AceInheritance.ContainerInherit, false)];

    /// <summary>What a student can only read, like C:\Program Files.</summary>
    public static readonly IReadOnlyList<AceInfo> ReadOnly =
        [new(System, true, 0x1F01FF, AceInheritance.ObjectInherit | AceInheritance.ContainerInherit, false),
         new("S-1-5-32-545", true, 0x1200A9, AceInheritance.ObjectInherit | AceInheritance.ContainerInherit, false)];

    public FakeTree Dir(string path, IReadOnlyList<AceInfo>? acl = null, string owner = System)
    {
        _nodes[path] = new Node { Path = path, IsDirectory = true, Acl = acl ?? ReadOnly, Owner = owner };
        return this;
    }

    public FakeTree File(string path, string owner = System, bool inUse = false)
    {
        _nodes[path] = new Node { Path = path, Owner = owner, InUse = inUse };
        return this;
    }

    /// <summary>A junction or symbolic link; what it points to is never this tree's business.</summary>
    public FakeTree Link(string path, string owner, bool toDirectory = true)
    {
        _nodes[path] = new Node { Path = path, IsDirectory = toDirectory, IsLink = true, Owner = owner };
        return this;
    }

    public Node this[string path] => _nodes[path];
    public bool Exists(string path) => _nodes.ContainsKey(path);

    static string? Parent(string path)
    {
        var i = path.TrimEnd('\\').LastIndexOf('\\');
        if (i < 0) return null;
        return i == 2 ? path[..3] : path[..i];
    }

    public IEnumerable<FsEntry> Children(string directory)
    {
        var dir = _nodes[directory];
        if (dir.Unreadable) throw new UnauthorizedAccessException(directory);
        if (dir.IsLink) throw new InvalidOperationException("followed a link: " + directory);
        Listed.Add(directory);
        return _nodes.Values
            .Where(n => string.Equals(Parent(n.Path), directory.Length > 3 ? directory.TrimEnd('\\') : directory, StringComparison.OrdinalIgnoreCase))
            .OrderBy(n => n.Path, StringComparer.Ordinal)
            .Select(n => new FsEntry(n.Path, n.IsDirectory, n.IsLink))
            .ToList();
    }

    public IReadOnlyList<AceInfo> Acl(string directory)
    {
        var n = _nodes[directory];
        if (n.Unreadable) throw new UnauthorizedAccessException(directory);
        return n.Acl;
    }

    public string? Owner(string path) => _nodes[path].Owner;

    public void Delete(FsEntry entry, string owner)
    {
        var n = _nodes[entry.Path];
        if (n.InUse) throw new IOException("in use: " + entry.Path);
        if (!string.Equals(n.SwappedTo ?? n.Owner, owner, StringComparison.OrdinalIgnoreCase)) throw new IOException("owner changed: " + entry.Path);
        Deleted.Add(entry.Path);
        var prefix = entry.Path + "\\";
        foreach (var key in _nodes.Keys.Where(k => k.Equals(entry.Path, StringComparison.OrdinalIgnoreCase)
                     || (!n.IsLink && k.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))).ToList())
            _nodes.Remove(key);
    }
}
