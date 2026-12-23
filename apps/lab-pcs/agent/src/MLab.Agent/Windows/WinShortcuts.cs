using System.Runtime.InteropServices;
using System.Runtime.InteropServices.ComTypes;
using System.Text;
using MLab.Agent.Core;

namespace MLab.Agent.Windows;

/// <summary>Reads the shortcuts of the Start menu every user of the PC gets. Only administrators can
/// write there; a user's own Start menu isn't read.</summary>
internal static class WinShortcuts
{
    const int MaxFiles = 2000;

    public static IReadOnlyList<Shortcut> CommonStartMenu()
    {
        var found = new List<Shortcut>();
        Exception? failed = null;
        // The shell's link object belongs on a single-threaded COM thread.
        var thread = new Thread(() =>
        {
            try { Read(found); }
            catch (Exception e) { failed = e; }
        }) { IsBackground = true, Name = "shortcuts" };
        thread.SetApartmentState(ApartmentState.STA);
        thread.Start();
        thread.Join();
        return failed is null ? found : throw new IOException("the Start menu can't be read", failed);
    }

    static void Read(List<Shortcut> found)
    {
        var dir = Environment.GetFolderPath(Environment.SpecialFolder.CommonPrograms);
        if (dir.Length == 0 || !Directory.Exists(dir)) return;
        var options = new EnumerationOptions { RecurseSubdirectories = true, IgnoreInaccessible = true };
        foreach (var file in Directory.EnumerateFiles(dir, "*.lnk", options).Take(MaxFiles))
        {
            try
            {
                if (ReadOne(file) is { } shortcut && File.Exists(shortcut.Target)) found.Add(shortcut);
            }
            catch (Exception e) when (e is COMException or IOException or UnauthorizedAccessException or ArgumentException)
            {
                // A broken shortcut: the others still count.
            }
        }
    }

    static Shortcut? ReadOne(string file)
    {
        var link = (IShellLinkW)new ShellLink();
        try
        {
            ((IPersistFile)link).Load(file, 0);
            var arguments = new StringBuilder(4096);
            link.GetArguments(arguments, arguments.Capacity);
            // An MSI's "advertised" shortcut names a component of its product, not a file.
            if (MsiTarget(file) is { } installed) return new Shortcut(file, installed, arguments.ToString());
            var target = new StringBuilder(1024);
            link.GetPath(target, target.Capacity, IntPtr.Zero, 0);
            return target.Length == 0 ? null : new Shortcut(file, target.ToString(), arguments.ToString());
        }
        finally
        {
            Marshal.FinalReleaseComObject(link);
        }
    }

    static string? MsiTarget(string file)
    {
        var product = new StringBuilder(39);
        var feature = new StringBuilder(39);
        var component = new StringBuilder(39);
        if (MsiGetShortcutTargetW(file, product, feature, component) != 0) return null;
        var path = new StringBuilder(1024);
        var length = path.Capacity;
        const int INSTALLSTATE_LOCAL = 3;
        return MsiGetComponentPathW(product.ToString(), component.ToString(), path, ref length) == INSTALLSTATE_LOCAL
            ? path.ToString() : null;
    }

    [DllImport("msi.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    static extern uint MsiGetShortcutTargetW(string shortcut, StringBuilder product, StringBuilder feature, StringBuilder component);

    [DllImport("msi.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    static extern int MsiGetComponentPathW(string product, string component, StringBuilder path, ref int length);

    [ComImport, Guid("00021401-0000-0000-C000-000000000046")]
    class ShellLink;

    /// <summary>Only the first methods, in the interface's order: the ones after GetArguments aren't used.</summary>
    [ComImport, InterfaceType(ComInterfaceType.InterfaceIsIUnknown), Guid("000214F9-0000-0000-C000-000000000046")]
    interface IShellLinkW
    {
        void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder file, int length, IntPtr findData, uint flags);
        void GetIDList(out IntPtr list);
        void SetIDList(IntPtr list);
        void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder text, int length);
        void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string text);
        void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder dir, int length);
        void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string dir);
        void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder arguments, int length);
    }
}
