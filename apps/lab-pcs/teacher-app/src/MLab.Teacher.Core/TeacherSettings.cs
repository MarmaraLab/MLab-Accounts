namespace MLab.Teacher.Core;

/// <summary>What the program needs: the PC server's address and where veyon-cli is.</summary>
public sealed record TeacherSettings(Uri Server, string VeyonCli, bool DevTools)
{
    /// <summary>
    /// From, in order: <c>--server URL</c>, <c>MLAB_SERVER_URL</c>, and the address the agent
    /// was installed with (<c>HKLM\SOFTWARE\MLab\Agent\ServerUrl</c> on Windows, passed in as
    /// <paramref name="agentServer"/>). The server must be https. veyon-cli comes from
    /// <c>--veyon-cli PATH</c>, <c>MLAB_VEYON_CLI</c>, or Veyon's own install folder.
    /// </summary>
    public static TeacherSettings Resolve(IReadOnlyList<string> args, Func<string, string?> env, string? agentServer,
                                          string defaultVeyonCli)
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
        server ??= Blank(env("MLAB_SERVER_URL")) ?? Blank(agentServer)
            ?? throw new SettingsException("Sunucu adresi yok. Örnek: mlab-teacher --server https://pcs.ad.okul.example:8443");
        if (!Uri.TryCreate(server.Trim(), UriKind.Absolute, out var uri) || uri.Scheme != Uri.UriSchemeHttps
            || !string.IsNullOrEmpty(uri.UserInfo))
            throw new SettingsException($"Sunucu adresi https:// ile başlamalı: {server}");
        cli ??= Blank(env("MLAB_VEYON_CLI")) ?? defaultVeyonCli;
        // The dashboard lives at the server's root.
        return new TeacherSettings(new Uri(uri.GetLeftPart(UriPartial.Authority) + "/"), cli, devTools);
    }

    static string? Blank(string? s) => string.IsNullOrWhiteSpace(s) ? null : s.Trim();
}

public sealed class SettingsException(string message) : Exception(message);
