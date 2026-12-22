using System.Security;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using Microsoft.Win32;
using MLab.Agent.Core;

namespace MLab.Agent.Windows;

/// <summary>
/// The Windows side of the agent's self-update (ADR 0017), for both halves: the service, which
/// downloads the new exe and hands over, and the copy of the old exe that a scheduled task runs
/// (<c>mlab-agent finish-update</c>), which does the swap and watches the new version.
/// </summary>
internal sealed class WinSelfUpdate : ISelfUpdate, IUpdateHost
{
    const string TaskName = @"MLab\Agent update";
    const string CheckedInValue = "CheckedInVersion";
    static string Dir => Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "MLab", "Update");
    static string New => Path.Combine(Dir, "mlab-agent-new.exe");
    static string Old => Path.Combine(Dir, "mlab-agent-old.exe");
    static string Plan => Path.Combine(Dir, "plan.json");
    static string Failure => Path.Combine(Dir, "failure.json");

    // --- The service ---

    public string NewFile()
    {
        ProtectedFolder.Ensure(Dir, usersRead: false);
        return New;
    }

    public void Check(AgentUpdateConfig update)
    {
        var (code, output) = Processes.Run(New, "version");
        if (code != 0 || output.Trim() != update.Version)
        {
            var said = output.Trim();
            throw new InvalidDataException($"the new exe should say {update.Version}, but gave {(said.Length > 200 ? said[..200] : said)} (code {code})");
        }
    }

    public void Start(AgentUpdateConfig update)
    {
        ProtectedFolder.Ensure(Dir, usersRead: false);
        File.Copy(Installer.Target, Old, overwrite: true);
        File.Delete(Failure);
        Save(new UpdatePlan { Version = update.Version, Sha256 = update.Sha256 });
        try
        {
            CreateTask();
            Schtasks($"/run /tn \"{TaskName}\"");
        }
        catch
        {
            Cancel();
            throw;
        }
    }

    public bool CheckedIn(string version)
    {
        using var key = Registry.LocalMachine.CreateSubKey(Settings.LocalKey);
        key.SetValue(CheckedInValue, version);
        return Load()?.Version == version;
    }

    public FailedUpdate? TakeFailure()
    {
        // Without the folder (no update yet), File.Delete would throw.
        if (!File.Exists(Failure)) return null;
        var failure = Read<FailedUpdate>(Failure);
        File.Delete(Failure);
        return failure;
    }

    /// <summary>Ends an update in progress: an install or uninstall by hand wins.</summary>
    public static void Cancel()
    {
        if (!File.Exists(Plan)) return;
        File.Delete(Plan);
        DeleteTask();
    }

    /// <summary>For uninstall. The running copy can't delete itself, so it may stay behind.</summary>
    public static void Remove()
    {
        Cancel();
        try
        {
            if (Directory.Exists(Dir)) Directory.Delete(Dir, recursive: true);
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException)
        {
        }
    }

    // --- The old exe's copy ---

    public UpdatePlan? Load() => Read<UpdatePlan>(Plan);

    public void Save(UpdatePlan plan) => Write(Plan, plan);

    public bool Installed(string sha256)
    {
        if (!File.Exists(Installer.Target)) return false;
        using var exe = File.OpenRead(Installer.Target);
        return Convert.ToHexStringLower(SHA256.HashData(exe)) == sha256;
    }

    public void InstallNew()
    {
        using (var key = Registry.LocalMachine.CreateSubKey(Settings.LocalKey))
            key.DeleteValue(CheckedInValue, throwOnMissingValue: false);
        Installer.Replace(New);
    }

    public void InstallOld() => Installer.Replace(Old);

    bool IUpdateHost.CheckedIn(string version)
    {
        using var key = Registry.LocalMachine.OpenSubKey(Settings.LocalKey);
        return key?.GetValue(CheckedInValue) as string == version;
    }

    public void Finish(FailedUpdate? failure)
    {
        if (failure is not null) Write(Failure, failure);
        File.Delete(Plan);
        File.Delete(New);
        DeleteTask();
        // The old version reads the failure as it starts, which was before this: start it again.
        if (failure is not null) Installer.Restart();
    }

    // --- Files and the task ---

    static T? Read<T>(string file) where T : class
    {
        try
        {
            return File.Exists(file) ? JsonSerializer.Deserialize<T>(File.ReadAllBytes(file), Json.Options) : null;
        }
        catch (JsonException)
        {
            return null;
        }
    }

    static void Write<T>(string file, T value)
    {
        var temp = file + ".tmp";
        using (var stream = new FileStream(temp, FileMode.Create, FileAccess.Write))
        {
            JsonSerializer.Serialize(stream, value, Json.Options);
            stream.Flush(flushToDisk: true);
        }
        File.Move(temp, file, overwrite: true);
    }

    /// <summary>From XML, since schtasks' own switches make a task that doesn't run on battery.</summary>
    static void CreateTask()
    {
        var xml = $"""
            <?xml version="1.0" encoding="UTF-16"?>
            <Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
              <RegistrationInfo><Description>Finishes an update of the MLab agent (ADR 0017), then removes itself</Description></RegistrationInfo>
              <Triggers><BootTrigger><Enabled>true</Enabled></BootTrigger></Triggers>
              <Principals><Principal id="Author"><UserId>S-1-5-18</UserId><RunLevel>HighestAvailable</RunLevel></Principal></Principals>
              <Settings>
                <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
                <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
                <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
                <AllowStartOnDemand>true</AllowStartOnDemand>
                <Enabled>true</Enabled>
                <ExecutionTimeLimit>PT2H</ExecutionTimeLimit>
                <Priority>5</Priority>
              </Settings>
              <Actions Context="Author"><Exec><Command>{SecurityElement.Escape(Old)}</Command><Arguments>finish-update</Arguments></Exec></Actions>
            </Task>
            """;
        var file = Path.Combine(Dir, "task.xml");
        File.WriteAllText(file, xml, Encoding.Unicode);
        try
        {
            Schtasks($"/create /tn \"{TaskName}\" /xml \"{file}\" /f");
        }
        finally
        {
            File.Delete(file);
        }
    }

    static void DeleteTask()
    {
        try
        {
            Schtasks($"/delete /tn \"{TaskName}\" /f");
        }
        catch (InvalidOperationException)
        {
            // Not there. If it is, it finds no plan at the next start and tries again.
        }
    }

    static void Schtasks(string arguments)
    {
        var (code, output) = Processes.Run(Path.Combine(Environment.SystemDirectory, "schtasks.exe"), arguments);
        if (code != 0) throw new InvalidOperationException($"schtasks {arguments} failed ({code}): {output.Trim()}");
    }
}
