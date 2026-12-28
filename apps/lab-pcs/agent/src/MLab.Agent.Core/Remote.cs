using System.Net;
using System.Net.Sockets;
using System.Text.RegularExpressions;

namespace MLab.Agent.Core;

/// <summary>What a remote command (ADR 0032) left behind.</summary>
public sealed record CommandResult
{
    public string Id { get; init; } = "";
    /// <summary>Null when it didn't run to its end; <see cref="Error"/> says why.</summary>
    public int? ExitCode { get; init; }
    public string Output { get; init; } = "";
    public bool Truncated { get; init; }
    /// <summary><c>timeout</c>, <c>off</c>, <c>late</c>, <c>stopped</c>, <c>bad</c>, or what Windows said.</summary>
    public string? Error { get; init; }
}

/// <summary>A command's output so far, and its exit code once it ended by itself.</summary>
public sealed record ShellOutcome(int? ExitCode, string Output, bool Truncated, bool TimedOut);

/// <summary>An SSH access to open (ADR 0032).</summary>
/// <param name="Sha256">The OpenSSH archive's hash, fetched from the server like an installer.</param>
/// <param name="From">The only address that may connect: the server's.</param>
public sealed record SshRequest(string PublicKey, string From, string Sha256, DateTimeOffset Until);

public static partial class RemoteRules
{
    public const int MaxScript = 8000;
    public const int MaxOutput = 60_000;
    public static readonly TimeSpan MaxRun = TimeSpan.FromMinutes(30);
    public static readonly TimeSpan MaxSsh = TimeSpan.FromHours(8);

    /// <summary>One key, with no options in front: an option could run something else or let more in.</summary>
    [GeneratedRegex(@"^(ssh-ed25519|ecdsa-sha2-nistp(256|384|521)|ssh-rsa|sk-ssh-ed25519@openssh\.com|sk-ecdsa-sha2-nistp256@openssh\.com) [A-Za-z0-9+/]{40,2000}={0,2}\z")]
    public static partial Regex PublicKey();

    [GeneratedRegex(@"^[0-9a-f]{64}\z")]
    private static partial Regex Hash();

    /// <summary>Null if anything about it isn't as it should be.</summary>
    public static SshRequest? Ssh(AgentCommand c, DateTimeOffset now)
    {
        if (c.PublicKey is not { } key || !PublicKey().IsMatch(key)) return null;
        if (c.Sha256 is not { } sha256 || !Hash().IsMatch(sha256)) return null;
        if (!IPAddress.TryParse(c.From, out var from) || from.AddressFamily != AddressFamily.InterNetwork
            || IPAddress.IsLoopback(from) || from.Equals(IPAddress.Any) || from.Equals(IPAddress.Broadcast)) return null;
        if (c.Until is not { } until || until <= now) return null;
        return new SshRequest(key, from.ToString(), sha256, until > now + MaxSsh ? now + MaxSsh : until);
    }
}
