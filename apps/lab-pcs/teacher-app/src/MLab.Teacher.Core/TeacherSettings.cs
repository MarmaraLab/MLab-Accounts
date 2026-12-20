namespace MLab.Teacher.Core;

/// <summary>Where the server's address came from.</summary>
public enum ServerSource { None, Option, Environment, Agent, Saved }

/// <summary>
/// What the program needs: the PC server's address and where veyon-cli is. <see cref="Server"/> is
/// null when nothing names it: the teacher is then asked (<see cref="ServerSource.None"/>).
/// </summary>
public sealed record TeacherSettings(Uri? Server, ServerSource Source, string VeyonCli, bool DevTools)
{
    /// <summary>
    /// From, in order: <c>--server URL</c>, <c>MLAB_SERVER_URL</c>, the address the agent was
    /// installed with (<c>HKLM\SOFTWARE\MLab\Agent\ServerUrl</c> on Windows, passed in as
    /// <paramref name="agentServer"/>), and the one this Windows user typed earlier
    /// (<paramref name="savedServer"/>). The server must be https; a saved address that isn't is
    /// asked again. veyon-cli comes from <c>--veyon-cli PATH</c>, <c>MLAB_VEYON_CLI</c>, or Veyon's
    /// own install folder.
    /// </summary>
    public static TeacherSettings Resolve(IReadOnlyList<string> args, Func<string, string?> env, string? agentServer,
                                          string? savedServer, string defaultVeyonCli)
    {
        string? server = null, cli = null;
        var devTools = false;
        for (var i = 0; i < args.Count; i++)
        {
            switch (args[i])
            {
                case "--server" when i + 1 < args.Count: server = args[++i]; break;
                case "--veyon-cli" when i + 1 < args.Count: cli = args[++i]; break;
                case "--devtools": devTools = true; break;
                default: throw new SettingsException($"Bilinmeyen seçenek: {args[i]}");
            }
        }
        cli ??= Blank(env("MLAB_VEYON_CLI")) ?? defaultVeyonCli;
        var (given, source) = server is not null ? (server, ServerSource.Option)
            : Blank(env("MLAB_SERVER_URL")) is { } fromEnv ? (fromEnv, ServerSource.Environment)
            : Blank(agentServer) is { } fromAgent ? (fromAgent, ServerSource.Agent)
            : (Blank(savedServer), ServerSource.Saved);
        if (given is null) return new TeacherSettings(null, ServerSource.None, cli, devTools);
        if (!Uri.TryCreate(given.Trim(), UriKind.Absolute, out var uri) || uri.Scheme != Uri.UriSchemeHttps
            || !string.IsNullOrEmpty(uri.UserInfo))
        {
            if (source == ServerSource.Saved) return new TeacherSettings(null, ServerSource.None, cli, devTools);
            throw new SettingsException($"Sunucu adresi https:// ile başlamalı: {given}");
        }
        // The dashboard lives at the server's root.
        return new TeacherSettings(new Uri(uri.GetLeftPart(UriPartial.Authority) + "/"), source, cli, devTools);
    }

    static string? Blank(string? s) => string.IsNullOrWhiteSpace(s) ? null : s.Trim();
}

public sealed class SettingsException(string message) : Exception(message);
