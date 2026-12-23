namespace MLab.Agent.Core;

/// <summary>A Start menu shortcut as Windows has it.</summary>
/// <param name="Path">The shortcut's own file.</param>
public sealed record Shortcut(string Path, string Target, string Arguments);

/// <summary>A program this PC can start, and the command line that starts it.</summary>
public sealed record StartProgram(string Name, string Command);

/// <summary>
/// Which Start menu shortcuts are programs a teacher could start (ADR 0016): the installed-programs
/// list doesn't say which file to run, the shortcuts do.
/// </summary>
public static class StartMenu
{
    public const int Max = 500;

    // The server's limits for its program list.
    const int MaxName = 64, MaxCommand = 1000;

    /// <summary>Leaves out what isn't an .exe, Windows' own tools (and with them msiexec and command
    /// prompts), and uninstallers.</summary>
    public static IReadOnlyList<StartProgram> Programs(IEnumerable<Shortcut> shortcuts, string windowsDir)
    {
        var windows = windowsDir.TrimEnd('\\') + "\\";
        var found = new Dictionary<string, StartProgram>(StringComparer.OrdinalIgnoreCase);
        foreach (var s in shortcuts.OrderBy(s => s.Path, StringComparer.OrdinalIgnoreCase))
        {
            var name = Stem(s.Path).Trim();
            var target = s.Target.Trim();
            if (name.Length is 0 or > MaxName || target.Contains('"')) continue;
            if (!target.EndsWith(".exe", StringComparison.OrdinalIgnoreCase)) continue;
            if (target.StartsWith(windows, StringComparison.OrdinalIgnoreCase)) continue;
            if (Uninstalls(name) || Uninstalls(Stem(target))) continue;
            var command = $"\"{target}\" {s.Arguments.Trim()}".TrimEnd();
            if (command.Length > MaxCommand) continue;
            found.TryAdd(command, new StartProgram(name, command));
            if (found.Count == Max) break;
        }
        return found.Values.OrderBy(p => p.Name, StringComparer.OrdinalIgnoreCase).ThenBy(p => p.Command, StringComparer.Ordinal).ToList();
    }

    static bool Uninstalls(string name) =>
        name.StartsWith("unins", StringComparison.OrdinalIgnoreCase)
        || name.Contains("uninstall", StringComparison.OrdinalIgnoreCase)
        || name.EndsWith("kaldır", StringComparison.OrdinalIgnoreCase);

    // Not System.IO.Path: these are Windows paths, and the tests run on Linux.
    static string Stem(string path)
    {
        var file = path[(path.LastIndexOf('\\') + 1)..];
        var dot = file.LastIndexOf('.');
        return dot > 0 ? file[..dot] : file;
    }
}
