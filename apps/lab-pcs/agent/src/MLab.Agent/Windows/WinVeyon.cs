using System.Text.Json;
using System.Text.Json.Serialization;
using MLab.Agent.Core;

namespace MLab.Agent.Windows;

/// <summary>Applies Veyon's config, teacher public keys and (on a teacher PC) Master's room list
/// with veyon-cli (ADR 0006).</summary>
internal sealed class WinVeyon(string workDir) : IVeyon
{
    static string Cli => Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Veyon", "veyon-cli.exe");

    public bool Installed => File.Exists(Cli);

    public void Apply(VeyonConfig config)
    {
        foreach (var name in config.PublicKeys.Keys.Concat(config.PrivateKeys.Keys))
            if (!ConfigRules.VeyonKeyName().IsMatch(name)) throw new ArgumentException($"bad Veyon key name: {name}");
        if (config.PrivateKeys.Count > 0 && (config.KeyGroup is null || !ConfigRules.GroupName().IsMatch(config.KeyGroup)))
            throw new ArgumentException("bad Veyon key group");
        var configFile = Path.Combine(workDir, "veyon-config.json");
        try
        {
            File.WriteAllText(configFile, config.Config);
            // The server's config is the whole config: import alone merges, which would keep keys the
            // server dropped, such as a former teacher PC's Master settings and disabled features
            // (which Veyon's service refuses too). The running service keeps its config until the
            // restart below, and the agent puts the room list back after this.
            Run("config clear");
            Run($"config import \"{configFile}\"");
            // The server's keys are the whole set: a key it no longer sends (a teacher who left) goes,
            // and veyon-cli won't import over a key that already exists.
            foreach (var name in Keys("public")) Run($"authkeys delete {name}/public");
            foreach (var (name, pem) in config.PublicKeys) Import(name, "public", pem);
            // A teacher PC's room key (ADR 0006). A PC that stops being one loses it. workDir is
            // readable by SYSTEM and Administrators only, so the key file passes through it safely;
            // Veyon's import makes its own copy readable by the same, and the access group adds the
            // teachers.
            foreach (var name in Keys("private")) Run($"authkeys delete {name}/private");
            foreach (var (name, pem) in config.PrivateKeys)
            {
                Import(name, "private", pem);
                Run($"authkeys setaccessgroup {name}/private \"{config.KeyGroup}\"");
            }
            Run("service restart");
        }
        finally
        {
            File.Delete(configFile);
        }
    }

    public void SetRooms(IReadOnlyList<VeyonNetworkObject> objects)
    {
        // An import file rather than "config set", which would put the whole list on one command
        // line. Import merges into the config, so only this key changes.
        var file = Path.Combine(workDir, "veyon-rooms.json");
        try
        {
            File.WriteAllText(file, JsonSerializer.Serialize(new { BuiltinDirectory = new { NetworkObjects = objects } },
                new JsonSerializerOptions { DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull }));
            Run($"config import \"{file}\"");
        }
        finally
        {
            File.Delete(file);
        }
    }

    void Import(string name, string type, string pem)
    {
        var keyFile = Path.Combine(workDir, $"veyon-{name}-{type}.pem");
        File.WriteAllText(keyFile, pem);
        try
        {
            Run($"authkeys import {name}/{type} \"{keyFile}\"");
        }
        finally
        {
            File.Delete(keyFile);
        }
    }

    /// <summary>The names of the keys of one type installed, from <c>authkeys list</c> ("name/type" lines).</summary>
    static List<string> Keys(string type) =>
        Run("authkeys list").Split('\n').Select(line => line.Trim())
            .Where(line => line.EndsWith("/" + type, StringComparison.Ordinal))
            .Select(line => line[..^(type.Length + 1)]).Where(name => ConfigRules.VeyonKeyName().IsMatch(name)).ToList();

    static string Run(string arguments)
    {
        var (code, output) = Processes.Run(Cli, arguments);
        if (code != 0) throw new InvalidOperationException($"veyon-cli {arguments} failed ({code}): {output.Trim()}");
        return output;
    }
}
