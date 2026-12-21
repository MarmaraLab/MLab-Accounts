using System.Diagnostics;

namespace MLab.Teacher.Core;

/// <summary>Stock Veyon's own remote-access window: <c>veyon-cli remoteaccess control|view HOST</c>.
/// It signs in with the private key this PC holds, as Veyon Master would. Veyon Master itself is
/// next to veyon-cli, where the installer put it (teacher PCs only, ADR 0014).</summary>
public sealed class VeyonCli(string path) : IVeyon
{
    public static string DefaultPath() => OperatingSystem.IsWindows()
        ? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Veyon", "veyon-cli.exe")
        : "/usr/bin/veyon-cli";

    readonly string _master = Path.Combine(Path.GetDirectoryName(path) ?? "",
                                           OperatingSystem.IsWindows() ? "veyon-master.exe" : "veyon-master");

    public bool Available => File.Exists(path);

    public bool MasterAvailable => File.Exists(_master);

    public void OpenMaster()
    {
        // No arguments: Master opens on the teacher's own room (its settings come from the server).
        using var process = Process.Start(new ProcessStartInfo(_master) { UseShellExecute = false })
                            ?? throw new InvalidOperationException("veyon-master didn't start");
    }

    public void Open(string mode, string host)
    {
        // Arguments one by one, no shell: the host can't add more. Not waited for: the window
        // stays open as long as the teacher wants. CreateNoWindow hides only veyon-cli's console.
        var start = new ProcessStartInfo(path) { UseShellExecute = false, CreateNoWindow = true };
        foreach (var a in new[] { "remoteaccess", mode, host }) start.ArgumentList.Add(a);
        using var process = Process.Start(start) ?? throw new InvalidOperationException("veyon-cli didn't start");
    }
}
