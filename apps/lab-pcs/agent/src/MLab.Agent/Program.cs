using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.EventLog;
using MLab.Agent;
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
        "version" or "--version" => Print(AgentWorker.Version),
        _ => Print("""
            mlab-agent: the MLab lab PC agent (ADR 0006).

              mlab-agent install [--server https://...]   install or update the service (idempotent)
              mlab-agent uninstall                        remove it and lift the Wi-Fi lock
              mlab-agent status                           show what this PC is doing
              mlab-agent code                             show this room's current offline code
              mlab-agent run                              run in the console, for debugging

            All commands need an administrator prompt.
            """, 2),
    };
}
catch (UnauthorizedAccessException)
{
    Console.Error.WriteLine("Run this from an administrator prompt.");
    return 5;
}

static int Print(string text, int code = 0)
{
    Console.WriteLine(text);
    return code;
}

static async Task<int> RunHostAsync()
{
    var builder = Host.CreateApplicationBuilder(new HostApplicationBuilderSettings
    {
        ApplicationName = Installer.ServiceName,
        ContentRootPath = AppContext.BaseDirectory,
    });
    builder.Services.AddWindowsService(o => o.ServiceName = Installer.ServiceName);
    builder.Services.AddHostedService<AgentWorker>();
    builder.Logging.AddFilter<EventLogLoggerProvider>("MLab", LogLevel.Information);
    await builder.Build().RunAsync();
    return 0;
}
