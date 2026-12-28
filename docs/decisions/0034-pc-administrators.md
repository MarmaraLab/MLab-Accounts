# 0034: Windows administrators of selected PCs, and staff-only teacher PCs

- Status: Proposed
- Date: 2026-12-28
- Adds to ADR 0006 (the agent), ADR 0009 (roles) and ADR 0029 (who may sign in).

## Context

- A dashboard admin isn't an administrator in Windows. Whoever looks after the PCs needed a local administrator's
  password, which is the same on every PC installed from one USB stick, or Domain Admins, which is the whole domain.
- Anyone in the school could sign in to a teacher PC. It has no lab lockdown and no activity log.

## Options

- **An AD group in every PC's Administrators group.** Simple, but it's every PC or none.
- **Group Policy per room.** PCs would need an OU per room, moved whenever a PC moves.
- **The server tells each PC who its administrators are.** Chosen: the agent already does the same for who may sign in.

## Decision

- **An admin gives a member of staff the right** on single PCs, on rooms (also for PCs that join the room later) or
  everywhere, at the person (Personel) or at the PC. Students can't have it.
- **It takes a session with a second factor**, like remote commands (ADR 0032), since it's worth as much. Changes are recorded.
- **The agent (0.16.0) adds them to the PC's Administrators group** with their own domain account, and takes out again only those
  it added. An account is taken from the joined domain only, never a local one of the same name. Uninstalling the agent takes
  them out.
- **Teacher PCs let only staff sign in**, by the same right as general PCs: teachers, PC admins, account admins and the PC's
  administrators. Agents from 0.14.0 do this.

## Consequences

- Windows asks an administrator to confirm, without a password, before a program gets the rights.
- An administrator of a PC can stop the agent there and read what the PC holds: the room's Veyon key on a teacher PC, the
  classroom code's secret on a lab PC. Windows can't prevent that. So it's for few people and few PCs.
- They get nothing on the server, in the domain or on `H:`.
- Someone signed in when it changes keeps what they had until they sign out. A PC that's off changes when it's back.
- Whoever was an administrator could have left another way in. If that's a concern, reinstall the PC.
- On lab PCs their profile is still deleted at sign-out.
