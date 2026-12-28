using System.Security.Cryptography;
using System.ServiceProcess;
using System.Text;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.Abstractions;
using Microsoft.Win32;
using MLab.Agent.Core;

namespace MLab.Agent.Windows;

/// <summary>
/// <c>install</c> is idempotent so a GPO startup script can run it on every boot: it copies a
/// newer exe into place and (re)starts the service, and does nothing when it's up to date.
/// </summary>
internal static class Installer
{
    public const string ServiceName = "MLabAgent";
    public static string Target => Path.Combine(Paths.InstallDir, "mlab-agent.exe");

    public static int Install(string[] args)
    {
        Console.OutputEncoding = Encoding.UTF8; // the messages are Turkish, whatever Windows' language is
        string? server = null;
        for (var i = 0; i < args.Length; i++)
            if (args[i] == "--server" && i + 1 < args.Length) server = args[++i];
        if (server is not null && !(Uri.TryCreate(server, UriKind.Absolute, out var u) && u.Scheme == Uri.UriSchemeHttps))
        {
            Console.Error.WriteLine("--server bir https:// adresi olmalı");
            return 2;
        }

        WinSelfUpdate.Cancel();
        using var service = Find();
        var source = Environment.ProcessPath ?? throw new InvalidOperationException("can't find my own exe");
        var changed = !SameFile(source, Target);
        if (changed)
        {
            Stop(service);
            Directory.CreateDirectory(Paths.InstallDir);
            CopyWhenFree(source, Target);
            Console.WriteLine($"Ajan {AgentWorker.Version} kuruldu: {Target}");
        }
        if (server is not null)
        {
            using var key = Registry.LocalMachine.CreateSubKey(Settings.LocalKey);
            key.SetValue("ServerUrl", server);
        }
        Paths.EnsureStateDir();

        if (service is null)
        {
            // Not delayed: the startup pass (profile wipe, offline account off) must run before
            // anyone can sign in.
            Sc($"create {ServiceName} binPath= \"\\\"{Target}\\\"\" start= auto DisplayName= \"MLab Agent\"");
            Sc($"description {ServiceName} \"MLab lab PC agent: profile wipe, offline unlock, Wi-Fi lock (ADR 0006)\"");
            Sc($"failure {ServiceName} reset= 86400 actions= restart/5000/restart/5000/restart/60000");
        }
        else Sc($"config {ServiceName} start= auto"); // older installs started delayed
        using var installed = Find()!;
        if (changed || server is not null) Stop(installed);
        Start(installed);
        Console.WriteLine("Ajan çalışıyor.");
        return 0;
    }

    /// <summary>Removes the service and lifts what it put in place: the Wi-Fi lock, the offline account
    /// and the closed folders.</summary>
    public static int Uninstall()
    {
        Console.OutputEncoding = Encoding.UTF8;
        WinSelfUpdate.Cancel();
        using var service = Find();
        Stop(service);
        var store = new DpapiStateStore(Paths.StateDir, NullLogger.Instance);
        var state = Directory.Exists(Paths.StateDir) ? store.Load() : new AgentState();
        if (state.LockedSsids is { } locked) new WinWifi(NullLogger.Instance).ClearFilters(locked);
        if (state.OfflineAccount is { } account) new WinOfflineAccount().Disable(account);
        if (state.SignInBefore is { } couldSignIn)
        {
            try { new WinSignInRights().Write(couldSignIn); }
            catch (Exception e) { Console.Error.WriteLine($"Giriş yeniden herkese açılamadı (secpol.msc, Yerel olarak oturum açmaya izin ver): {e.Message}"); }
        }
        foreach (var (sid, name) in state.AdminsAdded)
        {
            try { new WinLocalAdmins().Remove(sid); }
            catch (Exception e) { Console.Error.WriteLine($"{name} yerel yöneticilerden çıkarılamadı (lusrmgr.msc): {e.Message}"); }
        }
        try { new WinRemoteSsh().Remove(); }
        catch (Exception e) { Console.Error.WriteLine($"Uzak bağlantı (SSH) tam kaldırılamadı, {WinRemoteSsh.Account} hesabını silin: {e.Message}"); }
        if (state.UpdatesManaged) new WinUpdates().SetManaged(false);
        if (state.RecoveryOff)
        {
            try { new WinRecovery().Set(true); }
            catch (Exception e) { Console.Error.WriteLine($"Windows kurtarma ortamı yeniden açılamadı (reagentc /enable): {e.Message}"); }
        }
        if (state.WallpaperEnforced)
        {
            try { new WinWallpaper().Enforce(false); }
            catch (Exception e) { Console.Error.WriteLine($"Duvar kağıdı geri verilemedi: {e.Message}"); }
        }
        if (state.WebLogOn) new WinActivity().SetWebLog(false); // stops and clears the DNS log
        var shared = new WinSharedFolders();
        var notReopened = 0;
        foreach (var (folder, before) in state.ClosedFolders)
        {
            try
            {
                shared.WriteSddl(folder, before);
            }
            catch (Exception e)
            {
                notReopened++;
                Console.Error.WriteLine($"{folder} klasörünün izinleri geri konamadı: {e.Message}");
            }
        }
        if (service is not null) Sc($"delete {ServiceName}");
        if (notReopened > 0)
        {
            // The state holds the original permissions: keep it so that a second run can retry.
            Console.Error.WriteLine($"Ajan kaldırıldı, ama yukarıdaki klasörler açılana kadar {Paths.StateDir} duruyor: kaldırmayı tekrar çalıştırın.");
            return 1;
        }
        if (Directory.Exists(Paths.StateDir)) Directory.Delete(Paths.StateDir, recursive: true);
        if (Directory.Exists(WinWallpaper.Dir)) Directory.Delete(WinWallpaper.Dir, recursive: true);
        WinSelfUpdate.Remove();
        if (Directory.Exists(WinApps.Dir)) Directory.Delete(WinApps.Dir, recursive: true); // apps it installed stay
        Console.WriteLine("Ajan kaldırıldı. Yaptığı kısıtlamalar da geri alındı.");
        if (!string.Equals(Environment.ProcessPath, Target, StringComparison.OrdinalIgnoreCase) && File.Exists(Target))
            File.Delete(Target);
        return 0;
    }

    /// <summary>Puts another version of the exe in place, for the self-update (ADR 0017).</summary>
    public static void Replace(string source)
    {
        using var service = Find() ?? throw new InvalidOperationException($"there's no {ServiceName} service");
        Stop(service);
        CopyWhenFree(source, Target);
        Start(service);
    }

    public static void Restart()
    {
        using var service = Find();
        if (service is null) return;
        Stop(service);
        Start(service);
    }

    static void Start(ServiceController service)
    {
        service.Refresh();
        if (service.Status == ServiceControllerStatus.Running) return;
        service.Start();
        service.WaitForStatus(ServiceControllerStatus.Running, TimeSpan.FromSeconds(30));
    }

    static ServiceController? Find() =>
        ServiceController.GetServices().FirstOrDefault(s => s.ServiceName == ServiceName);

    static void Stop(ServiceController? service)
    {
        if (service is null) return;
        service.Refresh();
        if (service.Status == ServiceControllerStatus.Stopped) return;
        service.Stop();
        service.WaitForStatus(ServiceControllerStatus.Stopped, TimeSpan.FromSeconds(30));
    }

    /// <summary>The service reports Stopped a moment before its process exits and lets go of the
    /// exe, so this is retried for a while. The new file is complete on disk before it takes the
    /// old one's place, so a power cut leaves one or the other.</summary>
    static void CopyWhenFree(string source, string target)
    {
        var temp = target + ".new";
        using (var from = File.OpenRead(source))
        using (var to = new FileStream(temp, FileMode.Create, FileAccess.Write))
        {
            from.CopyTo(to);
            to.Flush(flushToDisk: true);
        }
        for (var attempt = 1; ; attempt++)
        {
            try
            {
                File.Move(temp, target, overwrite: true);
                return;
            }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException && attempt < 50)
            {
                Thread.Sleep(200);
            }
        }
    }

    static bool SameFile(string a, string b)
    {
        if (!File.Exists(b)) return false;
        if (string.Equals(Path.GetFullPath(a), Path.GetFullPath(b), StringComparison.OrdinalIgnoreCase)) return true;
        using var fa = File.OpenRead(a);
        using var fb = File.OpenRead(b);
        return fa.Length == fb.Length && SHA256.HashData(fa).AsSpan().SequenceEqual(SHA256.HashData(fb));
    }

    static void Sc(string arguments)
    {
        var (code, output) = Processes.Run(Path.Combine(Environment.SystemDirectory, "sc.exe"), arguments);
        if (code != 0) throw new InvalidOperationException($"sc {arguments} failed ({code}): {output.Trim()}");
    }
}

/// <summary>Admin commands for checking a PC by hand.</summary>
internal static class Cli
{
    public static int Status()
    {
        var state = new DpapiStateStore(Paths.StateDir, NullLogger.Instance).Load();
        var c = state.Config;
        Console.WriteLine($"Agent version:    {AgentWorker.Version}");
        Console.WriteLine($"Server:           {Settings.ServerUrl ?? "(none)"}");
        Console.WriteLine($"Config version:   {c?.Version ?? "(none yet)"}");
        Console.WriteLine($"Room:             {c?.Offline?.Room ?? "(none)"}");
        Console.WriteLine($"Domain SID:       {DomainSid()}");
        Console.WriteLine($"Offline account:  {state.OfflineAccount ?? "(none)"}");
        Console.WriteLine($"Wi-Fi network:    {c?.Wifi?.Ssid ?? "(none)"}");
        Console.WriteLine($"Wi-Fi lock:       {(state.LockedSsids is { } l ? "on, allows " + string.Join(", ", l) : "off")}");
        Console.WriteLine($"Sign-in:          {(state.SignInBefore is null ? "anyone" : "administrators, " + string.Join(", ", c?.SignIn?.Groups ?? []))}");
        Console.WriteLine($"Admins added:     {(state.AdminsAdded.Count > 0 ? string.Join(", ", state.AdminsAdded.Values) : "(none)")}");
        Console.WriteLine($"Maintenance:      {(state.MaintenanceUntil is { } m && m > DateTimeOffset.UtcNow ? "until " + m.ToLocalTime() : "off")}");
        Console.WriteLine($"Closed folders:   {(state.ClosedFolders.Count > 0 ? string.Join(", ", state.ClosedFolders.Keys) : "(none)")}");
        Console.WriteLine($"Unsent events:    {state.PendingEvents.Count}");
        foreach (var e in state.PendingEvents.TakeLast(10))
            Console.WriteLine($"  {e.Time.ToLocalTime():yyyy-MM-dd HH:mm:ss} {e.Kind} {string.Join(" ", e.Data.Select(d => $"{d.Key}={d.Value}"))}");
        return 0;
    }

    static string DomainSid()
    {
        try
        {
            return Native.PrimaryDomainSid() ?? "(not joined: the wipe only touches the offline account)";
        }
        catch (Exception e)
        {
            return $"(can't read: {e.Message})";
        }
    }

    /// <summary>
    /// Lists what the shared-folder cleanup would delete on this PC, deleting nothing: for
    /// checking a new PC image, or lab software, before the cleanup runs for real.
    /// </summary>
    public static int Sweep()
    {
        var state = new DpapiStateStore(Paths.StateDir, NullLogger.Instance).Load();
        if (state.Config?.Wipe is not { } wipe)
        {
            Console.Error.WriteLine("No wipe settings from the server yet.");
            return 1;
        }
        var missing = wipe.Keep.Where(k => !state.KeepSids.ContainsKey(k)).ToList();
        if (missing.Count > 0)
        {
            Console.Error.WriteLine($"The keep list isn't resolved yet ({string.Join(", ", missing)}); the agent does that while the DC is reachable.");
            return 1;
        }
        var domainSid = Native.PrimaryDomainSid();
        var offlineName = state.Config?.Offline?.Account ?? state.OfflineAccount;
        var offlineSid = offlineName is null ? null : new WinOfflineAccount().Sid(offlineName);
        var students = new StudentFilter(domainSid, state.KeepSids.Values.ToHashSet(StringComparer.OrdinalIgnoreCase), offlineSid);
        var signedIn = new WinProfiles().List().Where(p => p.Loaded).Select(p => p.Sid).ToHashSet(StringComparer.OrdinalIgnoreCase);
        bool IsStudent(string? sid) => students.Matches(sid) && !signedIn.Contains(sid!);

        var shared = new WinSharedFolders();
        var groups = SharedFolders.StudentGroups(domainSid);
        Console.WriteLine($"Shared-folder cleanup is {(wipe.Enabled && wipe.Shared ? "on" : "off")} in this PC's config. A dry run:");
        foreach (var folder in shared.CloseRoots)
        {
            var keep = SharedFolders.IsAtOrUnder(folder, wipe.KeepPaths);
            var open = SharedFolders.CloseTopLevel(shared.ReadAcl(folder), groups) is not null;
            Console.WriteLine($"  {folder}: {(keep ? "kept open (keep path)" : open ? "would be closed" : "closed")}");
        }
        var tree = new DryRunTree(shared.Files);
        var r = SharedSweep.Run(tree, shared.SweepRoots, [.. shared.CloseRoots, .. shared.AlwaysCheck],
            [.. shared.NeverSweep, .. wipe.KeepPaths], groups, IsStudent, CancellationToken.None);
        foreach (var (path, owner) in tree.Deleted) Console.WriteLine($"  would delete {path}  (owner {owner})");
        foreach (var task in shared.Tasks().Where(t => IsStudent(t.UserSid))) Console.WriteLine($"  would remove the task {task.Path}  (runs as {task.UserSid})");
        Console.WriteLine($"Walked {r.Folders} folders; {r.Deleted} entries would be deleted.");
        return 0;
    }

    sealed class DryRunTree(IFileTree inner) : IFileTree
    {
        public readonly List<(string Path, string? Owner)> Deleted = [];
        public IEnumerable<FsEntry> Children(string directory) => inner.Children(directory);
        public IReadOnlyList<AceInfo> Acl(string directory) => inner.Acl(directory);
        public string? Owner(string path) => inner.Owner(path);
        public void Delete(FsEntry entry, string owner) => Deleted.Add((entry.Path, owner));
    }

    /// <summary>Prints this room's current offline code, for testing without a phone.</summary>
    public static int Code()
    {
        var offline = new DpapiStateStore(Paths.StateDir, NullLogger.Instance).Load().Config?.Offline;
        if (OfflineSettings.From(offline) is not { } s)
        {
            Console.Error.WriteLine("No offline unlock configured on this PC yet.");
            return 1;
        }
        var now = DateTimeOffset.UtcNow;
        Console.WriteLine($"{s.CodeFor(OfflineCode.StepOf(now, s.StepSeconds))}  (room {offline!.Room}, {OfflineCode.SecondsLeft(now, s.StepSeconds)} s left)");
        return 0;
    }
}
