using System.Text.RegularExpressions;
using MLab.Agent.Core;

namespace MLab.Agent.Windows;

/// <summary>Applies Veyon's config and teacher public keys with veyon-cli (ADR 0006).</summary>
internal sealed partial class WinVeyon(string workDir) : IVeyon
{
    static string Cli => Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Veyon", "veyon-cli.exe");

    public bool Installed => File.Exists(Cli);

    public void Apply(VeyonConfig config)
    {
        foreach (var name in config.PublicKeys.Keys)
            if (!KeyName().IsMatch(name)) throw new ArgumentException($"bad Veyon key name: {name}");
        var configFile = Path.Combine(workDir, "veyon-config.json");
        try
        {
            File.WriteAllText(configFile, config.Config);
            Run($"config import \"{configFile}\"");
            // The server's keys are the whole set: a key it no longer sends (a teacher who left) goes,
            // and veyon-cli won't import over a key that already exists.
            foreach (var name in PublicKeys()) Run($"authkeys delete {name}/public");
            foreach (var (name, pem) in config.PublicKeys)
            {
                var keyFile = Path.Combine(workDir, $"veyon-{name}.pem");
                File.WriteAllText(keyFile, pem);
                try
                {
                    Run($"authkeys import {name}/public \"{keyFile}\"");
                }
                finally
                {
                    File.Delete(keyFile);
                }
            }
            Run("service restart");
        }
        finally
        {
            File.Delete(configFile);
        }
    }

    /// <summary>The names of the public keys installed, from <c>authkeys list</c> ("name/public" lines).</summary>
    static List<string> PublicKeys() =>
        Run("authkeys list").Split('\n').Select(line => line.Trim())
            .Where(line => line.EndsWith("/public", StringComparison.Ordinal))
            .Select(line => line[..^"/public".Length]).Where(name => KeyName().IsMatch(name)).ToList();

    static string Run(string arguments)
    {
        var (code, output) = Processes.Run(Cli, arguments);
        if (code != 0) throw new InvalidOperationException($"veyon-cli {arguments} failed ({code}): {output.Trim()}");
        return output;
    }

    [GeneratedRegex("^[A-Za-z0-9_-]{1,32}$")]
    private static partial Regex KeyName();
}
