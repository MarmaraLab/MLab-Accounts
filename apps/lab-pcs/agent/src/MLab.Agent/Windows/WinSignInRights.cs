using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Security.Principal;
using MLab.Agent.Core;

namespace MLab.Agent.Windows;

/// <summary>The "Allow log on locally" right (SeInteractiveLogonRight), through the local security policy (ADR 0029).</summary>
internal sealed class WinSignInRights : ISignInRights
{
    const string Right = "SeInteractiveLogonRight";
    const uint ViewLocalInformation = 0x1, CreateAccount = 0x10, LookupNames = 0x800;
    const uint StatusNoMoreEntries = 0x8000001A, StatusObjectNameNotFound = 0xC0000034;

    public IReadOnlyList<string> Read() => WithPolicy(ViewLocalInformation | LookupNames, Holders);

    public void Write(IReadOnlyList<string> sids)
    {
        if (!sids.Contains(AgentLoop.Administrators, StringComparer.OrdinalIgnoreCase))
            throw new ArgumentException("the administrators must stay able to sign in");
        WithPolicy(ViewLocalInformation | LookupNames | CreateAccount, policy =>
        {
            var now = Holders(policy);
            // Added before anything is taken away: a failure halfway shuts nobody out.
            foreach (var sid in sids.Except(now, StringComparer.OrdinalIgnoreCase)) Change(policy, sid, add: true);
            foreach (var sid in now.Except(sids, StringComparer.OrdinalIgnoreCase)) Change(policy, sid, add: false);
            return true;
        });
    }

    static List<string> Holders(IntPtr policy)
    {
        var right = new UnicodeString(Right);
        try
        {
            var status = LsaEnumerateAccountsWithUserRight(policy, ref right, out var buffer, out var count);
            if (status is StatusNoMoreEntries or StatusObjectNameNotFound) return [];
            Check(status);
            try
            {
                return Enumerable.Range(0, count)
                    .Select(i => new SecurityIdentifier(Marshal.ReadIntPtr(buffer, i * IntPtr.Size)).Value).ToList();
            }
            finally
            {
                LsaFreeMemory(buffer);
            }
        }
        finally
        {
            right.Free();
        }
    }

    static void Change(IntPtr policy, string sid, bool add)
    {
        var id = new SecurityIdentifier(sid);
        var bytes = new byte[id.BinaryLength];
        id.GetBinaryForm(bytes, 0);
        UnicodeString[] rights = [new(Right)];
        try
        {
            Check(add ? LsaAddAccountRights(policy, bytes, rights, 1) : LsaRemoveAccountRights(policy, bytes, false, rights, 1));
        }
        finally
        {
            rights[0].Free();
        }
    }

    static T WithPolicy<T>(uint access, Func<IntPtr, T> use)
    {
        var attributes = new ObjectAttributes { Length = Marshal.SizeOf<ObjectAttributes>() };
        Check(LsaOpenPolicy(IntPtr.Zero, ref attributes, access, out var policy));
        try
        {
            return use(policy);
        }
        finally
        {
            LsaClose(policy);
        }
    }

    static void Check(uint status)
    {
        if (status != 0) throw new Win32Exception(LsaNtStatusToWinError(status));
    }

    [StructLayout(LayoutKind.Sequential)]
    struct ObjectAttributes
    {
        public int Length;
        public IntPtr RootDirectory, ObjectName;
        public uint Attributes;
        public IntPtr SecurityDescriptor, SecurityQualityOfService;
    }

    /// <summary>LSA_UNICODE_STRING: lengths in bytes, without and with the closing null.</summary>
    [StructLayout(LayoutKind.Sequential)]
    struct UnicodeString(string text)
    {
        public ushort Length = (ushort)(text.Length * 2);
        public ushort MaximumLength = (ushort)(text.Length * 2 + 2);
        public IntPtr Buffer = Marshal.StringToHGlobalUni(text);
        public void Free() => Marshal.FreeHGlobal(Buffer);
    }

    [DllImport("advapi32.dll")]
    static extern uint LsaOpenPolicy(IntPtr systemName, ref ObjectAttributes attributes, uint access, out IntPtr policy);

    [DllImport("advapi32.dll")]
    static extern uint LsaEnumerateAccountsWithUserRight(IntPtr policy, ref UnicodeString right, out IntPtr buffer, out int count);

    [DllImport("advapi32.dll")]
    static extern uint LsaAddAccountRights(IntPtr policy, byte[] sid, UnicodeString[] rights, int count);

    [DllImport("advapi32.dll")]
    static extern uint LsaRemoveAccountRights(IntPtr policy, byte[] sid, [MarshalAs(UnmanagedType.U1)] bool allRights, UnicodeString[] rights, int count);

    [DllImport("advapi32.dll")]
    static extern uint LsaFreeMemory(IntPtr buffer);

    [DllImport("advapi32.dll")]
    static extern uint LsaClose(IntPtr policy);

    [DllImport("advapi32.dll")]
    static extern int LsaNtStatusToWinError(uint status);
}
