using System.Xml.Linq;
using MLab.Agent.Core;

namespace MLab.Agent.Windows;

/// <summary>Windows' recovery environment, through its own reagentc.</summary>
internal sealed class WinRecovery : IRecovery
{
    static readonly string Tool = Path.Combine(Environment.SystemDirectory, "ReAgentc.exe");
    static readonly string StateFile = Path.Combine(Environment.SystemDirectory, "Recovery", "ReAgent.xml");

    /// <summary>From the file reagentc keeps: what it prints is in Windows' language.</summary>
    public bool IsOn() =>
        File.Exists(StateFile) && XDocument.Load(StateFile).Root?.Element("InstallState")?.Attribute("state")?.Value == "1";

    public Task SetAsync(bool on, CancellationToken ct) => Task.Run(() => Set(on), ct);

    public void Set(bool on)
    {
        var (code, output) = Processes.Run(Tool, on ? "/enable" : "/disable", 120_000);
        if (IsOn() != on) throw new InvalidOperationException($"reagentc exited with {code}: {output.Trim()}");
    }
}
