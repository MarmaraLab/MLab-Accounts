using Microsoft.Win32;
using MLab.Teacher.Core;

namespace MLab.Teacher;

/// <summary>
/// The teacher program (ADR 0014): the dashboard in a window of its own, which can open stock
/// Veyon's remote-control window for a PC. Usage:
/// <c>mlab-teacher [--server https://pcs.ad.example.org:8443] [--veyon-cli PATH] [--devtools]</c>.
/// Without --server it uses the address the agent was installed with, or else the one this Windows
/// user gave it: the first time, it asks (<see cref="ServerPrompt"/>).
/// <c>mlab-teacher install</c> / <c>uninstall</c>: see <see cref="SelfInstall"/>.
/// </summary>
static class Program
{
    public static string Version =>
        typeof(Program).Assembly.GetName().Version is { } v ? $"{v.Major}.{v.Minor}.{v.Build}" : "0.0.0";

    public static string DataDir =>
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "MLab", "Teacher");

    /// <summary>The exe's own icon, for its windows.</summary>
    public static Icon? Icon { get; } = Icon.ExtractAssociatedIcon(Environment.ProcessPath!);

    [STAThread]
    static int Main(string[] args)
    {
        if (args is ["install" or "uninstall"]) return SelfInstall.Run(args[0]);
        ApplicationConfiguration.Initialize();
        TeacherSettings settings;
        try
        {
            settings = TeacherSettings.Resolve(args, Environment.GetEnvironmentVariable, AgentServerUrl(), Read(SavedServerFile),
                                               VeyonCli.DefaultPath());
        }
        catch (SettingsException e)
        {
            MessageBox.Show(e.Message, "MLab", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 2;
        }
        if (settings.Source is ServerSource.None or ServerSource.Saved)
        {
            if (AskServer(settings.Server) is not { } server) return 0;
            settings = settings with { Server = server, Source = ServerSource.Saved };
        }
        Application.Run(new MainForm(settings, new FileLog(Path.Combine(DataDir, "teacher.log"))));
        return 0;
    }

    static string SavedServerFile => Path.Combine(DataDir, "server.txt");

    /// <summary>
    /// The address this Windows user gave, checked; asked when there's none or it doesn't answer.
    /// The first time it's filled in from where the program was downloaded, if that was the dashboard.
    /// Null: the teacher gave up.
    /// </summary>
    static Uri? AskServer(Uri? saved)
    {
        using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(5) };
        string? problem = null;
        if (saved is not null)
        {
            var result = Task.Run(() => ServerAddress.CheckAsync(http, saved)).GetAwaiter().GetResult();
            if (result == Probe.Ok) return saved;
            problem = ServerAddress.Message(result);
        }
        var suggestion = saved ?? ServerAddress.FromDownload(Read(Environment.ProcessPath + ":Zone.Identifier"));
        using var prompt = new ServerPrompt(http, suggestion?.Authority, problem);
        if (prompt.ShowDialog() != DialogResult.OK || prompt.Server is not { } server) return null;
        try
        {
            Directory.CreateDirectory(DataDir);
            File.WriteAllText(SavedServerFile, server.AbsoluteUri);
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException)
        {
            // Asked again next time.
        }
        return server;
    }

    /// <summary>A small text file, or null; also the browser's Zone.Identifier stream of this exe.</summary>
    static string? Read(string path)
    {
        try
        {
            return File.ReadAllText(path);
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or NotSupportedException or ArgumentException)
        {
            return null;
        }
    }

    /// <summary>The server the agent checks in with, if the agent is installed: from Group Policy
    /// first, then from what its installer wrote, as the agent reads it.</summary>
    static string? AgentServerUrl()
    {
        foreach (var path in new[] { @"SOFTWARE\Policies\MLab\Agent", @"SOFTWARE\MLab\Agent" })
        {
            using var key = Registry.LocalMachine.OpenSubKey(path);
            if (key?.GetValue("ServerUrl") is string url && !string.IsNullOrWhiteSpace(url)) return url;
        }
        return null;
    }
}
