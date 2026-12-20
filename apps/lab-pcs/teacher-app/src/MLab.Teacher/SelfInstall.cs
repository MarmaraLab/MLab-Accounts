using System.Runtime.InteropServices;
using Microsoft.Win32;

namespace MLab.Teacher;

/// <summary>
/// <c>mlab-teacher install</c> and <c>uninstall</c>, run as an administrator: the agent runs
/// <c>install</c> on teacher PCs, like any app's silent installer (ADR 0014). Exit codes: 0 done,
/// 740 not an administrator, 1 anything else. No windows: the agent runs it as SYSTEM, where nobody
/// could answer one.
/// </summary>
static class SelfInstall
{
    const string UninstallKey = @"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\MLabTeacher";
    const string LinkName = "MLab.lnk";

    static string Dir => Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "MLab", "Teacher");
    static string Exe => Path.Combine(Dir, "mlab-teacher.exe");
    static string[] Links =>
    [
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonPrograms), LinkName),
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonDesktopDirectory), LinkName),
    ];

    public static int Run(string command)
    {
        try
        {
            return command == "install" ? Install() : Uninstall();
        }
        catch (UnauthorizedAccessException)
        {
            return 740; // ERROR_ELEVATION_REQUIRED, as Veyon's installer says it
        }
        catch (Exception e) when (e is IOException or COMException or System.Security.SecurityException)
        {
            return 1;
        }
    }

    static int Install()
    {
        Directory.CreateDirectory(Dir);
        foreach (var old in Directory.GetFiles(Dir, "mlab-teacher.old-*.exe")) TryDelete(old);
        var self = Environment.ProcessPath ?? throw new IOException("no path to this program");
        if (!string.Equals(Path.GetFullPath(self), Exe, StringComparison.OrdinalIgnoreCase))
        {
            // A copy a teacher has open can't be overwritten, but it can be renamed; it goes next time.
            if (File.Exists(Exe)) File.Move(Exe, Path.Combine(Dir, $"mlab-teacher.old-{Guid.NewGuid():N}.exe"));
            File.Copy(self, Exe);
        }
        foreach (var link in Links) Shortcut.Save(link, Exe, "MLab: bilgisayarlar, ekranlar ve hesaplar");
        using var key = Registry.LocalMachine.CreateSubKey(UninstallKey);
        key.SetValue("DisplayName", "MLab");
        key.SetValue("DisplayVersion", Program.Version);
        key.SetValue("Publisher", "MLab");
        key.SetValue("InstallLocation", Dir);
        key.SetValue("DisplayIcon", Exe);
        key.SetValue("UninstallString", $"\"{Exe}\" uninstall");
        key.SetValue("QuietUninstallString", $"\"{Exe}\" uninstall");
        key.SetValue("EstimatedSize", (int)(new FileInfo(Exe).Length / 1024), RegistryValueKind.DWord);
        key.SetValue("NoModify", 1, RegistryValueKind.DWord);
        key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
        return 0;
    }

    static int Uninstall()
    {
        foreach (var link in Links) TryDelete(link);
        Registry.LocalMachine.DeleteSubKeyTree(UninstallKey, throwOnMissingSubKey: false);
        // Run from its own folder, it can't delete itself: Windows removes what's left at the next restart.
        if (Directory.Exists(Dir))
            foreach (var file in Directory.GetFiles(Dir))
                if (!TryDelete(file)) MoveFileEx(file, null, MoveFileDelayUntilReboot);
        try
        {
            Directory.Delete(Dir);
        }
        catch (IOException)
        {
            MoveFileEx(Dir, null, MoveFileDelayUntilReboot);
        }
        return 0;
    }

    static bool TryDelete(string path)
    {
        try
        {
            File.Delete(path);
            return true;
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException)
        {
            return false;
        }
    }

    const int MoveFileDelayUntilReboot = 0x4;

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    static extern bool MoveFileEx(string existing, string? replacement, int flags);
}
