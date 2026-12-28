using System.ComponentModel;
using System.Runtime.InteropServices;
using Microsoft.Win32;
using Microsoft.Win32.SafeHandles;
using MLab.Agent.Core;

namespace MLab.Agent.Windows;

/// <summary>
/// The wallpaper at a fixed path, which the lab PC GPO's Desktop Wallpaper policy names. Everyone
/// can read it; only SYSTEM and Administrators can change it. For PCs without that policy, the agent names it in
/// the key Windows' own device management uses, which counts for every user and leaves their own choice alone.
/// </summary>
internal sealed class WinWallpaper : IWallpaper
{
    const string DeviceKey = @"SOFTWARE\Microsoft\Windows\CurrentVersion\PersonalizationCSP";
    const string PathValue = "DesktopImagePath", UrlValue = "DesktopImageUrl", StatusValue = "DesktopImageStatus";

    public static string Dir => Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "MLab", "Wallpaper");

    static string Target => Path.Combine(Dir, "wallpaper.jpg");

    public void Install(byte[] jpeg) => Replace(jpeg);

    public void InstallDefault() =>
        Replace(File.ReadAllBytes(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "Web", "Wallpaper", "Windows", "img0.jpg")));

    public void Enforce(bool on)
    {
        using var machine = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64);
        if (on)
        {
            using var key = machine.CreateSubKey(DeviceKey);
            key.SetValue(PathValue, Target);
            key.SetValue(UrlValue, Target);
            key.SetValue(StatusValue, 1, RegistryValueKind.DWord);
            return;
        }
        using var there = machine.OpenSubKey(DeviceKey, writable: true);
        if (there is null || !IsOurs(there)) return;
        foreach (var name in new[] { PathValue, UrlValue, StatusValue }) there.DeleteValue(name, throwOnMissingValue: false);
    }

    static bool IsOurs(RegistryKey key) => string.Equals(key.GetValue(PathValue) as string, Target, StringComparison.OrdinalIgnoreCase);

    static void Replace(byte[] image)
    {
        EnsureDir();
        // Written next to it and moved over it, so a sign-in never reads half a file. Both inherit
        // the folder's permissions.
        var temp = Target + ".new";
        File.WriteAllBytes(temp, image);
        File.Move(temp, Target, overwrite: true);
    }

    static void EnsureDir() => ProtectedFolder.Ensure(Dir, usersRead: true);

    // --- In a signed-in session ---------------------------------------------------------------

    /// <summary>Windows looks at the setting at sign-in, and otherwise only when a program in the session asks: so the
    /// agent runs itself there, as the user, for a moment.</summary>
    public void Show(int session, bool giveBack)
    {
        if (!WTSQueryUserToken(session, out var token)) throw new Win32Exception();
        using (token)
        {
            if (!CreateEnvironmentBlock(out var environment, token, false)) throw new Win32Exception();
            try
            {
                var start = new STARTUPINFO { Size = Marshal.SizeOf<STARTUPINFO>(), Desktop = @"winsta0\default" };
                var command = $"\"{Environment.ProcessPath}\" show-wallpaper{(giveBack ? " --give-back" : "")}";
                if (!CreateProcessAsUser(token, null, command.ToCharArray().Append('\0').ToArray(), IntPtr.Zero, IntPtr.Zero, false,
                        CreateNoWindow | CreateUnicodeEnvironment, environment, null, ref start, out var process))
                    throw new Win32Exception();
                CloseHandle(process.Process);
                CloseHandle(process.Thread);
            }
            finally
            {
                DestroyEnvironmentBlock(environment);
            }
        }
    }

    /// <summary>What <see cref="Show"/> runs: draws the picture that counts for this user again. Nothing is saved in
    /// their profile.</summary>
    public static int ShowHere(bool giveBack)
    {
        using var machine = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, RegistryView.Registry64);
        using var device = machine.OpenSubKey(DeviceKey);
        using var policy = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Policies\System");
        string? picture = null;   // none: the one the setting or the policy names
        if (device?.GetValue(PathValue) is null && policy?.GetValue("Wallpaper") is null)
        {
            if (!giveBack) return 0;
            using var desktop = Registry.CurrentUser.OpenSubKey(@"Control Panel\Desktop");
            picture = desktop?.GetValue("WallPaper") as string ?? "";   // empty: a plain colour
        }
        return SystemParametersInfo(SetDesktopWallpaper, 0, picture, 0) ? 0 : 1;
    }

    const uint SetDesktopWallpaper = 0x0014;
    const uint CreateNoWindow = 0x08000000, CreateUnicodeEnvironment = 0x00000400;

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct STARTUPINFO
    {
        public int Size;
        public string? Reserved;
        public string? Desktop;
        public string? Title;
        public int X, Y, XSize, YSize, XCountChars, YCountChars, FillAttribute, Flags;
        public short ShowWindow, Reserved2Size;
        public IntPtr Reserved2, StdInput, StdOutput, StdError;
    }

    [StructLayout(LayoutKind.Sequential)]
    struct PROCESS_INFORMATION
    {
        public IntPtr Process, Thread;
        public int ProcessId, ThreadId;
    }

    [DllImport("wtsapi32.dll", SetLastError = true)]
    static extern bool WTSQueryUserToken(int session, out SafeAccessTokenHandle token);

    [DllImport("userenv.dll", SetLastError = true)]
    static extern bool CreateEnvironmentBlock(out IntPtr environment, SafeAccessTokenHandle token, bool inherit);

    [DllImport("userenv.dll")]
    static extern bool DestroyEnvironmentBlock(IntPtr environment);

    [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true, EntryPoint = "CreateProcessAsUserW")]
    static extern bool CreateProcessAsUser(SafeAccessTokenHandle token, string? application, char[] command, IntPtr processAttributes,
        IntPtr threadAttributes, bool inherit, uint flags, IntPtr environment, string? directory, ref STARTUPINFO start, out PROCESS_INFORMATION process);

    [DllImport("kernel32.dll")]
    static extern bool CloseHandle(IntPtr handle);

    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true, EntryPoint = "SystemParametersInfoW")]
    static extern bool SystemParametersInfo(uint action, uint parameter, string? value, uint flags);
}
