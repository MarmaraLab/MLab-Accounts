# 0006: Lab PCs: Veyon plus our own agent

- Status: Proposed
- Date: 2026-12-13

## Context

Lab PCs need:
- room control: lock screens, send messages, log off, restart, shut down
- screen monitoring
- cleanup between students
- the offline classroom unlock (ADR 0005)
- Wi-Fi that students can't turn off or switch

The PCs run Windows 11 Pro, are domain-joined, and are on the school Wi-Fi. Students are standard
users.

- **Veyon** is an established open-source classroom tool for Windows and Linux (GPL-2.0, regular
  releases). Its docs list the following:
  - Screen thumbnails, remote view and control, screen broadcast, lock screen and input, text
    messages, log off, reboot, shut down, and opening programs or websites. None is marked as a
    paid add-on.
  - Rooms and computers read from AD (by OU or group), and teacher access limited by AD group and
    room.
  - Key-file authentication: the private key stays with teachers, the public key goes on the PCs.
  - A REST WebAPI (disabled by default) for screenshots and the same features.
  - **The teacher's app connects to each PC** on TCP 11100. Screen broadcast needs the reverse
    direction, on 11400. There is no option for the PCs to connect out.
- By default, Windows lets standard users turn the Wi-Fi radio off, switch on airplane mode, and
  join any network. That includes a phone hotspot, which bypasses the school's filtering and our
  monitoring.
- Working rule: use proven products where they fit.

## Decision

### Room control and screen monitoring: Veyon

- **Where it's installed:** the Veyon service goes on every lab PC, and Veyon Master on teacher
  PCs.
- **Rooms:** one OU per room under `OU=LabPCs`, read by Veyon's LDAP integration.
- **Access:**
  - Authentication by key file. The private key is readable only by the teachers' AD group.
  - Access-control rules allow teachers only, and only for PCs in the room they're in.
- **Configuration:** Veyon's settings are kept on our server, and our agent applies them with
  `veyon-cli config import`. No PC is configured by hand.
- **Licensing:** Veyon is deployed next to our code and not linked into it, so its GPL-2.0 doesn't
  conflict with our AGPL-3.0.
- **Condition:** the school Wi-Fi must let teacher PCs reach lab PCs (TCP 11100, and 11400 the
  other way for broadcast). Test it at school before relying on it. If the Wi-Fi blocks
  device-to-device traffic, room control and monitoring move into our agent, which needs a new
  ADR.

### Our agent: `mlab-agent`

- **What it is:**
  - A C#/.NET 10 Windows service running as LocalSystem, in `apps/lab-pcs/agent/`.
  - One self-contained exe, installed by a GPO startup script.
  - Its settings come from `HKLM\SOFTWARE\Policies\MLab\Agent`, set by GPO.
  - It starts at boot without delay, so its startup pass runs before anyone can sign in.
  - At shutdown it takes Windows' pre-shutdown notice and closes the offline account (ADR 0005).
    The plain shutdown notice comes too late: by then the services behind local account changes
    are stopping too.
- **Its server:** the PC management server, `apps/lab-pcs/server/` (Python), on the school LAN.
  - **The agent always connects out.** Every 30 s it sends its status over HTTPS, and gets back
    its config and any commands. That works even where PCs can't reach each other.
    - Polling rather than a WebSocket: it's simpler on flaky Wi-Fi and enough for status and
      config. Live room control is Veyon's job.
  - **Authentication is Kerberos as the PC's own computer account.**
    - No enrolment step and no per-PC secret: disabling or deleting the computer in AD revokes it.
    - The server checks tickets against a keytab for its `HTTP/` service principal, using a
      proven GSSAPI library.
  - **Works without the server:** the agent keeps its last config, so the wipe, the Wi-Fi lock and
    the offline unlock keep working.
- **Local state:**
  - Stored in `C:\ProgramData\MLab`, readable only by SYSTEM and Administrators.
  - Secrets (the offline-unlock secret, the Wi-Fi key) are encrypted with machine-scope DPAPI.
- **Features:**
  1. **Status:** PC name, who is signed in, agent version, Wi-Fi state, and whether offline mode
     is on.
  2. **Profile wipe** (below).
  3. **Offline unlock** (ADR 0005).
  4. **Wi-Fi lock** (below).
  5. **Veyon configuration** (above).

### Profile wipe

- **When:** at startup and after each logoff, including the logoff at shutdown.
- **What's deleted:** the profiles of the joined domain's accounts that aren't signed in, plus
  the offline account's profile.
- **How:** through Windows' own profile API (WMI `Win32_UserProfile.Delete`).
- **Never touched:**
  - local accounts and system profiles
  - profiles from any other domain, or from an earlier Windows install. The agent reads the joined
    domain's SID locally from the LSA, so this works while the DC is down.
  - a configurable keep list (for admins)
- Students are standard users, so almost everything they change lives in their profile. A
  profile wipe covers that. A full revert-to-boot (VHDX differencing disks, which Pro supports) is
  for later, in its own ADR.
- **Desktop and Documents are redirected to `H:` by GPO**, so files saved there survive the wipe.
  To trial with Samba's GPO tooling.

### Wi-Fi lock

- **Goal:** a standard user can't turn the Wi-Fi off, turn on airplane mode, or join another
  network. Changing any of this needs an admin, so UAC asks for an admin password.
- **The layers, all applied by the agent unless noted:**
  1. **A machine-wide profile for the school network** that connects before sign-in. Students
     can't delete it or read its key; both need admin.
  2. **A WLAN filter** that allows only the school network name(s) and denies every other
     network. Other networks, phone hotspots included, are hidden and refused. Changing filters
     needs admin.
  3. **GPO hides the toggles**, as tested on 24H2:
     - Quick Settings is removed entirely (`DisableControlCenter`). This is user policy, applied
       through loopback processing, so it doesn't reach local accounts.
     - Settings hides the Wi-Fi and airplane-mode pages (`SettingsPageVisibility`).
     - The sign-in screen loses its network button (`DontDisplayNetworkSelectionUI`).
  4. **A watchdog.** If the radio is switched off, airplane mode comes on, or the PC drops off
     the school network, the agent turns the radio back on and reconnects. It reports each event.
     This covers whatever the UI still allows, and hardware Wi-Fi keys.
     - It reacts to Windows' WLAN notifications at once: the radio is back on in under a second,
       and Windows reconnects about 1–4 s later.
     - A problem that lasts is retried after 2, 4, 8 and then every 15 s.
- **Admin work:** a "maintenance" command from the server pauses the watchdog on one PC.
- **Planned: an admin tool on the PC.** With the toggles gone, an admin at the PC needs another
  way to manage its Wi-Fi.
  - It ships with the agent but has no Start menu entry, so students don't come across it. It
    needs admin rights anyway.
  - It talks to the service over a channel only administrators can open, such as a named pipe
    with an Administrators-only ACL.
  - It shows the status, pauses the lock, and switches the network.
  - To build later.
- **Not covered:**
  - Physically unplugging a USB Wi-Fi adapter.
  - Phone USB tethering, which shows up as a new network adapter. Block it with device
    installation policy (deny new devices of the Net class). To trial.

## Consequences

- Room control and monitoring come from a mature tool instead of months of our own work. Our agent
  stays small.
- Each PC runs two things, Veyon and our agent, both deployed by GPO.
- Veyon's teacher side is a desktop app. Our web dashboard could later front Veyon's WebAPI.
- **Screen monitoring of minors needs written rules agreed with the school:**
  - live view only, with no recording
  - only during lessons, and only by teachers of that room
  - students told about it in the school's privacy notice
- The server needs a service account, an SPN and a keytab, created by the bootstrap script.
- Kerberos needs PC clocks within 5 minutes of the DC. Domain time sync covers that, once the DC
  serves signed NTP (ADR 0005).
- A wrong Wi-Fi lock can cut a PC off the network. On the trial laptop, the first test must allow
  the network it's actually on.
- Still open: Veyon's Turkish UI, the teacher PC setup, and how teachers are matched to rooms
  (needs staff accounts, ADR 0001).
