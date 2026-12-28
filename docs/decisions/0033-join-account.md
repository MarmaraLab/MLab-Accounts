# 0033: An account that can only add PCs

- Status: Proposed
- Date: 2026-12-28
- Adds to ADR 0011 (service accounts) and ADR 0015 (joining PCs).

## Context

- `join.cmd` asked for `MLAB\Administrator` on every PC. That password controls the whole domain, and it was typed about 30 times
  on PCs students use. It's also long, because it's generated.
- Windows doesn't join a domain without an account, and shouldn't: without one, anyone on the network could take a lab
  PC's place, or have their own laptop trusted.
- Whoever makes a computer account in AD owns it, and may reset its password later. An account that adds every PC could
  therefore take over every PC.

## Decision

- `MLAB_JOIN_PASSWORD` in `deploy/.env` makes the account `MLAB\kurulum`. Its password is chosen, so it can be short (8 characters
  or more). Empty: no account, and one that exists is disabled.
- Its only right is to make computer accounts in `OU=LabPCs`, `OU=GeneralPCs` and `OU=TeacherPCs`.
- Every 5 minutes the DC gives PCs it added more than 10 minutes ago to Domain Admins and takes its rights on them away
  (`mlab-domain seal`).
- Reinstalling a PC under its old name (`-Rejoin`) still needs `MLAB\Administrator`.

## Consequences

- Whoever learns the password can add PCs under unused names, and take over one that joined in the last few minutes. A new PC
  is an ordinary lab PC to the PC server: it gets no room and no keys.
- Like any domain account, it can sign in to Windows on a lab PC. It has no `H:` and no role in the dashboard.
- The password can be changed any time in `.env`, followed by `bootstrap.sh`. PCs that have joined don't notice.
