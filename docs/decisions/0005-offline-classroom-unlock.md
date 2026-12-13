# 0005: Offline classroom unlock

- Status: Proposed
- Date: 2026-12-13

## Context

- Lab PCs log on against the DC over the school Wi-Fi (ADR 0003). If the Wi-Fi or the DC is
  down, nobody can log on.
- Windows can log users on offline from cached credentials, but only users who have logged on to
  that PC before. Revert-to-boot wipes that cache, so in practice an outage locks out every
  student.
- The lab PCs are on Wi-Fi, so wiring them to the server's switch isn't an option.
- ADR 0002 keeps the lab PCs on the stock Windows logon, with no custom credential provider.

We need a teacher to be able to open a room of PCs during an outage, for a limited time, without
handing out a password that keeps working afterwards.

## Decision

- **A shared offline account on every lab PC:** a local standard user (name configurable,
  default `ogrenci`), disabled while the PC can reach the DC.
- **Its password is a time-based code.** The lab PC agent (a Windows service, to be designed in
  its own ADR) does the following:
  - It enables the account after the DC has been unreachable for a few minutes. The check uses
    DC discovery and LDAP/Kerberos reachability, not a general internet test.
  - While offline, it sets the account's password to the current code at every step.
  - The code is TOTP (RFC 6238) from a per-lab secret, 6 digits, with a **long step: 10 minutes
    by default, configurable.** A 30-second step is too short for a teacher to read a code out
    and a room to type it, because a Windows account holds only one password at a time.
  - **A fixed prefix goes in front of the code** (default `Lab`, so `Lab493817`). Domain password
    policy also applies to local accounts on member PCs, and a bare 6-digit code fails Samba's
    default complexity and length rules. To confirm on the trial laptop.
- **The teacher gets the code from either of these:**
  - **An authenticator app on their phone**, enrolled once from a QR code (an `otpauth://` URI
    with `period=600`). It works with no network at all. Not every app honours `period`, so test
    which ones do before recommending one.
  - **The teacher dashboard**, when it can be reached. It shows the code and the time left in the
    current step.
- **One secret per lab (room)**, so a code for one room doesn't open another.
  - Created by the server.
  - Delivered to each PC by the agent while online, stored readable only by SYSTEM, kept outside
    what revert-to-boot wipes.
  - Rotated each term or when a teacher leaves. PCs pick up the new secret the next time they're
    online.
- **What the offline session can do:**
  - It's a local, non-admin session: no `H:` drive, no domain resources.
  - Everything in it is wiped at reboot, like any session on a reverted PC.
  - A note on the desktop says files saved there won't be kept.
- **Back online:** when the DC is reachable again, the agent sets a random password and disables
  the account at the next logoff. It doesn't cut a running lesson short.
- **Audit:** the agent records each offline session (PC, start, end) and uploads the record when
  it's back online. The session can't be tied to a student, so it's logged as an offline session
  of that room.

### Considered and rejected

- **Cached domain logons only:** they cover only students who used that PC before, and
  revert-to-boot wipes them.
- **A fixed offline password:** once it leaks, it works forever.
- **An always-enabled shared account:** it would bypass identity and monitoring while the network
  is up.
- **A custom credential provider that checks the code itself:** it would accept the previous and
  next code, so standard 30-second authenticator apps would work. But it means native COM code in
  the Windows logon path, where one bug can lock out every PC, and ADR 0002 avoids that. It can
  replace the rotating password later if the long step proves awkward.

## Consequences

- Outages no longer stop lessons, and nothing has to change on the Windows logon screen.
- Depends on the lab PC agent, so it ships with it.
- **Codes are valid for a whole step.** A student who hears the code could reuse it for the rest
  of that step, but only on a PC that can't reach the DC. Brute force is limited by the local
  account lockout (Windows 11 defaults to 10 failed attempts, then a 10-minute lockout, per PC).
- A code read out just before a step ends may stop working. The dashboard and most apps show the
  time left, so the teacher can wait for the next code.
- PC clocks must be within a few minutes. Domain members sync with the DC while online, and drift
  while offline is small. A PC with a dead clock battery will reject codes.
- A PC that has never been online since it was imaged has no secret and no offline mode.
- Still open: which teachers get which labs' secrets. That needs staff accounts and roles
  (ADR 0001).
