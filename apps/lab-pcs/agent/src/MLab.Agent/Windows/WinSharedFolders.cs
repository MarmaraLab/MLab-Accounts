using System.Collections.Concurrent;
using System.ComponentModel;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using Microsoft.Win32;
using Microsoft.Win32.SafeHandles;
using MLab.Agent.Core;

namespace MLab.Agent.Windows;

/// <summary>The places outside the profiles that students can write to (ADR 0006).</summary>
internal sealed class WinSharedFolders : ISharedFolders
{
    static readonly string Windir = Environment.GetFolderPath(Environment.SpecialFolder.Windows);
    static readonly string ProgramData = Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData);
    static readonly string SystemRoot = Path.GetPathRoot(Windir)!;

    static string ProfileList(string name, string fallback) =>
        Registry.GetValue(@"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList", name, null) is string s
            && !string.IsNullOrWhiteSpace(s) ? Environment.ExpandEnvironmentVariables(s) : fallback;

    static readonly string ProfilesDir = ProfileList("ProfilesDirectory", Path.Combine(SystemRoot, "Users"));
    static readonly string PublicDir = ProfileList("Public", Path.Combine(ProfilesDir, "Public"));

    static IEnumerable<string> FixedDrives() =>
        DriveInfo.GetDrives()
            .Where(d => d.DriveType == DriveType.Fixed && d.IsReady && d.DriveFormat == "NTFS")
            .Select(d => d.RootDirectory.FullName);

    public IReadOnlyList<string> CloseRoots => [SystemRoot, ProgramData, PublicDir];

    public IReadOnlyList<string> SweepRoots => [.. FixedDrives(), PublicDir];

    public IReadOnlyList<string> AlwaysCheck => [.. FixedDrives().Select(d => Path.Combine(d, "$Recycle.Bin"))];

    public IReadOnlyList<string> NeverSweep =>
    [
        ProfilesDir, // the profile wipe's; the Public profile is a root of its own
        Path.Combine(Windir, @"System32\Tasks"), // the Task Scheduler's: tasks go through its API
        Path.Combine(Windir, @"SysWOW64\Tasks"),
        Path.Combine(Windir, "Tasks"),
        Path.Combine(Windir, @"System32\spool\PRINTERS"), // the print spooler's
        Path.Combine(Windir, @"System32\spool\SERVERS"),
        Path.Combine(ProgramData, @"Microsoft\Crypto"), // machine key stores
        // Large, and closed to students: skipped to keep the walk short.
        Path.Combine(Windir, "WinSxS"),
        Path.Combine(Windir, "servicing"),
        Path.Combine(Windir, "Installer"),
        Path.Combine(Windir, @"System32\DriverStore"),
        .. FixedDrives().Select(d => Path.Combine(d, "System Volume Information")),
    ];

    public IFileTree Files { get; } = new WinFileTree();

    public string ReadSddl(string folder) =>
        new DirectoryInfo(folder).GetAccessControl(AccessControlSections.Access).GetSecurityDescriptorSddlForm(AccessControlSections.Access);

    public IReadOnlyList<AceInfo> ReadAcl(string folder) =>
        new RawSecurityDescriptor(ReadSddl(folder)).DiscretionaryAcl is { } acl
            ? [.. acl.Cast<GenericAce>().Select(a => ToInfo(a, folder))]
            : throw new InvalidOperationException($"{folder} has no access list");

    static AceInfo ToInfo(GenericAce ace, string folder)
    {
        if (ace is not CommonAce { IsCallback: false } c || c.AceQualifier is not (AceQualifier.AccessAllowed or AceQualifier.AccessDenied))
            throw new NotSupportedException($"{folder} has an unusual entry in its access list; left as it is");
        var flags = (AceInheritance)((int)c.AceFlags & 0xF);
        return new(c.SecurityIdentifier.Value, c.AceQualifier == AceQualifier.AccessAllowed, c.AccessMask, flags,
            (c.AceFlags & AceFlags.Inherited) != 0);
    }

    public void WriteAcl(string folder, IReadOnlyList<AceInfo> acl)
    {
        var sd = new RawSecurityDescriptor(ReadSddl(folder));
        var raw = new RawAcl(GenericAcl.AclRevision, acl.Count);
        foreach (var a in acl)
        {
            var flags = (AceFlags)(int)a.Flags | (a.Inherited ? AceFlags.Inherited : AceFlags.None);
            raw.InsertAce(raw.Count, new CommonAce(flags, a.Allow ? AceQualifier.AccessAllowed : AceQualifier.AccessDenied,
                a.Mask, new SecurityIdentifier(a.Sid), false, null));
        }
        sd.DiscretionaryAcl = raw;
        SetOwnDacl(folder, sd);
    }

    public void WriteSddl(string folder, string sddl) => SetOwnDacl(folder, new RawSecurityDescriptor(sddl));

    /// <summary>
    /// Sets only this folder's access list. <c>SetFileSecurity</c> doesn't walk the folder's
    /// contents the way <c>SetNamedSecurityInfo</c> does, which on C:\ would rewrite every file on
    /// the drive. That's sound because closing never changes what subfolders inherit.
    /// </summary>
    static void SetOwnDacl(string folder, RawSecurityDescriptor sd)
    {
        // SetFileSecurity keeps the auto-inherited mark (the AI in D:PAI) only when asked to.
        if ((sd.ControlFlags & ControlFlags.DiscretionaryAclAutoInherited) != 0)
            sd.SetFlags(sd.ControlFlags | ControlFlags.DiscretionaryAclAutoInheritRequired);
        var bytes = new byte[sd.BinaryLength];
        sd.GetBinaryForm(bytes, 0);
        if (!SetFileSecurityW(folder, DACL_SECURITY_INFORMATION, bytes)) throw new Win32Exception();
    }

    // --- Scheduled tasks, through the Task Scheduler's COM API ----------------------------

    public IReadOnlyList<ScheduledTaskInfo> Tasks()
    {
        var service = Scheduler();
        try
        {
            var list = new List<ScheduledTaskInfo>();
            Collect(service.GetFolder(@"\"), list);
            return list;
        }
        finally
        {
            Marshal.FinalReleaseComObject(service);
        }
    }

    static dynamic Scheduler()
    {
        var type = Type.GetTypeFromProgID("Schedule.Service", throwOnError: true)!;
        dynamic service = Activator.CreateInstance(type)!;
        service.Connect();
        return service;
    }

    static void Collect(dynamic folder, List<ScheduledTaskInfo> list)
    {
        dynamic tasks = folder.GetTasks(1); // TASK_ENUM_HIDDEN
        int count = tasks.Count;
        for (var i = 1; i <= count; i++)
        {
            dynamic task = tasks[i];
            string path = task.Path;
            string? user = null;
            try
            {
                user = task.Definition.Principal.UserId;
            }
            catch (Exception)
            {
                // A task Windows can't read is no student's.
            }
            list.Add(new(path, ToSid(user)));
        }
        dynamic folders = folder.GetFolders(0);
        int n = folders.Count;
        for (var i = 1; i <= n; i++) Collect(folders[i], list);
    }

    static string? ToSid(string? user)
    {
        if (string.IsNullOrWhiteSpace(user)) return null;
        if (user.StartsWith("S-1-", StringComparison.OrdinalIgnoreCase)) return user;
        try
        {
            return new NTAccount(user).Translate(typeof(SecurityIdentifier)).Value;
        }
        catch (Exception)
        {
            return null; // can't tell whose it is: left alone
        }
    }

    public void DeleteTask(string path)
    {
        var i = path.LastIndexOf('\\');
        var folder = i <= 0 ? @"\" : path[..i];
        var service = Scheduler();
        try
        {
            service.GetFolder(folder).DeleteTask(path[(i + 1)..], 0);
        }
        finally
        {
            Marshal.FinalReleaseComObject(service);
        }
    }

    const int DACL_SECURITY_INFORMATION = 0x4;

    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool SetFileSecurityW(string fileName, int securityInformation, byte[] securityDescriptor);
}

/// <summary>
/// The file system for the sweep. The sweep runs as SYSTEM in folders students can write to, so it
/// never goes by a path a student could redirect while it works:
/// <list type="bullet">
/// <item>A path is opened by its NT device name with <c>OBJ_DONT_REPARSE</c>, which fails if any
/// folder on the way is a link: a junction, symbolic link or mount point.</item>
/// <item>The entry itself is opened with <c>FILE_OPEN_REPARSE_POINT</c>, so a link is opened, not
/// what it points to.</item>
/// <item>A folder being deleted is listed through its handle, and what's inside is opened relative
/// to that handle and deleted through its own.</item>
/// <item>Everything is opened for backup. With the backup and restore privileges, which SYSTEM holds,
/// that gets past any permissions a student set, so no owner or permission is ever changed.</item>
/// </list>
/// </summary>
internal sealed class WinFileTree : IFileTree
{
    public IEnumerable<FsEntry> Children(string directory)
    {
        using var h = Open(directory, FILE_LIST_DIRECTORY);
        if (!IsFolder(h)) throw new IOException($"{directory} isn't a folder any more");
        return [.. List(h).Select(c => new FsEntry(Path.Combine(directory, c.Name), c.IsDirectory, c.IsLink))];
    }

    public IReadOnlyList<AceInfo> Acl(string directory)
    {
        using var h = Open(directory, READ_CONTROL);
        var sddl = SecuritySddl(h, DACL_SECURITY_INFORMATION);
        if (new RawSecurityDescriptor(sddl).DiscretionaryAcl is not { } acl)
            return [new("S-1-1-0", true, 0x1F01FF, AceInheritance.ObjectInherit | AceInheritance.ContainerInherit, false)]; // no list: open to all
        var list = new List<AceInfo>();
        foreach (var ace in acl.OfType<CommonAce>())
        {
            // Conditional allow entries count as allowing; conditional deny entries are left out.
            // Either way errs towards checking a folder, which costs only time.
            var allow = ace.AceQualifier == AceQualifier.AccessAllowed;
            if (!allow && (ace.AceQualifier != AceQualifier.AccessDenied || ace.IsCallback)) continue;
            list.Add(new(ace.SecurityIdentifier.Value, allow, ace.AccessMask, (AceInheritance)((int)ace.AceFlags & 0xF),
                (ace.AceFlags & AceFlags.Inherited) != 0));
        }
        return list;
    }

    /// <summary>The owner of the entry itself: of a link, never of what it points to.</summary>
    public string? Owner(string path)
    {
        using var h = Open(path, READ_CONTROL);
        return OwnerOf(h);
    }

    public void Delete(FsEntry entry, string owner)
    {
        using var h = Open(entry.Path, DeleteAccess(entry.IsDirectory && !entry.IsLink));
        if (!string.Equals(OwnerOf(h), owner, StringComparison.OrdinalIgnoreCase))
            throw new IOException($"{entry.Path} changed hands");
        DeleteTree(h, entry.Path);
    }

    static uint DeleteAccess(bool folder) =>
        DELETE | READ_CONTROL | FILE_WRITE_ATTRIBUTES | (folder ? FILE_LIST_DIRECTORY : 0);

    /// <summary>
    /// Deletes what the handle is open on: a folder (not a link) after everything in it. Uses its
    /// own stack, so that however deep a student nests folders, the service can't run out of stack.
    /// </summary>
    static void DeleteTree(SafeFileHandle root, string path)
    {
        var failures = 0;
        var stack = new Stack<(SafeFileHandle Handle, Queue<Child> Pending)>();
        stack.Push((root, Contents(root)));
        while (stack.Count > 0)
        {
            var (h, pending) = stack.Peek();
            if (pending.TryDequeue(out var child))
            {
                SafeFileHandle? opened = null;
                try
                {
                    opened = OpenIn(h, child.Name, DeleteAccess(child.IsDirectory && !child.IsLink));
                    stack.Push((opened, Contents(opened)));
                }
                catch (Exception)
                {
                    opened?.Dispose();
                    failures++;
                }
                continue;
            }
            stack.Pop();
            try
            {
                MarkDeleted(h);
            }
            catch (Exception)
            {
                failures++;
            }
            finally
            {
                if (h != root) h.Dispose(); // the root goes when the caller closes it
            }
        }
        if (failures > 0) throw new IOException($"{path}: {failures} entries couldn't be deleted");
    }

    /// <summary>What's in a folder; nothing for a file or a link, whatever the listing said.</summary>
    static Queue<Child> Contents(SafeFileHandle h) => IsFolder(h) ? new(List(h)) : new();

    readonly record struct Child(string Name, bool IsDirectory, bool IsLink);

    static List<Child> List(SafeFileHandle folder)
    {
        var list = new List<Child>();
        var buffer = new byte[64 * 1024];
        var infoClass = FileFullDirectoryRestartInfo;
        while (true)
        {
            if (!GetFileInformationByHandleEx(folder, infoClass, buffer, buffer.Length))
            {
                var error = Marshal.GetLastWin32Error();
                if (error == ERROR_NO_MORE_FILES) return list;
                throw new Win32Exception(error);
            }
            infoClass = FileFullDirectoryInfo;
            // FILE_FULL_DIR_INFO: NextEntryOffset at 0, FileAttributes at 56, FileNameLength (bytes) at 60, FileName at 68.
            for (var offset = 0; ; )
            {
                var next = BitConverter.ToInt32(buffer, offset);
                var attributes = (FileAttributes)BitConverter.ToUInt32(buffer, offset + 56);
                var name = Encoding.Unicode.GetString(buffer, offset + 68, BitConverter.ToInt32(buffer, offset + 60));
                if (name is not ("." or ".."))
                    list.Add(new(name, (attributes & FileAttributes.Directory) != 0, (attributes & FileAttributes.ReparsePoint) != 0));
                if (next == 0) break;
                offset += next;
            }
        }
    }

    static FileAttributes Attributes(SafeFileHandle h)
    {
        var info = new byte[40]; // FILE_BASIC_INFO: four times, then FileAttributes at 32
        if (!GetFileInformationByHandleEx(h, FileBasicInfo, info, info.Length)) throw new Win32Exception();
        return (FileAttributes)BitConverter.ToUInt32(info, 32);
    }

    static bool IsFolder(SafeFileHandle h) =>
        (Attributes(h) & (FileAttributes.Directory | FileAttributes.ReparsePoint)) == FileAttributes.Directory;

    /// <summary>Deletes through the handle. POSIX semantics take the name away at once, even if
    /// something else holds the file open; read-only files go too.</summary>
    static void MarkDeleted(SafeFileHandle h)
    {
        var flags = BitConverter.GetBytes(FILE_DISPOSITION_FLAG_DELETE | FILE_DISPOSITION_FLAG_POSIX_SEMANTICS
            | FILE_DISPOSITION_FLAG_IGNORE_READONLY_ATTRIBUTE);
        if (SetFileInformationByHandle(h, FileDispositionInfoEx, flags, flags.Length)) return;
        var error = Marshal.GetLastWin32Error();
        if (error is not (ERROR_INVALID_PARAMETER or ERROR_NOT_SUPPORTED)) throw new Win32Exception(error);
        // A file system without the extended form: clear read-only, then delete the plain way.
        var info = new byte[40];
        if (!GetFileInformationByHandleEx(h, FileBasicInfo, info, info.Length)) throw new Win32Exception();
        var attributes = BitConverter.ToUInt32(info, 32) & ~(uint)FileAttributes.ReadOnly;
        Array.Clear(info, 0, 32); // zero times are left as they are
        BitConverter.GetBytes(attributes == 0 ? (uint)FileAttributes.Normal : attributes).CopyTo(info, 32);
        if (!SetFileInformationByHandle(h, FileBasicInfo, info, info.Length)) throw new Win32Exception();
        var delete = new byte[] { 1, 0, 0, 0 };
        if (!SetFileInformationByHandle(h, FileDispositionInfo, delete, delete.Length)) throw new Win32Exception();
    }

    static string? OwnerOf(SafeFileHandle h)
    {
        var rc = GetSecurityInfo(h, SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION, out var owner, out _, out _, out _, out var sd);
        if (rc != 0) throw new Win32Exception(rc);
        try
        {
            return owner == IntPtr.Zero ? null : new SecurityIdentifier(owner).Value;
        }
        finally
        {
            LocalFree(sd);
        }
    }

    static string SecuritySddl(SafeFileHandle h, int info)
    {
        var rc = GetSecurityInfo(h, SE_FILE_OBJECT, info, out _, out _, out _, out _, out var sd);
        if (rc != 0) throw new Win32Exception(rc);
        try
        {
            if (!ConvertSecurityDescriptorToStringSecurityDescriptorW(sd, 1, info, out var str, out _)) throw new Win32Exception();
            try
            {
                return Marshal.PtrToStringUni(str)!;
            }
            finally
            {
                LocalFree(str);
            }
        }
        finally
        {
            LocalFree(sd);
        }
    }

    // --- Opening without following links -------------------------------------------------

    static readonly ConcurrentDictionary<string, string> Devices = new(StringComparer.OrdinalIgnoreCase);

    /// <summary>C:\Folder as \Device\HarddiskVolume3\Folder, so that no link is involved at all.</summary>
    static string NtPath(string path)
    {
        if (path.Length < 3 || path[1] != ':' || path[2] != '\\' || !char.IsAsciiLetter(path[0]))
            throw new ArgumentException($"not a local path: {path}");
        var device = Devices.GetOrAdd(path[..2], drive =>
        {
            var target = new char[1024];
            return QueryDosDeviceW(drive, target, target.Length) > 0
                ? new string(target).Split('\0')[0]
                : throw new Win32Exception();
        });
        return device + path[2..];
    }

    static SafeFileHandle Open(string path, uint access)
    {
        EnablePrivileges();
        return NtOpen(null, NtPath(path), access, OBJ_CASE_INSENSITIVE | OBJ_DONT_REPARSE);
    }

    /// <summary>Opens an entry of an open folder by its exact name, as the listing gave it.</summary>
    static SafeFileHandle OpenIn(SafeFileHandle folder, string name, uint access) => NtOpen(folder, name, access, 0);

    static SafeFileHandle NtOpen(SafeFileHandle? root, string name, uint access, uint objectAttributes)
    {
        if (name.Length > short.MaxValue) throw new PathTooLongException(name[..100]);
        var text = Marshal.StringToHGlobalUni(name);
        var unicode = Marshal.AllocHGlobal(Marshal.SizeOf<UNICODE_STRING>());
        var rooted = false;
        try
        {
            Marshal.StructureToPtr(new UNICODE_STRING
            {
                Length = (ushort)(name.Length * 2),
                MaximumLength = (ushort)(name.Length * 2 + 2),
                Buffer = text,
            }, unicode, false);
            root?.DangerousAddRef(ref rooted);
            var attributes = new OBJECT_ATTRIBUTES
            {
                Length = Marshal.SizeOf<OBJECT_ATTRIBUTES>(),
                RootDirectory = rooted ? root!.DangerousGetHandle() : IntPtr.Zero,
                ObjectName = unicode,
                Attributes = objectAttributes,
            };
            // Every handle may read attributes: IsFolder needs them, and they don't count for sharing.
            var status = NtCreateFile(out var handle, access | FILE_READ_ATTRIBUTES | SYNCHRONIZE, ref attributes, out _, IntPtr.Zero, 0,
                FILE_SHARE_ALL, FILE_OPEN, FILE_OPEN_REPARSE_POINT | FILE_OPEN_FOR_BACKUP_INTENT | FILE_SYNCHRONOUS_IO_NONALERT,
                IntPtr.Zero, 0);
            if (status < 0)
            {
                handle.Dispose();
                throw new Win32Exception(RtlNtStatusToDosError(status));
            }
            return handle;
        }
        finally
        {
            if (rooted) root!.DangerousRelease();
            Marshal.FreeHGlobal(unicode);
            Marshal.FreeHGlobal(text);
        }
    }

    static bool _privileged;
    static readonly Lock PrivilegeLock = new();

    /// <summary>SYSTEM holds the backup and restore privileges, but they start disabled. Turned on
    /// once, for the life of the process. Without them, only what SYSTEM may open is swept.</summary>
    static void EnablePrivileges()
    {
        using var _ = PrivilegeLock.EnterScope();
        if (_privileged) return;
        _privileged = true;
        using var me = Process.GetCurrentProcess();
        if (!OpenProcessToken(me.Handle, TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY, out var token)) return;
        try
        {
            foreach (var name in new[] { "SeBackupPrivilege", "SeRestorePrivilege" })
            {
                if (!LookupPrivilegeValueW(null, name, out var luid)) continue;
                var tp = new TOKEN_PRIVILEGES { Count = 1, Luid = luid, Attributes = SE_PRIVILEGE_ENABLED };
                AdjustTokenPrivileges(token, false, ref tp, 0, IntPtr.Zero, IntPtr.Zero);
            }
        }
        finally
        {
            CloseHandle(token);
        }
    }

    const uint DELETE = 0x10000, READ_CONTROL = 0x20000, SYNCHRONIZE = 0x100000;
    const uint FILE_LIST_DIRECTORY = 0x1, FILE_READ_ATTRIBUTES = 0x80, FILE_WRITE_ATTRIBUTES = 0x100;
    const uint FILE_SHARE_ALL = 0x1 | 0x2 | 0x4;
    const uint FILE_OPEN = 1;
    const uint FILE_SYNCHRONOUS_IO_NONALERT = 0x20, FILE_OPEN_FOR_BACKUP_INTENT = 0x4000, FILE_OPEN_REPARSE_POINT = 0x200000;
    const uint OBJ_CASE_INSENSITIVE = 0x40, OBJ_DONT_REPARSE = 0x1000;
    const int FileBasicInfo = 0, FileDispositionInfo = 4, FileFullDirectoryInfo = 14, FileFullDirectoryRestartInfo = 15,
        FileDispositionInfoEx = 21;
    const uint FILE_DISPOSITION_FLAG_DELETE = 0x1, FILE_DISPOSITION_FLAG_POSIX_SEMANTICS = 0x2,
        FILE_DISPOSITION_FLAG_IGNORE_READONLY_ATTRIBUTE = 0x10;
    const int ERROR_NOT_SUPPORTED = 50, ERROR_INVALID_PARAMETER = 87, ERROR_NO_MORE_FILES = 18;
    const int SE_FILE_OBJECT = 1, OWNER_SECURITY_INFORMATION = 0x1, DACL_SECURITY_INFORMATION = 0x4;
    const uint TOKEN_ADJUST_PRIVILEGES = 0x20, TOKEN_QUERY = 0x8, SE_PRIVILEGE_ENABLED = 0x2;

    [StructLayout(LayoutKind.Sequential)]
    struct UNICODE_STRING
    {
        public ushort Length, MaximumLength;
        public IntPtr Buffer;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct OBJECT_ATTRIBUTES
    {
        public int Length;
        public IntPtr RootDirectory, ObjectName;
        public uint Attributes;
        public IntPtr SecurityDescriptor, SecurityQualityOfService;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct IO_STATUS_BLOCK
    {
        public IntPtr Status, Information;
    }

    /// <summary>One LUID_AND_ATTRIBUTES; the LUID sits at offset 4, hence Pack = 4.</summary>
    [StructLayout(LayoutKind.Sequential, Pack = 4)]
    struct TOKEN_PRIVILEGES
    {
        public uint Count;
        public long Luid;
        public uint Attributes;
    }

    [DllImport("ntdll.dll")]
    static extern int NtCreateFile(out SafeFileHandle handle, uint access, ref OBJECT_ATTRIBUTES attributes,
        out IO_STATUS_BLOCK status, IntPtr allocationSize, uint fileAttributes, uint share, uint disposition,
        uint options, IntPtr eaBuffer, uint eaLength);

    [DllImport("ntdll.dll")]
    static extern int RtlNtStatusToDosError(int status);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern int QueryDosDeviceW(string device, char[] target, int max);

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool GetFileInformationByHandleEx(SafeFileHandle h, int infoClass, byte[] info, int size);

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern bool SetFileInformationByHandle(SafeFileHandle h, int infoClass, byte[] info, int size);

    [DllImport("advapi32.dll")]
    static extern int GetSecurityInfo(SafeFileHandle handle, int objectType, int securityInfo, out IntPtr owner,
        out IntPtr group, out IntPtr dacl, out IntPtr sacl, out IntPtr securityDescriptor);

    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool ConvertSecurityDescriptorToStringSecurityDescriptorW(IntPtr sd, int revision, int info,
        out IntPtr text, out int length);

    [DllImport("kernel32.dll")]
    static extern IntPtr LocalFree(IntPtr mem);

    [DllImport("advapi32.dll", SetLastError = true)]
    static extern bool OpenProcessToken(IntPtr process, uint access, out IntPtr token);

    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool LookupPrivilegeValueW(string? system, string name, out long luid);

    [DllImport("advapi32.dll", SetLastError = true)]
    static extern bool AdjustTokenPrivileges(IntPtr token, bool disableAll, ref TOKEN_PRIVILEGES state, int length,
        IntPtr previous, IntPtr returnLength);

    [DllImport("kernel32.dll")]
    static extern bool CloseHandle(IntPtr handle);
}
