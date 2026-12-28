using System.Net;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;
using MLab.Agent.Core;
using MLab.Agent.Windows;

namespace MLab.Agent;

/// <summary>Wires the Windows implementations into the agent loop and runs it as the service.</summary>
internal sealed class AgentWorker(ILogger<AgentWorker> log, IHostLifetime lifetime) : BackgroundService
{
    public static string Version => typeof(AgentWorker).Assembly.GetName().Version?.ToString(3) ?? "0.0.0";

    protected override async Task ExecuteAsync(CancellationToken ct)
    {
        var dir = Paths.EnsureStateDir();
        HttpClient? http = null;
        IServerClient server;
        if (Uri.TryCreate(Settings.ServerUrl, UriKind.Absolute, out var url) && url.Scheme == Uri.UriSchemeHttps)
        {
            // Running as LocalSystem, the default credentials are the computer account: Kerberos
            // to the server's HTTP/ service principal, with no per-PC secret (ADR 0006).
            http = new HttpClient(new SocketsHttpHandler
            {
                Credentials = CredentialCache.DefaultCredentials,
                PooledConnectionLifetime = TimeSpan.FromMinutes(5),
                ConnectTimeout = TimeSpan.FromSeconds(10),
            })
            {
                BaseAddress = new Uri(url.AbsoluteUri.TrimEnd('/') + "/"),
                Timeout = Timeout.InfiniteTimeSpan, // HttpServerClient times each call itself
            };
            server = new HttpServerClient(http);
        }
        else
        {
            log.LogError("No https ServerUrl under HKLM\\{Key}; running on the cached config only", Settings.LocalKey);
            server = new NoServerClient();
        }

        var platform = new Platform(
            Environment.MachineName,
            new WinDcProbe(log),
            new WinSessions(),
            new WinOfflineAccount(),
            new WinProfiles(),
            new WinWifi(log),
            new WinVeyon(dir),
            server,
            new DpapiStateStore(dir, log),
            new WinSharedFolders(),
            new WinWallpaper(),
            new WinApps(),
            new WinActivity(),
            new WinLanguage(),
            new WinSelfUpdate(),
            new WinUpdates(),
            new WinRecovery(),
            new WinSignInRights(),
            new WinLocalAdmins(),
            new WinPcLog(),
            new WinRemoteShell(),
            new WinRemoteSsh(),
            new WinPower());

        log.LogInformation("mlab-agent {Version} starting, server {Server}", Version, url?.AbsoluteUri ?? "none");
        try
        {
            await new AgentLoop(platform, log, TimeProvider.System, Version)
            {
                SystemShutdown = () => lifetime is AgentServiceLifetime { ShuttingDown: true },
            }.RunAsync(ct);
        }
        catch (OperationCanceledException) when (ct.IsCancellationRequested)
        {
        }
        finally
        {
            http?.Dispose();
        }
    }
}
