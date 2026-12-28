using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Security.Principal;
using MLab.Agent.Core;

namespace MLab.Agent.Windows;

/// <summary>The local Administrators group, by SID (ADR 0034): its name depends on Windows' language, and members
/// whose domain can't be reached have no name.</summary>
internal sealed class WinLocalAdmins : ILocalAdmins
{
    const int MaxPreferredLength = -1, AlreadyMember = 1378, NotMember = 1377;

    static string Group =>
        new SecurityIdentifier(AgentLoop.Administrators).Translate(typeof(NTAccount)).Value.Split('\\')[^1];

    public IReadOnlyList<string> Read()
    {
        Check(NetLocalGroupGetMembers(null, Group, 0, out var buffer, MaxPreferredLength, out var count, out _, IntPtr.Zero));
        try
        {
            // LOCALGROUP_MEMBERS_INFO_0: a pointer to a SID each.
            return Enumerable.Range(0, count)
                .Select(i => new SecurityIdentifier(Marshal.ReadIntPtr(buffer, i * IntPtr.Size)).Value).ToList();
        }
        finally
        {
            NetApiBufferFree(buffer);
        }
    }

    public void Add(string sid) => Change(sid, NetLocalGroupAddMembers, AlreadyMember);

    public void Remove(string sid) => Change(sid, NetLocalGroupDelMembers, NotMember);

    delegate int Call(string? server, string group, int level, ref IntPtr sid, int count);

    static void Change(string sid, Call call, int alreadySo)
    {
        var id = new SecurityIdentifier(sid);
        var bytes = new byte[id.BinaryLength];
        id.GetBinaryForm(bytes, 0);
        var pointer = Marshal.AllocHGlobal(bytes.Length);
        try
        {
            Marshal.Copy(bytes, 0, pointer, bytes.Length);
            var member = pointer;
            var status = call(null, Group, 0, ref member, 1);
            if (status != alreadySo) Check(status);
        }
        finally
        {
            Marshal.FreeHGlobal(pointer);
        }
    }

    static void Check(int status)
    {
        if (status != 0) throw new Win32Exception(status);
    }

    [DllImport("netapi32.dll", CharSet = CharSet.Unicode)]
    static extern int NetLocalGroupGetMembers(string? server, string group, int level, out IntPtr buffer, int max, out int read, out int total, IntPtr resume);

    [DllImport("netapi32.dll", CharSet = CharSet.Unicode)]
    static extern int NetLocalGroupAddMembers(string? server, string group, int level, ref IntPtr sid, int count);

    [DllImport("netapi32.dll", CharSet = CharSet.Unicode)]
    static extern int NetLocalGroupDelMembers(string? server, string group, int level, ref IntPtr sid, int count);

    [DllImport("netapi32.dll")]
    static extern int NetApiBufferFree(IntPtr buffer);
}
