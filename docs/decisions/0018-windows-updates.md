# 0018: Windows updates wait for a release

- Status: Accepted
- Date: 2026-12-22

## Context

- **Windows installs updates when it likes.** A bad one would reach every lab PC in the same week, and
  a restart can land in a lesson.
- **Nobody may be looking after the system in a few years.** If every update waited for a person, the
  PCs would one day stop getting security fixes.
- **The agent has what's needed:** it runs as SYSTEM, knows when nobody is signed in, and ADR 0017 has
  test PCs and a release step.
- **Windows updates are monthly and cumulative.** The next one replaces the last after 28 or 35 days.
  Windows then offers
  only the new one: a fresh Windows of September 2026 was offered December's, not October's or November's.
  A wait of a full month would often end after the update is gone.

## Options

| Option | For | Against |
| --- | --- | --- |
| **The agent installs released updates** | Same test PCs and dashboard as ADR 0017; works on Pro and Education | We write it |
| Windows' own deferral policies | No code; Windows does the work | Days only, no approval; Windows picks when to install |
| WSUS | Made for approvals | Needs a Windows Server and much disk; Microsoft no longer develops it |

## Decision

**The agent turns Windows' automatic updates off on lab and teacher PCs, and installs the updates the
server has released.** It sets the policies itself, not a GPO: a PC whose agent can't do this yet keeps
updating itself. Uninstalling the agent, or switching this off on the server, gives updates back to
Windows.

### The setting

On the dashboard, for admins, recorded as a change:

- **Automatic, after three weeks (the default):** an update is released to every PC 21 days after the
  server first heard of it. An admin can release it sooner, or hold it.
- **Wait for approval:** nothing is released until an admin does it. The dashboard shows how long the
  oldest security update has been waiting.

In both modes:

- **Test PCs get an update at once.** They're the same ones as for the agent.
- **If it fails twice on a test PC,** or that PC isn't back a day after the agent restarted it, the update is
  held and the dashboard says so. The next month's update starts its own wait.

### So that a PC can't wait forever

- Microsoft sometimes puts out an extra update between two monthly ones, which replaces the waiting one and
  starts the wait again. So in the automatic mode, a PC that has gone 60 days without a monthly update
  gets the newest one that has been out for 7 days and isn't held.

### On the PC

- **Downloading** ahead of time, whoever is signed in. **Installing** only while nobody is, one job at a time
  (app, language, agent, update).
- **Restarting:** at the PC's next restart, or by the agent outside lesson hours with nobody signed in.
- **The files** come from Microsoft, and PCs on the same network share them (Delivery Optimization).
- **Never through this:** drivers, optional updates and yearly versions (such as 26H2): an admin installs those.
- **"Check for updates"** in Settings is switched off: it would install everything.
- **The agent's language step** no longer waits for held updates.
- **Always at once:** antivirus definitions.
- **If the server can't be reached,** the last released list stays in force.

## Consequences

- **PCs run about three weeks behind on security fixes.** That's the price of the wait. An urgent fix needs
  an admin to release it.
- **A bad update can't be undone remotely.** Windows refuses to uninstall some monthly updates (December
  2026's: "permanent package"), and one that stops a PC from booting takes the agent with it. The test PCs are the protection: pick at least one of each model.
- **With no test PCs, the wait is only a delay.** The dashboard warns when none are picked.
- **Windows can restart a second time by itself.** In the test (2026-12-22), it finished the December update
  with its own restart 4 minutes after the agent's. Someone who signs in right after an update could be cut off.
- **If the agent stops working on a PC, so do its updates.** The dashboard shows PCs that are behind.
