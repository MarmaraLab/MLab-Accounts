# 0002: Auth backend

- Status: Accepted (2026-12-11)
- Date: 2026-12-11

## Context

We need one account per student (and staff) for every school system. Most students are minors.
The systems that will depend on these accounts:
- **Windows 11 Pro lab PCs**: logon, management, revert-to-boot, screen monitoring
- **personal files opened directly from the PCs as a drive**
- web apps and dashboards
- later, if the school agrees, **school Wi-Fi via 802.1X**, replacing MAC whitelisting

The server will be on-site at the school, on a 6 GB machine shared with other services. It's
self-hosted and open source, and the auth stack should use about 1 GB of RAM or less.

Options considered, in the order they were evaluated:

- **Firebase Auth or another hosted provider:** rejected. It can't be self-hosted, ties every
  deployment to a vendor account, and puts minors' data on third-party, foreign infrastructure.
- **Our own auth on our own database:** rejected for the core. Logins, sessions, tokens and
  lockout are where home-made systems get breached.
- **Keycloak / Authentik:** too heavy (about 1.25 GB per instance / 2 GB minimum).
- **Zitadel** (trialled, `spikes/idp-trial/`): good for web-only use. It has a Turkish UI and a
  native forced first-login change, but it only speaks OIDC/SAML. It can't do Windows logon,
  file shares, LDAP or RADIUS.
- **Kanidm** (trialled, `spikes/idp-trial/`): tiny, with RADIUS and Linux PC login built in. But
  it has no Windows logon, and SMB file shares need NT hashes or Kerberos, which it doesn't
  provide. Its UI is English only, and it has no forced first-login change.
- **Samba AD + Authelia** (trialled, `spikes/samba-ad-trial/`): covers every consumer above. See
  the results below.

## Decision

- **Samba AD DC** (open-source Active Directory) is the directory and the source of truth for
  passwords. It provides:
  - Windows domain logon on the lab PCs
  - SMB home drives (`H:`)
  - "must change password at next logon" for the slip flow
  - Group Policy
  - LDAP/Kerberos for our tools
  - later, FreeRADIUS on top for Wi-Fi with the same password
- **Authelia** is the OIDC provider for web apps. It reads users and groups from AD, shows a
  Turkish UI (`tr-TR`), and exposes `class` / `student_number` / `groups` claims.
- **Our school registry service** owns students, classes and school years, the e-Okul import,
  password slips and teacher-scoped resets. It writes into AD over LDAPS and creates the home
  folders over SMB, using a delegated service account limited to the student OUs.

### Trial evidence (2026-12-11, Ubuntu 26.04 / Samba 4.23.6 / Authelia 4.39.28, 1 CPU each)

- Registry over LDAPS: 30 students in 0.8 s, each with a slip password, must-change, class
  attributes, class group and `H:` drive. Bare student numbers work as usernames, and Turkish
  names round-trip.
- A Windows 11 Pro laptop joined the domain. A student logged on with the slip password, was
  forced to change it (Kerberos `kpasswd`), got `H:` mapped automatically, and saved a file that
  arrived owned by them. Other students' folders and the share root listing are denied.
- Authelia OIDC: the app received plain `name`, `preferred_username`, `groups`, `student_number`
  and `class` claims. 28 simultaneous logins completed in 0.96 s.
- RAM: DC about 225–245 MiB, Authelia about 45–80 MiB.

## Consequences

- Easier:
  - the lab PCs work as Windows expects, with no custom credential provider
  - files follow the student to any PC and survive revert-to-boot
  - one password for PC, files, web and, later, Wi-Fi
  - standard tools (GPO, LDAP) are available to our own apps
- Harder:
  - Samba AD is serious infrastructure: DNS, backups (`samba-tool domain backup`), and ideally
    a second DC later
  - it runs best installed natively rather than in Docker (ADR 0003)
- Required:
  - **A proper TLS certificate for the DC.** Samba's auto-generated one is rejected by Go
    clients.
  - **Lab PC DNS designed for IPv6.** Router-advertised IPv6 DNS broke the domain lookup; use
    the DC for both families, or NRPT rules in the image.
  - **GPO to disable machine account password changes** on revert-to-boot PCs.
  - **Management tools must allow the Domain firewall profile.**
  - A lockout policy and password settings sized for students.
  - Physical security and disk encryption for the server: AD stores NT hashes.
- First login must happen where a password change is possible: the Windows logon screen, or a
  change page we provide. Authelia can't log in an account that is still flagged "must change".
- Windows Pro has no built-in reset-on-reboot (UWF needs Education/Enterprise), so revert-to-boot
  is our own or third-party.
