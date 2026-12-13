using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Logging.EventLog;
using Microsoft.Extensions.Options;

namespace MLab.Agent.Windows;

/// <summary>
/// The event log provider, except that a failed write is dropped. At shutdown Windows stops the
/// event log service at the same moment it tells the agent to stop, and the plain provider then
/// throws on every write ("The interface is unknown"). That exception once ended the shutdown
/// pass before the offline account was closed.
/// </summary>
internal sealed class SafeEventLogProvider(IOptions<EventLogSettings> settings) : ILoggerProvider, ISupportExternalScope
{
    readonly EventLogLoggerProvider _inner = new(settings);

    public ILogger CreateLogger(string categoryName) => new Logger(_inner.CreateLogger(categoryName));

    public void SetScopeProvider(IExternalScopeProvider scopeProvider) => _inner.SetScopeProvider(scopeProvider);

    public void Dispose() => _inner.Dispose();

    sealed class Logger(ILogger inner) : ILogger
    {
        public IDisposable? BeginScope<TState>(TState state) where TState : notnull => inner.BeginScope(state);

        public bool IsEnabled(LogLevel logLevel) => inner.IsEnabled(logLevel);

        public void Log<TState>(LogLevel logLevel, EventId eventId, TState state, Exception? exception,
            Func<TState, Exception?, string> formatter)
        {
            try
            {
                inner.Log(logLevel, eventId, state, exception, formatter);
            }
            catch (Exception)
            {
                // Nowhere left to report it.
            }
        }
    }
}
