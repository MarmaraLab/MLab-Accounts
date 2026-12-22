# 0006: Lab PCs: Veyon plus our own agent

- Status: Accepted (2026-12-20)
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
  PCs. The agent installs both from Veyon's own installer on the server, at the version the server
  pins (ADR 0014).
- **Rooms:** the rooms on our server (`mlab-pcs assign`), sent to teacher PCs as Veyon's room
  list (see "Teacher PCs and the room list"). An earlier draft read one OU per room with Veyon's
  LDAP integration. One list on our server means no OUs to keep in step with the rooms, and no
  directory credentials on teacher PCs.
- **Access:**
  - Authentication by key file, with **one key pair per room** (agent 0.9.0). The server makes
    each room's pair and keeps it in its database. The room's lab PCs trust the public half
    (`room-<room>`), and the room's teacher PC gets the private half, readable on that PC by one AD
    group only (`MLAB_PCS_VEYON_KEY_GROUP`, such as MLab Teachers). Master uses the one private key
    it can read.
  - A leaked key opens one room. `mlab-pcs rooms veyon-key <room>` replaces the pair, and every PC
    of the room has the new one at its next check-in.
  - Keys in `MLAB_PCS_VEYON_KEYS_DIR` are trusted by every PC: the server's own key for screens in
    the dashboard (ADR 0013).
  - Tested on the trial (2026-12-20): lab-1's key opened the laptop, another room's key was refused
    (under its own name and under lab-1's), and as a teacher PC the laptop got lab-1's private key,
    readable by MLab Teachers and Administrators, which it lost again as a lab PC.
  - Access-control rules allow teachers only, and only for PCs in the room they're in.
- **Configuration:** Veyon's settings are kept on our server, and our agent applies them with
  `veyon-cli config import`. No PC is configured by hand.
  - Veyon's own default is logon authentication, where the teacher types a Windows password for
    each PC. The config must set key-file authentication: `"Authentication": {"Method": "1"}`, as
    a string. Given the number 1, Veyon left the method empty.
  - The server's teacher keys are the whole set: the agent deletes the PC's public keys and
    imports the server's each time they change, so a key the server drops leaves every PC.
  - Tested on the trial (2026-12-13) with Veyon 4.11.7: the agent applied the config and key, and
    Master on a Linux desktop showed the laptop and opened a remote view.
- **Licensing:** Veyon is deployed next to our code and not linked into it, so its GPL-2.0 doesn't
  conflict with our AGPL-3.0.
- **Condition:** the school Wi-Fi must let teacher PCs reach lab PCs (TCP 11100, and 11400 the
  other way for broadcast). Test it at school before relying on it. If the Wi-Fi blocks
  device-to-device traffic, room control and monitoring move into our agent, which needs a new
  ADR.
- **In the dashboard too:** ADR 0013 shows screens and the screen lock in the dashboard, through
  Veyon's WebAPI on the server.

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
  2. **Profile wipe and shared-folder cleanup** (below).
  3. **Offline unlock** (ADR 0005).
  4. **Wi-Fi lock** (below).
  5. **Veyon configuration** (above).
  6. **Desktop wallpaper** (below).
  7. **Windows language** (below).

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
  profile wipe covers that, and the shared-folder cleanup (below) covers the rest. A full
  revert-to-boot (VHDX differencing disks, which Pro supports) is for later, in its own ADR.
- **Desktop and Documents are redirected to `H:` by GPO**, so files saved there survive the wipe.
  - Tested on the trial (2026-12-13): a file a student saved on the Desktop was on the server
    after sign-out, and back on their Desktop at the next sign-in, after the wipe.
  - Samba's tools can't write folder redirection settings, so the deployment writes the GPO's
    `fdeploy1.ini` into SYSVOL itself. The steps are in the trial README.
  - Every sign-in on a lab PC is a first sign-in, because profiles are wiped. Windows always
    applies policy synchronously then, which folder redirection needs.
  - **The home share turns client caching off** (`csc policy = disable`). Otherwise Windows keeps
    an Offline Files copy of the redirected folders under `C:\Windows\CSC`, outside the profile,
    where the wipe doesn't reach. On the trial, the Group Policy that turns Offline Files off
    didn't stop this: the service still started and cached at the student's sign-in.
  - Domain Admins are excluded from the GPO. They have no home folders.

### Shared folders

- **The gap:** a standard user can write to a few places outside their profile, and what they
  leave there survives the profile wipe. On a stock Windows 11 24H2 laptop, about 100 of 14,000
  folders let a standard user create files or folders:
  - the top level of `C:\`, `ProgramData` and many of its subfolders, and `C:\Users\Public`
  - `C:\Windows\Temp`, the recycle bins, and the Task Scheduler and print spooler stores

  Scheduled tasks a student registers survive too.
- **Close:** the agent takes students' create rights off the top level of `C:\`, `ProgramData`
  and `Public`.
  - Only those folders' own entries change. What their subfolders inherit stays the same, so
    nothing below them is rewritten.
  - The original permissions are kept in the agent's state, and put back by `uninstall` or when
    the cleanup is turned off.
- **Sweep:** after each profile wipe, the agent walks the fixed NTFS drives in the background
  (about 4 s on the trial laptop). In every folder where students can create, it deletes what
  student accounts own.
  - A standard user can't give a file to another owner, so the owner says whose it is.
  - Links are deleted, never followed, even if a student swaps a folder for one while the sweep
    runs. The sweep runs as SYSTEM, and following a link there would let a student delete any
    file on the PC. So nothing goes by a path a student could redirect:
    - a path is opened with `OBJ_DONT_REPARSE`, which fails if any folder on the way is a link;
    - the owner is checked again on the handle that deletes;
    - what's inside a folder is listed and deleted through handles, never by path.
  - Everything is opened for backup, with the backup and restore privileges SYSTEM holds. So a
    student can't lock the agent out of their files, and no owner or permission is ever changed.
  - Skipped: the profiles (the wipe handles those), the Task Scheduler and print spooler stores,
    the machine key stores, and large system folders students can't write to.
  - Files of signed-in students are left alone.
- **Scheduled tasks** that run as a student are removed through the Task Scheduler API.
- **Student** means:
  - an account of the joined domain with a RID of 1000 or more, not on the keep list
    (domain groups such as Domain Users have lower RIDs and never count);
  - or the offline account.
- **Config:**
  - `wipe.shared` turns the cleanup on (the default) or off. Turning it on takes effect at the
    next wipe.
  - `wipe.keepPaths` lists folders the cleanup leaves alone, for software that needs them.
  - `mlab-agent sweep` lists what the cleanup would delete on a PC, without deleting anything.
    Run it on each new PC image first.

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
       through loopback processing, so it doesn't reach local accounts such as the offline
       account. Windows reads it only per user: the same value set machine-wide had no effect
       for a local account on the trial. The offline account still has the WLAN filter and the
       watchdog.
     - Domain Admins are excluded from the GPO's user part (security filtering), so they keep
       Quick Settings.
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

### Desktop wallpaper

- **One school wallpaper on every lab PC, which students can't change.**
- **How it's set:**
  - The image is a JPEG on the server (`MLAB_PCS_WALLPAPER`, at most 20 MiB). The config carries
    only its SHA-256.
  - When the hash changes, the agent downloads the image from the server (Kerberos, like the
    check-in), checks the hash, and puts it at `C:\ProgramData\MLab\Wallpaper\wallpaper.jpg`.
    The folder is readable by everyone and writable only by SYSTEM and Administrators.
  - Without a server image, the agent puts Windows' own default image there, so the path never
    points at a missing file, which would give a black desktop.
- **How it's locked:** the lab PC GPO's Desktop Wallpaper policy (user policy through loopback)
  names that path. The policy also stops students changing it.
- **When it shows:** from the next sign-in after the download, which is every student's next
  sign-in, since profiles are wiped.
- **Not covered:** the offline account (a local account gets no domain policy) and admins, who
  are excluded from the GPO.
- **Not possible on Pro:** replacing the first sign-in screens ("Hi", "We're getting things ready")
  or setting the lock screen image by Group Policy. The first needs patched system files; the
  second needs Enterprise or Education.

### Windows language

- **Every PC, lab and teacher, in the school's language** (`MLAB_PCS_LANGUAGE`, e.g. `tr-TR`;
  agent 0.8.0). Empty leaves PCs as they are.
- **How it's set:** once per change, the agent runs Windows' own cmdlets as SYSTEM:
  `Install-Language` (from Windows Update, so the first run takes minutes and needs the
  internet), then the system display language, the locale for non-Unicode programs, the region,
  and SYSTEM's settings copied to the sign-in screen and to new profiles
  (`Copy-UserInternationalSettingsToSystem`). A failure is retried later.
- **Never switched while an update waits for its restart** (agent 0.9.3). A precaution, to keep
  the switch apart from servicing: installing a language makes Windows Update install the month's
  cumulative update again, for the new language. It was built because test VMs stopped booting
  (2026-12-21), but the language wasn't the cause: see "Credential Guard in test VMs" below. The
  agent works in two steps, each only when Windows Update has
  nothing installing, nothing waiting for a restart and nothing left to install (optional updates
  and antivirus definitions don't count), and asks again every 30 minutes otherwise:
  1. Install the language. The update it brings waits for the PC's next restart.
  2. After that restart, switch, and hold Windows Update (its own pause, the one Settings sets)
     until the restart that applies the switch; the agent lifts the pause at its first start
     after it, and it runs out by itself after 7 days.

  So a PC needs two ordinary restarts to be fully in the language; the agent never restarts a
  PC itself. Once started, the install has no time limit: stopping it part way could cut
  servicing off. A PC installed from media in the school's language needs neither step.
- **Who gets it:** every new profile, which means every student at every sign-in, since profiles
  are wiped. Existing profiles, such as a local admin's, keep their own language.
- **When:** fully after the next restart; new profiles get it at once.
- **Not undone:** clearing the setting, or uninstalling the agent, leaves the language as it is.
- **Why not Group Policy:** a GPO can't install a language, set the system locale or set new
  profiles' formats, and a Local Experience Pack alone isn't enough for the system language.
  Tested on the trial laptop (en-GB to tr-TR, 2026-12-19).

### Credential Guard in test VMs (found 2026-12-22)

Windows 11 Enterprise and Education turn Credential Guard on by themselves once a PC joins a
domain, and it starts Windows' hypervisor at a later restart. In our KVM test VMs, which passed the
host CPU's virtualization through, that restart ended in Automatic Repair, whatever else had
been installed. Two broken VMs, one still in English and one already in Turkish, booted unchanged
once `vmx` was hidden from the VM's CPU (and Hyper-V's `evmcs` turned off). So joined Windows
VMs on such a host need both. This is a limit of nested virtualization there, not of the agent,
the GPOs or the update; the trial laptop, joined and on Education, restarts normally.

### Teacher PCs and the room list (tested 2026-12-14)

A teacher's PC runs the same agent, marked with `mlab-pcs role teacher <PC>` and assigned to its
room like the others. It gets:
- **No lab lockdown:** no offline account, profile wipe, shared-folder cleanup or Wi-Fi lock.
- **Veyon Master's settings:** a JSON file on the server (`MLAB_PCS_VEYON_MASTER_CONFIG`), merged
  section by section over the lab PCs' Veyon config. The example opens Master in Turkish, on the
  teacher's own room only, and turns off screenshots, Wake-on-LAN, remote log-in, user
  identification and "install updates and shut down".
- **The room list:** every room and its PCs, in Veyon's own format (`BuiltinDirectory/
  NetworkObjects`). PCs in no room are listed under "Atanmamış bilgisayarlar", so a new PC shows
  up before anyone assigns it.
  - A PC's address is the one it last checked in from, if that was within the hour. Otherwise
    it's the PC's DNS name, because a Wi-Fi address may have moved to another PC by then.
  - Each room and PC has a fixed ID derived from its name. Veyon remembers ticked rooms by these
    IDs. In Veyon's source, a PC added to a ticked room arrives ticked.
  - The agent writes the list with `veyon-cli config import` and doesn't restart Veyon. Master
    reads the list again by itself every 60 s. The list has its own version, apart from the
    Veyon config's, so a PC changing address never restarts the service.

Veyon's `config import` merges into the existing config. The agent now runs `config clear` first,
so the server's file is the whole config. Without it, a teacher PC set back to a lab PC kept
Master's disabled features, which Veyon's service refuses as well. The running service keeps its
config until the restart that follows the import.

Tested with agent 0.6.0 on the trial laptop:
- set to teacher: the room list, Turkish UI and Master settings arrived in one check-in;
- set back to lab: the list was emptied, the Master settings and disabled features were gone,
  and the key authentication stayed;
- Veyon Master in Docker, kept in step by `spikes/samba-ad-trial/veyon-master/sync-rooms.sh`,
  listed a PC newly assigned to its room within 30 s, without a restart.

Not covered yet:
- How the teacher's private key reaches teacher PCs: settled with room keys (above), agent 0.9.0.
- The Turkish wording. Veyon's own translation is used until ours is agreed.
- Access rules by room run on the lab PC, which would then need the room list too.
- Matching teachers rather than PCs to rooms needs staff accounts (ADR 0001).

### Windows 11 Education (tested 2026-12-14)

Pro covers everything above. If the school licenses Windows 11 **Education** (not "Pro
Education", which is Pro), a further GPO adds:
- the school image on the lock screen and behind the sign-in box;
- diagnostic data fully off, where Pro's minimum is "required";
- Microsoft's suggested apps, tips and Spotlight off;
- no Windows text at first sign-in, with Custom Logon. Every student sign-in is a first sign-in,
  because of the profile wipe.

It also brings App-V, a possible second package type for apps (ADR 0007). Custom Logon and the
App-V client are Windows features that must be turned on per PC. The agent should do that when
it finds it's on Education. The trial is in `spikes/samba-ad-trial/README.md`, round 6.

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
- Still open: Veyon's Turkish UI, and how teachers are matched to rooms (needs staff accounts,
  ADR 0001).
