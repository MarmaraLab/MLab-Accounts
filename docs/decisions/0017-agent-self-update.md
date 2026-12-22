# 0017: The lab PC agent updates itself

- Status: Accepted
- Date: 2026-12-22

## Context

- **A new agent version means running `mlab-agent install` on every PC,** at the PC or over SSH. For
  a school of lab PCs that's a day's work per fix, and after the project's author leaves, nobody may
  do it.
- **The agent runs as SYSTEM and is the only way we reach a PC.** A version that can't start, or
  can't check in, can't be replaced remotely: each PC then needs a visit. So the update has to undo
  itself, and a bad version must not reach every PC at once.
- **The path is there already:** agents fetch installers from the PC server by SHA-256, over HTTPS
  with Kerberos, and run them as SYSTEM (ADRs 0007 and 0014). `bootstrap.sh` builds the agent.

## Options

| Option | For | Against |
| --- | --- | --- |
| **The agent replaces itself, and the old version watches the new one** | No new parts; undoes itself; the server decides who gets it | We write and test the swap |
| As an app in the catalog (`mlab-agent install`) | Almost no code | The installer stops the agent that started it; nothing undoes a bad version |
| A GPO startup script | Standard Windows | Needs a file share, only at startup, no staged rollout, no undo |
| A separate updater service | Can always replace the agent | A second service to keep updated itself |

## Decision

**The agent replaces itself with the version the server offers.**

### Who gets a version, and when

- **`bootstrap.sh` puts the agent it built where the server hands it out** (`MLAB_PCS_AGENT`). That
  alone updates no PC.
- **First the test PCs, then everyone.** An admin picks test PCs; they get a new version at once.
  The others get it when an admin **releases** it. Releasing covers that one file: the next version
  starts with the test PCs again. Both are recorded as changes.
- **Only a newer version is installed.** An agent never goes back to an older one because the server
  says so: to undo a released version, build a newer one.
- **Lab and teacher PCs alike.**

### On the PC

1. **Download in the background,** to a folder only SYSTEM and Administrators can open. The SHA-256
   must match, and the new exe must run and give the expected version.
2. **Wait for a quiet moment:** nobody signed in, not in offline mode, no app, language or clean-up
   running, and the last check-in worked.
3. **The old version does the swap.** It copies itself aside and starts that copy from a scheduled
   task, as SYSTEM, now and at every start of the PC until it's done. The copy stops the service,
   puts the new exe in place in one step, and starts it.
4. **The new version has 10 minutes to check in with the server.** If it does, the task goes away.
   If not, or if it doesn't start, the old exe goes back and reports why.
- **A power cut at any point** is picked up at the next start: by the task, which runs the old,
  working version.
- **After a failure** the PC tries that file again after 1 hour, then 6. After the third failure it
  leaves it alone until the server offers another one.
- **An `mlab-agent install` by hand** cancels an update in progress.

### Trust

- The server can already run any program as SYSTEM on every PC (ADR 0007), so this gives whoever
  controls it nothing new. The exe isn't code-signed; a signature checked by the agent would only
  help with a key kept off the server.

## Consequences

- **A fix reaches every PC with `git pull`, `bootstrap.sh` and one release.** The PCs that are off
  get it when they're next on and nobody is signed in.
- **Version 0.10.0 has to be installed by hand:** older agents ignore the offer.
- **The check-in is the only proof asked for.** A version that checks in but breaks something else
  is what the test PCs are for.
- **A server outage in those 10 minutes** undoes a good update, and the PC tries again later.

## Tested (2026-12-22, on test VMs)

- **0.10.0 to 0.10.1:** 17 seconds from the offer to the hand-over; no agent for about 2 seconds. Only the
  test PC took it.
- **A build that never checks in,** with the PC's power cut two minutes in: the task went on after the
  restart, put the old version back 10 minutes later, and the server got `agent-update-failed`.
