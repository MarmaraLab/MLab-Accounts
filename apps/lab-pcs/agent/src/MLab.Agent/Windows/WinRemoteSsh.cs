using System.Diagnostics;
using System.DirectoryServices.AccountManagement;
using System.IO.Compression;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Text;
using MLab.Agent.Core;

namespace MLab.Agent.Windows;

/// <summary>
/// An SSH server for an admin's visit (ADR 0032): Microsoft's OpenSSH, run by the agent with settings of its
/// own on a port of its own, so one that Windows may have isn't touched. A local administrator account is made
/// for the visit and deleted after it.
/// </summary>
internal sealed class WinRemoteSsh : IRemoteSsh
{
    public const string Account = "mlab-ssh";
    public const int Port = 2222;
    const string Rule = "MLab SSH";

    /// <summary>The programs: everyone may read them, since a session runs as its user.</summary>
    static string Programs => Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "MLab", "OpenSSH");
    static string Data => Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "MLab", "Ssh");
    static string Netsh => Path.Combine(Environment.SystemDirectory, "netsh.exe");

    readonly Lock _lock = new();
    KillOnClose? _job;
    Process? _server;

    static string Archive => Path.Combine(Data, "openssh.zip");

    public string? ArchiveFile(string sha256)
    {
        ProtectedFolder.Ensure(Data, usersRead: false);
        return Ready(sha256) ? null : Archive;
    }

    /// <summary>The programs in place are this archive's, whole.</summary>
    static bool Ready(string sha256) =>
        File.Exists(Path.Combine(Programs, "sha256.txt")) && File.ReadAllText(Path.Combine(Programs, "sha256.txt")) == sha256;

    public Task<string> OpenAsync(SshRequest request, CancellationToken ct) => Task.Run(() =>
    {
        // Close waits for this, so nothing is left half open when the agent stops meanwhile.
        lock (_lock)
        {
            CloseLocked();
            ct.ThrowIfCancellationRequested();
            try
            {
                return OpenLocked(request, ct);
            }
            catch
            {
                CloseLocked();
                throw;
            }
        }
    }, CancellationToken.None);

    string OpenLocked(SshRequest request, CancellationToken ct)
    {
        Unpack(request.Sha256);
        ProtectedFolder.Ensure(Data, usersRead: false);
        // A new key each time: whoever read the old one can't pose as this PC later.
        var hostKey = Path.Combine(Data, "host_key");
        foreach (var old in new[] { hostKey, hostKey + ".pub" }) File.Delete(old);
        var (code, output) = Processes.Run(Path.Combine(Programs, "ssh-keygen.exe"), $"-q -t ed25519 -N \"\" -C mlab -f \"{hostKey}\"");
        if (code != 0) throw new InvalidOperationException($"ssh-keygen failed ({code}): {output.Trim()}");
        var authorized = Path.Combine(Data, "authorized_keys");
        File.WriteAllText(authorized, request.PublicKey + "\n");
        var config = Path.Combine(Data, "sshd_config");
        // No PerSourcePenalties: everyone comes from the server's address, so one wrong key would shut out the right one.
        File.WriteAllText(config, $"""
            Port {Port}
            AddressFamily inet
            HostKey "{Slashes(hostKey)}"
            AuthorizedKeysFile "{Slashes(authorized)}"
            AllowUsers {Account}
            PubkeyAuthentication yes
            PasswordAuthentication no
            KbdInteractiveAuthentication no
            HostbasedAuthentication no
            AllowTcpForwarding no
            AllowAgentForwarding no
            PermitTunnel no
            GatewayPorts no
            MaxAuthTries 3
            MaxStartups 10
            PerSourcePenalties no
            LoginGraceTime 30
            ClientAliveInterval 30
            ClientAliveCountMax 4
            PidFile none
            Subsystem sftp sftp-server.exe

            """.ReplaceLineEndings("\n"));
        ct.ThrowIfCancellationRequested();

        MakeAccount();
        var sshd = Path.Combine(Programs, "sshd.exe");
        (code, output) = Processes.Run(Netsh, $"advfirewall firewall add rule name=\"{Rule}\" dir=in action=allow protocol=TCP "
            + $"localport={Port} remoteip={request.From} program=\"{sshd}\" enable=yes");
        if (code != 0) throw new InvalidOperationException($"netsh failed ({code}): {output.Trim()}");

        _job = new KillOnClose();
        _server = Process.Start(new ProcessStartInfo(sshd, $"-D -f \"{config}\" -E \"{Path.Combine(Data, "sshd.log")}\"")
        {
            UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = Programs,
        }) ?? throw new InvalidOperationException("sshd didn't start");
        _job.Add(_server);
        for (var attempt = 0; !Listening(); attempt++)
        {
            ct.ThrowIfCancellationRequested();
            if (_server.HasExited || attempt == 40)
                throw new InvalidOperationException("sshd didn't start listening: " + LastLine(Path.Combine(Data, "sshd.log")));
            Thread.Sleep(250);
        }
        var parts = File.ReadAllText(hostKey + ".pub").Split(' ', StringSplitOptions.RemoveEmptyEntries);
        return $"{parts[0]} {parts[1]}";
    }

    public bool IsRunning
    {
        get { lock (_lock) return _server is { HasExited: false }; }
    }

    public void Close()
    {
        lock (_lock) CloseLocked();
    }

    void CloseLocked()
    {
        var failures = new List<string>();
        void Part(string what, Action action)
        {
            try { action(); }
            catch (Exception e) { failures.Add($"{what}: {e.Message}"); }
        }
        // Each part on its own, the way in first: one that fails mustn't leave the others.
        Part("sshd", () =>
        {
            _job?.Kill();
            _server?.WaitForExit(5000);
            _server?.Dispose();
            _job?.Dispose();
            (_server, _job) = (null, null);
        });
        // netsh exits with 1 when there's no such rule.
        Part("firewall", () => Processes.Run(Netsh, $"advfirewall firewall delete rule name=\"{Rule}\""));
        Part("keys", () =>
        {
            if (!Directory.Exists(Data)) return; // SSH was never opened here
            foreach (var file in new[] { "host_key", "host_key.pub", "authorized_keys" }) File.Delete(Path.Combine(Data, file));
        });
        Part("account", DeleteAccount);
        if (failures.Count > 0) throw new InvalidOperationException(string.Join("; ", failures));
    }

    /// <summary>Takes everything back, the programs too: for uninstalling.</summary>
    public void Remove()
    {
        Close();
        foreach (var dir in new[] { Programs, Data })
            if (Directory.Exists(dir)) Directory.Delete(dir, recursive: true);
    }

    static void Unpack(string sha256)
    {
        if (Ready(sha256)) return;
        ProtectedFolder.Ensure(Data, usersRead: false);
        using var file = new FileStream(Archive, FileMode.Open, FileAccess.Read, FileShare.Read, 81920, FileOptions.DeleteOnClose);
        if (Convert.ToHexStringLower(SHA256.HashData(file)) != sha256) throw new InvalidDataException("the OpenSSH archive changed on the disk");
        file.Position = 0;
        if (Directory.Exists(Programs)) Directory.Delete(Programs, recursive: true);
        ProtectedFolder.Ensure(Programs, usersRead: true);
        using (var zip = new ZipArchive(file, ZipArchiveMode.Read))
            foreach (var entry in zip.Entries)
                // Only the programs at its top: names with no folder can't lead out of ours.
                if (Path.GetExtension(entry.Name) is ".exe" or ".dll") entry.ExtractToFile(Path.Combine(Programs, entry.Name), overwrite: true);
        File.WriteAllText(Path.Combine(Programs, "sha256.txt"), sha256); // last: from now on it's whole
    }

    static void MakeAccount()
    {
        using var ctx = new PrincipalContext(ContextType.Machine);
        using var user = new UserPrincipal(ctx)
        {
            SamAccountName = Account,
            DisplayName = "MLab SSH",
            Description = "MLab temporary remote access (ADR 0032). Deleted by mlab-agent.",
            UserCannotChangePassword = true,
        };
        user.SetPassword(Passwords.Random()); // never told to anyone: SSH takes the key only
        user.Enabled = true;
        user.Save();
        var administrators = new SecurityIdentifier(WellKnownSidType.BuiltinAdministratorsSid, null);
        using var group = GroupPrincipal.FindByIdentity(ctx, IdentityType.Sid, administrators.Value)
            ?? throw new InvalidOperationException("no Administrators group");
        group.Members.Add(user);
        group.Save();
    }

    static void DeleteAccount()
    {
        using var ctx = new PrincipalContext(ContextType.Machine);
        using var user = UserPrincipal.FindByIdentity(ctx, IdentityType.SamAccountName, Account);
        if (user is null) return;
        var sid = user.Sid.Value;
        user.Enabled = false; // even if the rest fails
        user.Save();
        var profiles = new WinProfiles();
        // Windows unloads a profile a moment after its last process.
        for (var attempt = 0; profiles.List().FirstOrDefault(p => p.Sid == sid) is { } profile; attempt++)
        {
            if (!profile.Loaded)
            {
                profiles.Delete(sid);
                break;
            }
            if (attempt == 20) throw new InvalidOperationException("its profile is still in use");
            Thread.Sleep(500);
        }
        user.Delete();
    }

    static bool Listening()
    {
        try
        {
            using var client = new TcpClient();
            client.Connect("127.0.0.1", Port);
            return true;
        }
        catch (SocketException)
        {
            return false;
        }
    }

    static string LastLine(string file)
    {
        try
        {
            using var stream = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.ReadWrite);
            using var reader = new StreamReader(stream, Encoding.UTF8);
            return reader.ReadToEnd().Split('\n').Select(l => l.Trim()).LastOrDefault(l => l.Length > 0) ?? "it said nothing";
        }
        catch (IOException)
        {
            return "it said nothing";
        }
    }

    static string Slashes(string path) => path.Replace('\\', '/');
}
