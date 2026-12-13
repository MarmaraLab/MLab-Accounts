using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Security.Principal;

namespace MLab.Agent.Windows;

/// <summary>The Win32 calls the agent needs: sessions (WTS), DC discovery (netapi32), the joined
/// domain (LSA) and Wi-Fi (wlanapi).</summary>
internal static class Native
{
    // --- LSA ----------------------------------------------------------------------------------

    const uint POLICY_VIEW_LOCAL_INFORMATION = 0x1;
    const int PolicyPrimaryDomainInformation = 3;

    [StructLayout(LayoutKind.Sequential)]
    struct LSA_OBJECT_ATTRIBUTES
    {
        public int Length;
        public IntPtr RootDirectory, ObjectName;
        public uint Attributes;
        public IntPtr SecurityDescriptor, SecurityQualityOfService;
    }

    /// <summary>POLICY_PRIMARY_DOMAIN_INFO: an LSA_UNICODE_STRING name, then the domain SID.</summary>
    [StructLayout(LayoutKind.Sequential)]
    struct POLICY_PRIMARY_DOMAIN_INFO
    {
        public ushort NameLength, NameMaximumLength;
        public IntPtr NameBuffer;
        public IntPtr Sid;
    }

    [DllImport("advapi32.dll")]
    static extern uint LsaOpenPolicy(IntPtr systemName, ref LSA_OBJECT_ATTRIBUTES attributes, uint access, out IntPtr policy);

    [DllImport("advapi32.dll")]
    static extern uint LsaQueryInformationPolicy(IntPtr policy, int infoClass, out IntPtr buffer);

    [DllImport("advapi32.dll")]
    static extern uint LsaFreeMemory(IntPtr buffer);

    [DllImport("advapi32.dll")]
    static extern uint LsaClose(IntPtr policy);

    [DllImport("advapi32.dll")]
    static extern int LsaNtStatusToWinError(uint status);

    /// <summary>The SID of the domain this computer is joined to, or null in a workgroup. A local
    /// query: it needs no DC.</summary>
    public static string? PrimaryDomainSid()
    {
        var attributes = new LSA_OBJECT_ATTRIBUTES { Length = Marshal.SizeOf<LSA_OBJECT_ATTRIBUTES>() };
        var status = LsaOpenPolicy(IntPtr.Zero, ref attributes, POLICY_VIEW_LOCAL_INFORMATION, out var policy);
        if (status != 0) throw new Win32Exception(LsaNtStatusToWinError(status));
        try
        {
            status = LsaQueryInformationPolicy(policy, PolicyPrimaryDomainInformation, out var buffer);
            if (status != 0) throw new Win32Exception(LsaNtStatusToWinError(status));
            try
            {
                var info = Marshal.PtrToStructure<POLICY_PRIMARY_DOMAIN_INFO>(buffer);
                return info.Sid == IntPtr.Zero ? null : new SecurityIdentifier(info.Sid).Value;
            }
            finally
            {
                LsaFreeMemory(buffer);
            }
        }
        finally
        {
            LsaClose(policy);
        }
    }

    // --- WTS ----------------------------------------------------------------------------------

    public const int WTSUserName = 5;
    public const int WTSDomainName = 7;

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct WTS_SESSION_INFO
    {
        public int SessionId;
        [MarshalAs(UnmanagedType.LPWStr)] public string WinStationName;
        public int State;
    }

    [DllImport("wtsapi32.dll", SetLastError = true, EntryPoint = "WTSEnumerateSessionsW")]
    public static extern bool WTSEnumerateSessions(IntPtr server, int reserved, int version, out IntPtr sessions, out int count);

    [DllImport("wtsapi32.dll", SetLastError = true, CharSet = CharSet.Unicode, EntryPoint = "WTSQuerySessionInformationW")]
    public static extern bool WTSQuerySessionInformation(IntPtr server, int sessionId, int infoClass, out IntPtr buffer, out int bytes);

    [DllImport("wtsapi32.dll")]
    public static extern void WTSFreeMemory(IntPtr memory);

    // --- DC discovery -------------------------------------------------------------------------

    public const uint DS_FORCE_REDISCOVERY = 0x1;
    public const uint DS_DIRECTORY_SERVICE_REQUIRED = 0x10;
    public const uint DS_RETURN_DNS_NAME = 0x40000000;

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct DOMAIN_CONTROLLER_INFO
    {
        [MarshalAs(UnmanagedType.LPWStr)] public string DomainControllerName;
        [MarshalAs(UnmanagedType.LPWStr)] public string DomainControllerAddress;
        public uint DomainControllerAddressType;
        public Guid DomainGuid;
        [MarshalAs(UnmanagedType.LPWStr)] public string DomainName;
        [MarshalAs(UnmanagedType.LPWStr)] public string DnsForestName;
        public uint Flags;
        [MarshalAs(UnmanagedType.LPWStr)] public string DcSiteName;
        [MarshalAs(UnmanagedType.LPWStr)] public string ClientSiteName;
    }

    [DllImport("netapi32.dll", CharSet = CharSet.Unicode, EntryPoint = "DsGetDcNameW")]
    public static extern int DsGetDcName(string? computer, string? domain, IntPtr domainGuid, string? site, uint flags, out IntPtr info);

    [DllImport("netapi32.dll")]
    public static extern int NetApiBufferFree(IntPtr buffer);

    // --- WLAN ---------------------------------------------------------------------------------

    public const int OpcodeRadioState = 4;
    public const int OpcodeCurrentConnection = 7;
    public const int InterfaceStateConnected = 1;
    public const int RadioOn = 1;
    public const int RadioOff = 2;
    /// <summary>ERROR_NDIS_DOT11_POWER_STATE_INVALID: the interface's radio is off.</summary>
    public const uint ErrorDot11PowerStateInvalid = 0x80342002;
    public const uint ErrorInvalidState = 5023;

    [StructLayout(LayoutKind.Sequential)]
    public struct WLAN_PHY_RADIO_STATE
    {
        public int PhyIndex;
        public int SoftwareRadioState;
        public int HardwareRadioState;
    }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct WLAN_CONNECTION_PARAMETERS
    {
        public int ConnectionMode; // 0 = by profile
        [MarshalAs(UnmanagedType.LPWStr)] public string Profile;
        public IntPtr Dot11Ssid;
        public IntPtr DesiredBssidList;
        public int BssType; // 1 = infrastructure
        public uint Flags;
    }

    [DllImport("wlanapi.dll")]
    public static extern uint WlanOpenHandle(uint clientVersion, IntPtr reserved, out uint negotiatedVersion, out IntPtr handle);

    [DllImport("wlanapi.dll")]
    public static extern uint WlanCloseHandle(IntPtr handle, IntPtr reserved);

    [DllImport("wlanapi.dll")]
    public static extern uint WlanEnumInterfaces(IntPtr handle, IntPtr reserved, out IntPtr list);

    [DllImport("wlanapi.dll")]
    public static extern uint WlanQueryInterface(IntPtr handle, ref Guid iface, int opcode, IntPtr reserved, out int size, out IntPtr data, out int valueType);

    [DllImport("wlanapi.dll")]
    public static extern uint WlanSetInterface(IntPtr handle, ref Guid iface, int opcode, int size, ref WLAN_PHY_RADIO_STATE data, IntPtr reserved);

    [DllImport("wlanapi.dll", CharSet = CharSet.Unicode)]
    public static extern uint WlanSetProfile(IntPtr handle, ref Guid iface, uint flags, string xml, string? security, bool overwrite, IntPtr reserved, out uint reasonCode);

    [DllImport("wlanapi.dll")]
    public static extern uint WlanConnect(IntPtr handle, ref Guid iface, ref WLAN_CONNECTION_PARAMETERS parameters, IntPtr reserved);

    [DllImport("wlanapi.dll")]
    public static extern void WlanFreeMemory(IntPtr memory);

    public const uint NotificationSourceNone = 0;
    public const uint NotificationSourceAcm = 0x08; // auto-configuration: connects, disconnects, filters
    public const uint NotificationSourceMsm = 0x10; // media-specific: radio state, association

    /// <summary>Receives a WLAN_NOTIFICATION_DATA: source, code, interface GUID, data size, data.</summary>
    [UnmanagedFunctionPointer(CallingConvention.Winapi)]
    public delegate void WlanNotificationCallback(IntPtr data, IntPtr context);

    [DllImport("wlanapi.dll")]
    public static extern uint WlanRegisterNotification(IntPtr handle, uint source, bool ignoreDuplicate,
        WlanNotificationCallback? callback, IntPtr context, IntPtr reserved, out uint previousSource);

    public static void Check(uint rc, string what)
    {
        if (rc != 0) throw new Win32Exception((int)rc, $"{what} failed ({rc})");
    }
}
