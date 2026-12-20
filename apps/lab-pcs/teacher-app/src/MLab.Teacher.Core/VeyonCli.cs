using System.Diagnostics;

namespace MLab.Teacher.Core;

/// <summary>Stock Veyon's own remote-access window: <c>veyon-cli remoteaccess control|view HOST</c>.
/// It signs in with the private key this PC holds, as Veyon Master would.</summary>
public sealed class VeyonCli(string path) : IVeyon
{
    public static string DefaultPath() => OperatingSystem.IsWindows()
        ? Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Veyon", "veyon-cli.exe")
        : "/usr/bin/veyon-cli";

    public bool Available => File.Exists(path);

    public void Open(string mode, string host)
    {
        // Arguments one by one, no shell: the host can't add more. Not waited for: the window
        // stays open as long as the teacher wants. CreateNoWindow hides only veyon-cli's console.
        var start = new ProcessStartInfo(path) { UseShellExecute = false, CreateNoWindow = true };
        foreach (var a in new[] { "remoteaccess", mode, host }) start.ArgumentList.Add(a);
        using var process = Process.Start(start) ?? throw new InvalidOperationException("veyon-cli didn't start");
    }
}
