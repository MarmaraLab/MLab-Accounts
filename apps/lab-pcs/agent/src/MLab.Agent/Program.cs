using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Hosting.WindowsServices;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.EventLog;
using MLab.Agent;
using MLab.Agent.Core;
using MLab.Agent.Windows;

var command = args.Length > 0 ? args[0].ToLowerInvariant() : "service";
try
{
    return command switch
    {
        "service" or "run" => await RunHostAsync(),
        "install" => Installer.Install(args[1..]),
        "uninstall" => Installer.Uninstall(),
        "status" => Cli.Status(),
        "code" => Cli.Code(),
        "sweep" => Cli.Sweep(),
        "finish-update" => await FinishUpdateAsync(),   // from the update's scheduled task (ADR 0017)
        "show-wallpaper" => WinWallpaper.ShowHere(args.Contains("--give-back")),   // from the service, in a user's session (ADR 0035)
        "version" or "--version" => Print(AgentWorker.Version),
        _ => Print("""
            mlab-agent: the MLab lab PC agent (ADR 0006).

              mlab-agent install [--server https://...]   install or update the service (idempotent)
              mlab-agent uninstall                        remove it and lift the Wi-Fi lock
              mlab-agent status                           show what this PC is doing
              mlab-agent code                             show this room's current offline code
              mlab-agent sweep                            list what the shared-folder cleanup would delete
              mlab-agent run                              run in the console, for debugging

            All commands need an administrator prompt.
            """, 2),
    };
}
catch (UnauthorizedAccessException)
{
    Console.Error.WriteLine("Bunu yönetici olarak açılmış bir komut satırından çalıştırın.");
    return 5;
}

static int Print(string text, int code = 0)
{
    Console.WriteLine(text);
    return code;
}

static async Task<int> FinishUpdateAsync()
{
    await new UpdateRunner(new WinSelfUpdate(), TimeProvider.System).RunAsync(CancellationToken.None);
    return 0;
}

static async Task<int> RunHostAsync()
{
    var builder = Host.CreateApplicationBuilder(new HostApplicationBuilderSettings
    {
        ApplicationName = Installer.ServiceName,
        ContentRootPath = AppContext.BaseDirectory,
    });
    builder.Services.AddWindowsService(o => o.ServiceName = Installer.ServiceName);
    if (WindowsServiceHelpers.IsWindowsService())
        builder.Services.AddSingleton<IHostLifetime, AgentServiceLifetime>();
    builder.Services.AddHostedService<AgentWorker>();
    // The default event log provider throws once the event log service stops at shutdown.
    foreach (var plain in builder.Services.Where(d => d.ImplementationType == typeof(EventLogLoggerProvider)).ToList())
        builder.Services.Remove(plain);
    builder.Services.AddSingleton<ILoggerProvider, SafeEventLogProvider>();
    builder.Logging.AddFilter<SafeEventLogProvider>(null, LogLevel.Warning);
    builder.Logging.AddFilter<SafeEventLogProvider>("MLab", LogLevel.Information);
    await builder.Build().RunAsync();
    return 0;
}
