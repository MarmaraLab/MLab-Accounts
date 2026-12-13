using System.Reflection;
using System.ServiceProcess;
using Microsoft.Extensions.Hosting;
using Microsoft.Extensions.Hosting.WindowsServices;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Options;

namespace MLab.Agent.Windows;

/// <summary>
/// The standard Windows service lifetime, plus Windows' pre-shutdown notice and a flag for why
/// the service is stopping: at shutdown the agent closes the offline account even with a session
/// still listed (ADR 0006).
/// </summary>
/// <remarks>
/// The plain shutdown notice comes too late. Windows sends it to every service at once, so the
/// event log and the services behind local account changes are stopping with the agent, and
/// disabling the account then fails ("only allowed on the primary domain controller"). The
/// pre-shutdown notice comes first, while every service still runs, and Windows waits for the
/// services that take it. <see cref="ServiceBase"/> has no switch for it, so the lifetime sets
/// the bit in the private field ServiceBase reports its accepted controls from. Should that field
/// ever go, the plain shutdown notice remains.
/// </remarks>
internal sealed class AgentServiceLifetime : WindowsServiceLifetime
{
    const int ControlPreshutdown = 0x0F;   // SERVICE_CONTROL_PRESHUTDOWN
    const int AcceptPreshutdown = 0x100;   // SERVICE_ACCEPT_PRESHUTDOWN

    readonly IHostApplicationLifetime _app;
    volatile bool _shuttingDown;

    public AgentServiceLifetime(
        IHostEnvironment environment,
        IHostApplicationLifetime applicationLifetime,
        ILoggerFactory loggerFactory,
        IOptions<HostOptions> hostOptions,
        IOptions<WindowsServiceLifetimeOptions> serviceOptions)
        : base(environment, applicationLifetime, loggerFactory, hostOptions, serviceOptions)
    {
        _app = applicationLifetime;
        if (!TakePreshutdown())
            loggerFactory.CreateLogger<AgentServiceLifetime>().LogWarning(
                "Couldn't ask for the pre-shutdown notice; the offline account may stay open across a restart");
    }

    public bool ShuttingDown => _shuttingDown;

    bool TakePreshutdown()
    {
        var field = typeof(ServiceBase).GetField("_acceptedCommands", BindingFlags.Instance | BindingFlags.NonPublic);
        if (field?.GetValue(this) is not int accepted) return false;
        field.SetValue(this, accepted | AcceptPreshutdown);
        return true;
    }

    protected override void OnCustomCommand(int command)
    {
        if (command != ControlPreshutdown)
        {
            base.OnCustomCommand(command);
            return;
        }
        _shuttingDown = true;
        // The host stops the agent, then reports the service stopped, and shutdown goes on.
        _app.StopApplication();
    }

    protected override void OnShutdown()
    {
        _shuttingDown = true;
        base.OnShutdown();
    }
}
