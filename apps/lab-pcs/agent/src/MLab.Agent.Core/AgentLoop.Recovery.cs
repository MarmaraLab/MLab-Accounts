using Microsoft.Extensions.Logging;

namespace MLab.Agent.Core;

/// <summary>Windows' recovery environment off on lab PCs (ADR 0023): from the sign-in screen, anyone could
/// reset the PC with it, which brings it back without the domain, the agent or its name.</summary>
public sealed partial class AgentLoop
{
    private Task? _recoverySet;
    private bool _recoveryWanted;
    private DateTimeOffset _nextRecovery = DateTimeOffset.MinValue;

    /// <summary>How often it's looked at again: Windows' large updates turn it back on.</summary>
    public TimeSpan RecoveryEvery { get; init; } = TimeSpan.FromHours(1);

    void RunRecovery(AgentConfig? cfg, DateTimeOffset now, CancellationToken ct)
    {
        if (_recoverySet is { IsCompleted: true } done)
        {
            _recoverySet = null;
            if (done.IsCompletedSuccessfully)
            {
                _state.RecoveryOff = !_recoveryWanted;
                _dirty = true;
                AddEvent(AgentEvent.Create(_recoveryWanted ? "recovery-on" : "recovery-off", now));
            }
            else if (!ct.IsCancellationRequested)
            {
                var error = done.Exception?.GetBaseException().Message ?? "canceled";
                log.LogWarning("Couldn't change Windows' recovery environment: {Error}", error);
                Report("recovery", AgentEvent.Create("error", now, ("what", "change the recovery environment"), ("error", error)), now);
                _nextRecovery = now + ApplyRetry;
            }
        }
        // Not while Windows' own files are being changed.
        if (cfg is null || _recoverySet is not null || _updateGet is not null || _languageSet is not null || ct.IsCancellationRequested) return;
        var wanted = !cfg.RecoveryOff;
        if (wanted == _recoveryWanted && now < _nextRecovery) return;
        // One that was off before the agent came stays off.
        if (wanted && !_state.RecoveryOff) return;
        (_recoveryWanted, _nextRecovery) = (wanted, now + RecoveryEvery);
        if (Get<bool?>(() => p.Recovery.IsOn(), null, "read the recovery environment's state") is not { } on) return;
        if (on != wanted) _recoverySet = Begin(async () => { await p.Recovery.SetAsync(wanted, ct); return true; });
        else if (wanted)
        {
            _state.RecoveryOff = false;
            _dirty = true;
        }
    }
}
