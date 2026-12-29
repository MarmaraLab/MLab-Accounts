# MLab Accounts

A central authentication and identity service for a school's students (and probably
staff), plus the projects that sign in through it. The project is open source and
self-hosted, and any Linux machine should be able to run it with very little setup.

Planned systems that will depend on it:
- a custom lab PC login with revert-to-boot
- PC management
- personal file storage
- screen monitoring
- school Wi-Fi via 802.1X/RADIUS, replacing the school's MAC whitelisting, if the school agrees
- an offline classroom unlock: a teacher-issued, time-limited code that opens lab PCs when the
  network or DC is unreachable

These systems need more than web login (OIDC), so PC-login and RADIUS support are design
requirements. Students use the web apps both **inside and outside the school**, so the web side
needs a public entry point. The school network can't be relied on for inbound access.

## Status

ADRs 0001–0022, 0024–0030 and 0032–0037 are accepted, 0023, 0031, 0038 and 0039 are proposed.

1. **Student identity model**: ADR 0001, with ADR 0030: the username is the school number (item 30);
   class as yearly group membership, no email, word-based slips that must be changed.
2. **Auth backend**: Samba AD (Windows domain + SMB home drives) plus Authelia
   (web OIDC) plus our own school registry (ADR 0002). Validated end to end with a Windows 11 Pro
   laptop in `spikes/samba-ad-trial/`.
3. **Deployment and network access**: ADR 0003 (on-site server, AD realm `ad.<domain>`,
   public web entry via Cloudflare Tunnel pending school approval and a port 7844 test).
   - Approving Cloudflare is more than a yes. Since KVKK's 2024 changes it needs a signed KVKK
     standard contract, notified to the Authority within 5 business days, and Cloudflare may not
     offer one. The likely replacement is a self-run TLS-passthrough relay hosted in Turkey. That
     needs a new ADR.
   - Outside access to the dashboard is built (ADR 0022, item 22). Port 7844 works from the school (TCP, tested
     2026-12-24). The student data question (above) must be settled before real students can be reached through it.
     Nothing local depends on the tunnel.
4. **School registry**: ADR 0004 (accepted), in `registry/`.
5. **Offline classroom unlock**: ADR 0005: a shared local account whose password the
   lab PC agent rotates to a TOTP code with a long step. It depends on the agent.
6. **Lab PCs**: ADR 0006: Veyon for room control and screen monitoring (if the school
   Wi-Fi allows PC-to-PC traffic), plus our C# agent `mlab-agent` for profile wipe and
   shared-folder cleanup, the offline unlock, a Wi-Fi lock and status. It reports to a Python
   server in `apps/lab-pcs/`. A teacher's PC runs the same agent in teacher mode: Veyon Master's
   settings and the room list from the server, without the lab lockdown (agent 0.6.0).
   Windows 11 Education was tested on the laptop (2026-12-14). Its extra GPO,
   `spikes/samba-ad-trial/gpo/lab-pc-education.json`, sets the school image on the lock and sign-in
   screens, turns diagnostic data off and hides the first-sign-in screens. Agent 0.8.0 sets Windows'
   language on every PC (`MLAB_PCS_LANGUAGE`, `tr-TR`); 0.9.3 switches only when no update waits for a restart. Joined Windows test VMs need `vmx` hidden, or Credential Guard stops them booting (ADR 0006). Agent 0.9.0 brings a Veyon key pair per room:
   the room's lab PCs trust it, and its teacher PC gets the private half (tested 2026-12-20).
7. **Lab PC apps**: ADR 0007. The agent reports installed programs; the server matches
   them to winget's catalog, downloads and hash-checks installers, and every agent installs them
   silently. Tested with agent 0.5.0.
8. **Lab PC activity log**: ADR 0008. Sign-ins, apps opened and sites visited, per user,
   behind a master switch in the dashboard that's off until the school approves it (agent 0.7.0).
9. **Lab PC dashboard**: ADR 0009. A Next.js + shadcn/ui app in `apps/dashboard/`,
   built to static files that `mlab-pcs` serves, for teachers and admins. Sign-in is Windows
   (Kerberos); roles come from AD groups. Meant to move into a larger lab app later.
10. **Account management**: ADR 0010. The dashboard's Accounts section: teachers find
   a student and reset their password; account admins (a new AD group) import student lists,
   edit students, settle decisions and manage staff accounts (`name.surname`, never reused). The
   PC server passes `/api/accounts/...` on to `mlab-registry serve`, which listens on loopback
   only and holds the AD-write credentials. Tested on the trial (2026-12-19). Account admins can
   tick many students to reset, move, disable or re-enable them together.
11. **Server setup**: ADR 0011, in `deploy/`. Docker Compose with host networking
   (DC, registry, PC server, Authelia), one idempotent `deploy/bootstrap.sh` with one
   `deploy/.env`, an nftables firewall that allows the school subnets (`MLAB_LAN_SUBNETS`, plus
   `MLAB_WEB_SUBNETS` for the web ports only), an internal CA pushed to PCs by GPO, and nightly
   restic backups. It also builds the agent and the teacher program from the checkout, and with
   `MLAB_VEYON` fetches Veyon's pinned installer and gives the PC server Veyon's settings. It settles ADR 0003's open items. Built and run in a local test VM
   (2026-12-20); Let's Encrypt for the public names isn't built yet.
12. **Password sign-in**: ADR 0012. Teachers and admins can open the dashboard from
   their own devices on the school network: Authelia checks the password (and a second factor for
   whoever turned one on, item 26), and the PC server, an OIDC client, still reads roles from AD. School PCs keep the
   Windows sign-in. Tested on the trial (2026-12-20). Its page and changing passwords: item 24.
13. **Screens in the dashboard**: ADR 0013. "Ekranlar": a room's thumbnails, a live
   view of one PC (MJPEG) and its screen lock, through Veyon's WebAPI in a container next to the
   PC server, which signs in to PCs with the Veyon key. About 17 MB per watched PC (550 MB for a
   room of 30). Veyon Master stays for remote control. Tested on the trial (2026-12-20).
14. **Teacher program**: ADR 0014. `mlab-teacher` (`apps/lab-pcs/teacher-app/`): the
   dashboard in a Windows window (WebView2) that opens stock Veyon's control window for a PC; no
   Veyon fork. Windows only: Veyon has no macOS version, and our agent (which hands out the room
   keys) runs only on Windows. The agent installs Veyon (pinned: `MLAB_PCS_VEYON_INSTALLER`) on every
   PC and the program (`MLAB_PCS_TEACHER_APP`) on teacher PCs. On staff's own PCs it's downloaded
   from the dashboard and finds its server from the download (0.2.0). Tested on the trial (2026-12-20).
15. **How PCs find the domain**: ADR 0015. Each PC keeps the school's DNS and gets an NRPT rule
   for `ad.<domain>` (set by `deploy/pc/join-pc.ps1`, kept by the "MLab domain DNS" GPO); no
   DHCP change on the school network. `bootstrap.sh` makes a folder for a USB stick: `join.cmd` puts a PC that keeps
   its Windows on the domain, `leave.cmd` takes it off.
16. **Room actions**: ADR 0016. Ekranlar gets a bar for a whole room or the ticked PCs: lock and
   unlock, lock keyboard and mouse, a message, a website, a program from a list admins keep,
   sign out, restart and shut down, run by the PC server through Veyon's WebAPI and recorded in
   Değişiklikler. Admins pick the programs from the PCs' Start menus (agent 0.12.0). Message texts are kept 7 days. The WebAPI allows 40 connections; `mlab-teacher`
   0.3.0 has a "Veyon Master" button. Actions tested on VMs (2026-12-22).
17. **Agent self-update**: ADR 0017. From agent 0.10.0 on, PCs update themselves to the
   version `bootstrap.sh` built: test PCs first, then all once an admin releases it (Bilgisayarlar >
   Ajan güncellemesi, or `mlab-pcs agent`). A version that doesn't check in within 10 minutes is undone.
   Every agent change needs a new `<Version>`. 0.10.0 itself goes on by hand.
18. **Windows updates**: ADR 0018. With `MLAB_PCS_UPDATES` (on in `deploy/`), agent 0.11.3 turns Windows'
   automatic updates off and installs only released ones: test PCs at once, the others 21 days later or
   when an admin approves, by a setting in the dashboard (Güncellemeler). Held if a test PC fails.
19. **Installing Windows**: ADR 0019. `deploy/pc/make-usb.sh` makes a USB stick from Microsoft's
   normal ISO: Education without activation, the school Wi-Fi, a local admin and a "MLab - Kurulum" shortcut.
20. **Installing without anyone at the PC**: ADR 0020. The stick is needed only until the first
   restart, names come from a serial number list (`pcs.csv`), and with `MLAB_USB_ERASE_MODEL` a PC of
   exactly that model is erased after a 60-second countdown instead of Setup's disk page.
21. **Data volumes**: ADR 0021. `deploy/make-volumes.sh` divides a disk or RAID array into two LVM
   volumes: home folders (XFS) and, with `MLAB_STATE_DEVICE`, all of `/var/lib/mlab` (ext4). Docker,
   backups and the timers don't run while a volume is missing. When a RAID disk fails, admins see a warning on every dashboard page
   (`mlab_pcs/raid.py` reads `/sys/block`); steps in `deploy/README.md`.
22. **Dashboard from outside**: ADR 0022. `MLAB_PUBLIC_WEB` (off by default): `panel.<domain>` and
   `auth.<domain>` through a tunnel and nginx that already run on the server and aren't ours; `bootstrap.sh` only
   writes nginx's site file (`deploy/nginx/mlab.conf`). Password sign-in, staff only, no agents' API.
   Tested in a VM (2026-12-24), not through Cloudflare.
23. **Network identity**: ADR 0023 (proposed). The school's network ties each PC's address to its name, so the USB stick leaves the
   Wi-Fi off until "MLab - Wi-Fi" finds both in `pcs.csv`; `make-usb.sh --collect` builds that list from USB drives, and
   `MLAB_USB_SET_MAC` (off) gives PCs the list's addresses. Agent 0.13.1 turns Windows' recovery environment ("Reset this PC") off on lab PCs.
24. **Sign-in page**: ADR 0024. Our own page (`apps/dashboard`, `/giris/`) at Authelia's address, through a small nginx
   (`deploy/web/`, service `signin`); Authelia moved to the loopback and still checks passwords and codes. Its own page
   stays at `/?authelia=1` and answers while the PC server is down. A temporary password is replaced on the page, any other from
   the dashboard's user menu, by the PC server over Kerberos with the current password.
   Tested in a VM and live on the school's server (2026-12-24).
25. **Shared files**: ADR 0025. "Dosyalar" in the dashboard (`mlab_pcs/files.py`): admins upload files for anyone with the
   link, staff or admins, for a limited time. Public links are at `files.<domain>`, through our nginx site; files are only
   ever downloaded, never shown, and aren't in the backup. Tested in a VM (2026-12-25), not through Cloudflare.
26. **Own account**: ADR 0026. "Hesabım": photo, password and a second factor that's optional for everyone, admins
   included. Authelia lets the password through; the PC server refuses whoever turned a code on and didn't use it
   (`profile` table). It sets codes up through Authelia's API (`mlab_pcs/secondfactor.py`), reading the one-time code from
   Authelia's notice file. `MLAB_PCS_OIDC_MFA=admins` or `everyone` requires it. "Sunucu işlemleri", for those who are both a
   PC admin and an account admin: take a lost phone's code off, end sessions, repair home folders. Tested in a VM (2026-12-25).
27. **Student records**: ADR 0027. "Takip": teachers and admins flag an activity from the log or write a note about a
   student (`student_flag` table). It stays until it's cleared, and marks the student's PC in amber, first in the lists.
   Nothing on the PCs changes. Tested with VMs (2026-12-25).
28. **Connected apps**: ADR 0028. `MLAB_APPS` puts other apps on the server behind our sign-in, each at a subdomain:
   the nginx in front of Authelia asks the PC server (`mlab_pcs/connected.py`, `/_mlab/`) before every request and passes on
   `X-MLab-User`. Teachers and lab admins only. Who may come in, second factor included, is decided in `mlab_pcs/admission.py`,
   for the dashboard too. Tested in a VM (2026-12-25).
29. **General PCs**: ADR 0029. A third PC role, `general`: only staff and students in "MLab General PC Users" sign in
   (agent 0.14.0 sets Windows' "Allow log on locally" right), and profiles stay. Account admins authorize students in Öğrenciler.
   The classroom code opens only the shared offline account there. Making one a lab PC deletes the profiles on it. Tested with VMs (2026-12-27).

30. **School numbers as usernames**: ADR 0030. `1409` instead of `26-1409`; a number change renames the account. Accounts can be
   deleted (AD, `H:`, registry, activity log, flags), and leavers are after a waiting period set in "Dönem sonu" (30 days, or off).
   The same page empties everyone's `H:` except students marked "Dosyaları saklansın", also from a spreadsheet. The PC server fetches
   deletions and renames from the registry (`/api/system/account-changes`). Old accounts: `mlab registry plain-usernames --apply`.
31. **Names from the stick**: ADR 0031 (proposed). With `*` lines in `pcs.csv` (`make-usb.sh --pairs`) the stick gives each new PC the
   next name and made-up Wi-Fi address and remembers it by serial number. One list and image per stick.
32. **Looking into PCs from afar**: ADR 0032. Agent 0.15.0 reports Wi-Fi drops, sleep and lost contact from Windows'
   own logs, and keeps plugged-in PCs awake. With `MLAB_REMOTE=true` (off by default), lab admins whose session used a second
   factor run PowerShell on a PC as SYSTEM and open SSH to it for a while (Bilgisayarlar > a PC > Uzaktan, or `mlab pcs run|ssh`);
   SSH is reachable only from the server, and the agent closes it by itself (`mlab_pcs/remote.py`, `AgentLoop.Remote.cs`).
33. **Join account**: ADR 0033. `MLAB_JOIN_PASSWORD` makes `MLAB\kurulum`, which can only put PCs with new names on the domain; `mlab-domain seal`
   takes each PC out of its hands about 10 minutes later. Reinstalling under an old name still needs `MLAB\Administrator`.
34. **PC administrators**: ADR 0034. Agent 0.16.0 makes staff Windows administrators of the PCs, rooms or all PCs an admin picks
   (`pc_admin` table; Personel > Bilgisayar yöneticiliği, or a PC's panel; needs a second factor). Teacher PCs let only staff sign in.
35. **Wallpapers**: ADR 0035. "Duvar kağıtları": admins add pictures and give them to a PC, a room, a kind of PC or all PCs; the closest one
   counts (`mlab_pcs/wallpapers.py`, `wallpaper_use` table). Agent 0.17.0 makes a given picture everyone's on any kind of PC and shows it at once;
   `MLAB_PCS_WALLPAPER` stays the fallback, through the lab PCs' GPO only.
36. **Windows sign-in from the public address**: ADR 0036. `panel.<domain>` has "Windows hesabımla gir", which opens the same page at the inside
   address, where school PCs sign staff in by themselves. Works only inside the school, and not for connected apps.
37. **Start page**: ADR 0037. `MLAB_HOME` (off by default): `<domain>` itself lists the apps an account may open, with pinned ones as
   squares on top (`mlab_pcs/launcher.py`, `pin` table); inside the school it's `/ana/` at the dashboard's address. The list uses `admission.py`'s
   rules. Its nginx site is a separate file (`deploy/nginx/home.conf`). Tested in a VM (2026-12-28), not through Cloudflare.
38. **Students in connected apps**: ADR 0038 (proposed). A last field in `MLAB_APPS` lets students into that app, `inside` or `everywhere`; the
   door sends `X-MLab-Role: student`, and the public start page lists such apps for them. Students have no session on the dashboard (the
   database refuses one). `GET /api/directory/people` on `mlab-registry serve` lists everyone for apps, by the registry's ID, with a token of its own
   (`MLAB_DIRECTORY_TOKEN`); `mlab-registry adopt-staff` takes in staff it didn't make, such as the first admin.
   Tested in a VM (2026-12-29), not through Cloudflare.
39. **Staying signed in**: ADR 0039 (proposed). Whoever is signed in to the dashboard or the start page gets into the apps without typing
   anything (`mlab_pcs/handover.py`: single-use tickets), also after a Windows sign-in. "Bu cihazda oturumum açık kalsın": 30 days
   from the last use (`MLAB_PCS_KEEP_DAYS`), without a code; else 12 hours. A sign-in is a device (`mlab_pcs/devices.py`, `device` table), listed in
   Hesabım, and AD is read again hourly. `strong=True` routes need a code or passkey from the last 12 hours. Passkeys (staff only) are
   Authelia's; the `passkey` table says which ones count.

Each decision gets an ADR in `docs/decisions/`. Keep this section up to date as they land.

## Repository layout

This folder is a monorepo: the core auth service plus the systems that connect to it.

| Path               | Purpose                                                              |
| ------------------ | -------------------------------------------------------------------- |
| `docs/decisions/`  | ADRs, numbered, one decision per file. Format is in its README.       |
| `spikes/`          | Throwaway experiments that inform ADRs. They're not production code; keep each one's findings in its README. |
| `registry/`        | The school registry (ADR 0004): imports student lists and manages AD accounts, home folders, quotas and password slips. |
| `apps/lab-pcs/`    | Lab PC management (ADR 0006): the `mlab-agent` Windows service, the `mlab-pcs` server it checks in with, and the `mlab-teacher` program (ADR 0014). |
| `apps/dashboard/`  | The web dashboard (ADRs 0009, 0010) that `mlab-pcs` serves: lab PCs and accounts. |
| `apps/<name>/` (planned) | Each system that authenticates against the core. Each has its own README, plus its own `CLAUDE.md` when it has its own rules. |
| `deploy/`          | The server setup (ADR 0011): `bootstrap.sh`, Compose file, images, GPOs as code, ops notes. |

Create a planned directory only when there's something to put in it.

## Commands

- Registry tests: `cd registry && uv sync && uv run pytest` (synthetic data only).
- Registry against the local trial: create `registry/.env` from the trial block in
  `registry/.env.example`, then run `uv run mlab-registry import <file>`. It's a dry run unless
  `--apply` is given. `uv run mlab-registry serve` runs the web service for the dashboard's
  Accounts section (ADR 0010).
- Teacher program: `cd apps/lab-pcs/teacher-app && dotnet test tests/MLab.Teacher.Tests`;
  `dotnet publish src/MLab.Teacher -c Release -o dist` gives `dist/mlab-teacher-<version>.exe`.
- Agent tests: `cd apps/lab-pcs/agent && dotnet test` (core logic, runs on Linux). Windows build:
  `dotnet publish src/MLab.Agent -c Release -o dist` gives a self-contained `dist/mlab-agent.exe`.
- PC server tests: `cd apps/lab-pcs/server && uv sync && uv run pytest`. Building `gssapi` needs the MIT Kerberos headers.
- Dashboard: `cd apps/dashboard && npm ci && npm run lint && npm run build` gives static files in `out/`.
- Server setup: `sudo deploy/bootstrap.sh` on the server, from `deploy/.env` (see `deploy/README.md`).
  Locally, `docker compose -f deploy/compose.yml --env-file <file with MLAB_STATE, MLAB_HOMES,
  MLAB_REALM, MLAB_DOMAIN> config --quiet --no-env-resolution` checks the Compose file.

## Hard constraints

- **Portable, one-step setup.** A fresh Linux machine goes from nothing to running with one
  bootstrap script and one `.env` file. The host will change (a Vultr test VPS now, a
  self-hosted machine later), so nothing may depend on a specific host, IP, cloud vendor or
  hosted service. Moving hosts means: restore the data backup, copy `.env`, run bootstrap.
- **Small footprint.** The whole auth stack should use about 1 GB of RAM or less. The final
  self-hosted machine has 6 GB, but other services share it. The Vultr test VPS has 1 vCPU and
  1 GB, and can be upgraded to 2–3 GB at extra cost. Heavy components need an explicit
  justification in an ADR.
- **Open source.** No secrets, real hostnames or IPs, or student data in git. All config comes
  from environment variables, each documented in `.env.example`.
- **Students are (probably) minors.** Treat everything as personal data under KVKK/GDPR-style
  rules. Store only the fields a feature needs. No national ID numbers (TC Kimlik No), no
  birthdates unless a feature truly requires them. Data stays on infrastructure we control.
- **Passwords** live only in Samba AD (ADR 0002). The only rules are 7 characters and not the current one again;
  they never expire (`deploy/images/dc/domain.py`). Our code never stores or logs them. A
  plaintext password exists only at the moment an initial one is generated for a slip. Never
  derive passwords from a student's number, name or birthdate.

## Student data: known pitfalls

For each student the source data is a **student number, full name and class** (e.g. `10-B`).
Design around these:

- **Class changes every school year.** Store it as an enrollment (student, class, year), not
  as part of the identity. Never put it in a username or key.
- **School numbers are (most probably) reused**, and most accounts churn yearly. Usernames are
  the number itself, held by one account at a time (ADR 0030): a number goes to someone else only after the
  old account, its files and everything kept under its name are deleted. Whatever new feature stores something by
  username must also delete and rename it with the account (`Database.change_account` in the PC server). Authelia keys
  OIDC `sub` by username, so an app for students needs another ID.
- **Turkish names.** They contain `ç ğ ı İ ö ş ü`, can change, and can collide. Case
  conversions must be locale-aware (`tr`): plain `toLowerCase()`/`upper()` gets `I/ı` and
  `İ/i` wrong. Where ASCII is required, transliterate explicitly:
  `ç→c ğ→g ı→i İ→i ö→o ş→s ü→u`.
- **Imports come from spreadsheets** (probably e-Okul exports). Expect messy whitespace and
  casing, combined name fields, and duplicate rows.

## Working rules

- Real student data never goes in the repo. Keep it under `data/`, which is gitignored. Tests,
  fixtures and examples use synthetic data (made-up names and numbers).
- Secrets live in `.env` (gitignored). Every variable is listed in `.env.example` with a comment.
- Use proven libraries or products for protocol and crypto work (OIDC/OAuth2, token signing,
  password hashing). Don't hand-roll these.
- Check the existing ADRs before proposing a change in their area. To reverse one, write a new
  ADR that supersedes it; don't edit the old one.
- Deployment targets (server addresses, SSH users) are private and kept in `CLAUDE.local.md`
  (gitignored, absent on most machines). Don't change anything on a server without the user's
  go-ahead.

## Open questions for the user

- School context: grade range, number of students, and are students minors?
- Does the school already give students Google Workspace or Microsoft 365 accounts?
- Who else needs accounts (teachers, admins, parents), and with which roles?
- Leaver grace period before files and accounts are deleted (30 days suggested).
- Will the school (data controller) approve Cloudflare as a processor? See ADR 0003.

Known facts:
- Lab PCs run Windows 11 Pro, with a few exceptions, and are **on Wi-Fi**, not wired. Logons depend on
  the school Wi-Fi, which makes the offline classroom unlock important.
- License: **AGPL-3.0** (`LICENSE`).
- The production server will be on-site at the school.
- Personal files are opened directly from the PCs as a drive.
- School numbers are most probably reused; usernames are the plain number (ADR 0030, the user's wish,
  confirmed).
- Wi-Fi (802.1X) is a later phase: the user doesn't administer the school network yet.
- The user owns a domain with DNS on Cloudflare (name in `CLAUDE.local.md`). The plan is to make
  the AD realm a subdomain of it, and to issue public web names with Let's Encrypt via the DNS-01
  challenge.
