using Microsoft.Win32;
using MLab.Teacher.Core;

namespace MLab.Teacher;

/// <summary>
/// The teacher program (ADR 0014): the dashboard in a window of its own, which can open stock
/// Veyon's remote-control window for a PC. Usage:
/// <c>mlab-teacher [--server https://pcs.ad.example.org:8443] [--veyon-cli PATH] [--devtools]</c>.
/// Without --server it uses the address the agent was installed with.
/// <c>mlab-teacher install</c> / <c>uninstall</c>: see <see cref="SelfInstall"/>.
/// </summary>
static class Program
{
    public static string Version =>
        typeof(Program).Assembly.GetName().Version is { } v ? $"{v.Major}.{v.Minor}.{v.Build}" : "0.0.0";

    public static string DataDir =>
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "MLab", "Teacher");

    [STAThread]
    static int Main(string[] args)
    {
        if (args is ["install" or "uninstall"]) return SelfInstall.Run(args[0]);
        ApplicationConfiguration.Initialize();
        TeacherSettings settings;
        try
        {
            settings = TeacherSettings.Resolve(args, Environment.GetEnvironmentVariable, AgentServerUrl(), VeyonCli.DefaultPath());
        }
        catch (SettingsException e)
        {
            MessageBox.Show(e.Message, "MLab", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 2;
        }
        Application.Run(new MainForm(settings, new FileLog(Path.Combine(DataDir, "teacher.log"))));
        return 0;
    }

    /// <summary>The server the agent checks in with, if the agent is installed.</summary>
    static string? AgentServerUrl()
    {
        using var key = Registry.LocalMachine.OpenSubKey(@"SOFTWARE\MLab\Agent");
        return key?.GetValue("ServerUrl") as string;
    }
}
