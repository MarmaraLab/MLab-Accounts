using System.Runtime.InteropServices;
using System.Text;
using Microsoft.Extensions.Logging;
using MLab.Agent.Core;

namespace MLab.Agent.Windows;

/// <summary>
/// Wi-Fi through the native WLAN API, plus netsh for the network filter (ADR 0006). netsh's
/// keywords are the same in every Windows language; its output isn't, so only exit codes are used.
/// </summary>
internal sealed class WinWifi(ILogger log) : IWifi
{
    const int InterfaceInfoSize = 16 + 512 + 4; // GUID, WCHAR[256], state

    public IReadOnlyList<WifiInterface> Interfaces()
    {
        using var h = WlanHandle.Open();
        if (h is null) return []; // no WLAN service: a wired PC
        Native.Check(Native.WlanEnumInterfaces(h.Handle, IntPtr.Zero, out var list), "WlanEnumInterfaces");
        var result = new List<WifiInterface>();
        try
        {
            var count = Marshal.ReadInt32(list);
            for (var i = 0; i < count; i++)
            {
                var item = list + 8 + i * InterfaceInfoSize;
                var id = Marshal.PtrToStructure<Guid>(item);
                var description = Marshal.PtrToStringUni(item + 16) ?? "";
                var connected = Marshal.ReadInt32(item + 16 + 512) == Native.InterfaceStateConnected;
                var (software, hardware) = RadioState(h.Handle, id);
                result.Add(new WifiInterface(id, description, software, hardware, connected, connected ? Ssid(h.Handle, id) : null));
            }
        }
        finally
        {
            Native.WlanFreeMemory(list);
        }
        return result;
    }

    static (bool Software, bool Hardware) RadioState(IntPtr h, Guid id)
    {
        if (Native.WlanQueryInterface(h, ref id, Native.OpcodeRadioState, IntPtr.Zero, out _, out var data, out _) != 0)
            return (true, true);
        try
        {
            bool software = true, hardware = true;
            var phys = Marshal.ReadInt32(data);
            for (var k = 0; k < phys; k++)
            {
                var phy = data + 4 + k * 12;
                software &= Marshal.ReadInt32(phy + 4) != Native.RadioOff;
                hardware &= Marshal.ReadInt32(phy + 8) != Native.RadioOff;
            }
            return (software, hardware);
        }
        finally
        {
            Native.WlanFreeMemory(data);
        }
    }

    static string? Ssid(IntPtr h, Guid id)
    {
        if (Native.WlanQueryInterface(h, ref id, Native.OpcodeCurrentConnection, IntPtr.Zero, out _, out var data, out _) != 0)
            return null;
        try
        {
            // WLAN_CONNECTION_ATTRIBUTES: state, mode, WCHAR[256] profile name, then DOT11_SSID.
            var ssid = data + 4 + 4 + 512;
            var length = Math.Clamp(Marshal.ReadInt32(ssid), 0, 32);
            var bytes = new byte[length];
            Marshal.Copy(ssid + 4, bytes, 0, length);
            return Encoding.UTF8.GetString(bytes);
        }
        finally
        {
            Native.WlanFreeMemory(data);
        }
    }

    public void SetProfile(string profileXml)
    {
        using var h = WlanHandle.Open() ?? throw new InvalidOperationException("the WLAN service isn't running");
        foreach (var i in Interfaces())
        {
            var id = i.Id;
            // Flags 0: an all-user profile, which connects before anyone signs in.
            var rc = Native.WlanSetProfile(h.Handle, ref id, 0, profileXml, null, true, IntPtr.Zero, out var reason);
            Native.Check(rc, $"WlanSetProfile on {i.Description} (reason {reason})");
        }
    }

    public void SetFilters(IReadOnlyList<string> allowed, IReadOnlyList<string>? previous)
    {
        foreach (var stale in previous?.Except(allowed) ?? [])
            Netsh($"wlan delete filter permission=allow ssid=\"{stale}\" networktype=infrastructure", required: false);
        foreach (var ssid in allowed.Except(previous ?? []))
        {
            // Normally new; if the state file was lost it may exist, so replace it.
            if (!Netsh($"wlan add filter permission=allow ssid=\"{ssid}\" networktype=infrastructure", required: false))
            {
                Netsh($"wlan delete filter permission=allow ssid=\"{ssid}\" networktype=infrastructure", required: false);
                Netsh($"wlan add filter permission=allow ssid=\"{ssid}\" networktype=infrastructure", required: true);
            }
        }
        if (previous is not null) return; // the deny-all filters are already in place
        foreach (var type in new[] { "infrastructure", "adhoc" })
        {
            Netsh($"wlan delete filter permission=denyall networktype={type}", required: false);
            Netsh($"wlan add filter permission=denyall networktype={type}", required: true);
        }
    }

    public void ClearFilters(IReadOnlyList<string> previous)
    {
        // Lift the deny-all first, so a failure half-way leaves the PC with more networks, not fewer.
        foreach (var type in new[] { "infrastructure", "adhoc" })
            Netsh($"wlan delete filter permission=denyall networktype={type}", required: false);
        foreach (var ssid in previous)
            Netsh($"wlan delete filter permission=allow ssid=\"{ssid}\" networktype=infrastructure", required: false);
    }

    public void RadioOn(Guid iface)
    {
        using var h = WlanHandle.Open() ?? throw new InvalidOperationException("the WLAN service isn't running");
        if (Native.WlanQueryInterface(h.Handle, ref iface, Native.OpcodeRadioState, IntPtr.Zero, out _, out var data, out _) != 0)
            throw new InvalidOperationException("can't read the radio state");
        int[] phys;
        try
        {
            phys = Enumerable.Range(0, Marshal.ReadInt32(data)).Select(k => Marshal.ReadInt32(data + 4 + k * 12)).ToArray();
        }
        finally
        {
            Native.WlanFreeMemory(data);
        }
        foreach (var phy in phys)
        {
            var state = new Native.WLAN_PHY_RADIO_STATE { PhyIndex = phy, SoftwareRadioState = Native.RadioOn, HardwareRadioState = Native.RadioOn };
            Native.Check(Native.WlanSetInterface(h.Handle, ref iface, Native.OpcodeRadioState,
                Marshal.SizeOf<Native.WLAN_PHY_RADIO_STATE>(), ref state, IntPtr.Zero), "WlanSetInterface(radio on)");
        }
    }

    public void Connect(Guid iface, string profile)
    {
        using var h = WlanHandle.Open() ?? throw new InvalidOperationException("the WLAN service isn't running");
        var parameters = new Native.WLAN_CONNECTION_PARAMETERS { ConnectionMode = 0, Profile = profile, BssType = 1 };
        Native.Check(Native.WlanConnect(h.Handle, ref iface, ref parameters, IntPtr.Zero), "WlanConnect");
    }

    bool Netsh(string arguments, bool required)
    {
        var (code, output) = Processes.Run(Path.Combine(Environment.SystemDirectory, "netsh.exe"), arguments);
        if (code == 0) return true;
        if (required) throw new InvalidOperationException($"netsh {arguments} failed ({code}): {output.Trim()}");
        log.LogDebug("netsh {Arguments} returned {Code}", arguments, code);
        return false;
    }

    sealed class WlanHandle : IDisposable
    {
        public IntPtr Handle { get; private init; }

        public static WlanHandle? Open() =>
            Native.WlanOpenHandle(2, IntPtr.Zero, out _, out var h) == 0 ? new WlanHandle { Handle = h } : null;

        public void Dispose() => Native.WlanCloseHandle(Handle, IntPtr.Zero);
    }
}
