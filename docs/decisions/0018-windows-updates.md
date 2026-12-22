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
  So with a month's wait, an update is about to be replaced, or already is, on the day it's released.

## Options

| Option | For | Against |
| --- | --- | --- |
| **The agent installs released updates** | Same test PCs and dashboard as ADR 0017; works on Pro and Education | We write it |
| Windows' own deferral policies | No code; Windows does the work | Days only, no approval; Windows picks when to install |
| WSUS | Made for approvals | Needs a Windows Server and much disk; Microsoft no longer develops it |

## Decision

**A group policy turns automatic updates off on lab and teacher PCs, and the agent installs the
updates the server has released.**

### The setting

On the dashboard, for admins, recorded as a change:

- **Automatic, after a month (the default):** an update is released to every PC 30 days after the
  server first heard of it. An admin can release it sooner, or hold it.
- **Wait for approval:** nothing is released until an admin does it. The dashboard shows how long the
  oldest security update has been waiting.

In both modes:

- **Test PCs get an update at once.** They're the same ones as for the agent.
- **If it fails on a test PC,** or that PC hasn't checked in a day after the restart, the update is held
  and the dashboard says so. The next month's update starts its own 30 days.

### Replaced updates

- The agent also asks Windows for updates that a newer one replaces. Otherwise the 30-day-old update
  would never be found, and "after a month" would install nothing, ever.
- Microsoft can withdraw a replaced update. So in the automatic mode, a PC that has gone 60 days without
  a cumulative update gets the newest one that has been out for 7 days and isn't held.

### On the PC

- **Installing:** only while nobody is signed in, one PC job at a time (app, language, agent, update).
- **Restarting:** at the PC's next restart, or by the agent outside lesson hours with nobody signed in.
- **Downloads** come from Microsoft, and PCs on the same network share them (Delivery Optimization).
- **Never through this:** drivers and yearly versions (such as 26H2). The version is pinned by policy.
- **Always at once:** antivirus definitions.
- **If the server can't be reached,** the last released list stays in force.

## To test before building on it

1. With automatic updates off by policy, the agent can still search, download and install.
2. Antivirus definitions still arrive.
3. A replaced update is found and installs.
4. An ordinary shutdown finishes a waiting update.

## Consequences

- **PCs run up to a month behind on security fixes.** That's the price of the wait. An urgent fix needs
  an admin to release it.
- **A bad update isn't undone automatically.** One that stops a PC from booting takes the agent with it,
  so that PC needs a visit. The test PCs are the protection: pick at least one of each model.
- **With no test PCs, the month is only a delay.** The dashboard warns when none are picked.
- **If the agent stops working on a PC, so do its updates.** The dashboard shows PCs that are behind.
