using System.ComponentModel;
using System.Runtime.InteropServices;
using MLab.Agent.Core;

namespace MLab.Agent.Windows;

/// <summary>A power request held by the agent's process: gone as soon as the agent is. `powercfg /requests` shows it.</summary>
internal sealed class WinPower : IPower
{
    const int SystemRequired = 1; // PowerRequestSystemRequired
    IntPtr _request;

    public bool PluggedIn => GetSystemPowerStatus(out var s) && s.AcLine == 1;

    public void KeepAwake(bool on)
    {
        if (_request == IntPtr.Zero)
        {
            if (!on) return;
            var reason = new ReasonContext { Flags = 1, Reason = "MLab: bilgisayara uzaktan ulaşılabilsin" };
            var request = PowerCreateRequest(ref reason);
            if (request == new IntPtr(-1)) throw new Win32Exception(Marshal.GetLastPInvokeError(), "PowerCreateRequest failed");
            _request = request;
        }
        if (!(on ? PowerSetRequest(_request, SystemRequired) : PowerClearRequest(_request, SystemRequired)))
            throw new Win32Exception(Marshal.GetLastPInvokeError(), "changing the power request failed");
    }

    [StructLayout(LayoutKind.Sequential)]
    struct PowerStatus
    {
        public byte AcLine, BatteryFlag, BatteryPercent, SystemStatus;
        public int BatteryLifeTime, BatteryFullLifeTime;
    }

    // REASON_CONTEXT with a simple string; the union's other half is larger, hence the padding.
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct ReasonContext
    {
        public uint Version, Flags;
        [MarshalAs(UnmanagedType.LPWStr)] public string Reason;
        public IntPtr Unused1, Unused2;
    }

    [DllImport("kernel32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    static extern bool GetSystemPowerStatus(out PowerStatus status);

    [DllImport("kernel32.dll", SetLastError = true)]
    static extern IntPtr PowerCreateRequest(ref ReasonContext reason);

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    static extern bool PowerSetRequest(IntPtr request, int type);

    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    static extern bool PowerClearRequest(IntPtr request, int type);
}
