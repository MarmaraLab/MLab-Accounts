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
        var configFile = Path.Combine(workDir, "veyon-config.json");
        try
        {
            File.WriteAllText(configFile, config.Config);
            Run($"config import \"{configFile}\"");
            foreach (var (name, pem) in config.PublicKeys)
            {
                if (!KeyName().IsMatch(name)) throw new ArgumentException($"bad Veyon key name: {name}");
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

    static void Run(string arguments)
    {
        var (code, output) = Processes.Run(Cli, arguments);
        if (code != 0) throw new InvalidOperationException($"veyon-cli {arguments} failed ({code}): {output.Trim()}");
    }

    [GeneratedRegex("^[A-Za-z0-9_-]{1,32}$")]
    private static partial Regex KeyName();
}
