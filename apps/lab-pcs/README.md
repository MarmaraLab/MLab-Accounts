# Lab PCs

Management of the Windows 11 lab PCs (ADR 0006; apps in ADR 0007). Veyon handles room control and
screen monitoring. Our agent handles the rest:
- **Profile wipe:** at startup and after each logoff, deletes the profiles of domain accounts that
  aren't signed in, and the offline account's profile.
- **Shared-folder cleanup:** closes the top level of `C:\`, `ProgramData` and `Public` to
  students. After each wipe, it deletes what students own wherever they can still write, and their
  scheduled tasks.
- **Offline classroom unlock (ADR 0005):** when the DC has been unreachable for 2 minutes, enables
  a shared local account. Its password is `Lab` plus a TOTP code with a 10-minute step.
- **Reset option (ADR 0023):** turns Windows' recovery environment off, so nobody can reset the PC from the sign-in screen,
  and looks once an hour that it still is. Uninstalling the agent turns it back on.
- **Clock:** asks Windows to sync with the DC whenever the DC answers after start or an outage.
  Windows tries once at boot, usually before the Wi-Fi is up, and then waits 15 minutes.
- **Wi-Fi lock:**
  - an all-user profile for the school network, with MAC randomization off
  - a WLAN filter that allows only that network
  - a watchdog that turns the radio back on and reconnects

  The filter is applied only after the PC has been seen on an allowed network, so a wrong network
  name can't cut a PC off.
- **Veyon configuration:** applies the config and teacher keys sent by the server. The server's
  config and keys are the whole set, so a setting or key it drops is removed from every PC.
- **Teacher PCs:** a PC marked as the teacher's gets Veyon Master's settings and the room list
  (every room and its PCs), and none of the lab lockdown. See "Teacher PCs" below.
- **General PCs** (ADR 0029): a PC marked as general lets only staff and authorized students sign in, and keeps their
  profiles. The rest is as on a lab PC. The offline account is still wiped.
- **Wallpaper:** downloads the school wallpaper set on the server and keeps it where the lab PC
  GPO's wallpaper policy points (`C:\ProgramData\MLab\Wallpaper\wallpaper.jpg`). Without one,
  it puts Windows' default image there. A picture given to the PC in the dashboard (ADR 0035) takes its place, and from agent
  0.17.0 on shows on every kind of PC, at once: see "Wallpapers" below.
- **Language:** makes the server's language (`MLAB_PCS_LANGUAGE`, e.g. `tr-TR`) Windows' own:
  installs it from Windows Update if needed, then sets it for the system, the sign-in screen and
  new profiles. Two steps, each only when Windows Update has nothing to install or restart for
  (0.9.3): install the language, then, after the next restart, switch to it, holding Windows
  Update until the restart after that.
- **Apps (ADR 0007):** installs the server's app catalog silently as SYSTEM, from installers the
  server downloaded from winget's catalog and checked by SHA-256. It reports its installed-programs
  list, so an admin can pick an app from one PC for all of them. An app whose winget manifest
  names no installed-programs key (VS Code) gets the one a PC lists under its name.
- **Activity log (ADR 0008), off unless the school approves it:** sign-ins and sign-outs, apps
  opened and closed, and sites visited (domain names, from Windows' DNS log), per user. Only
  the parts an admin turns on in the dashboard, only on lab PCs. See "Activity log" below.
- **Status:** reports sessions, Wi-Fi state and events to the server every 30 s.

| Path      | What                                                                            |
| --------- | ------------------------------------------------------------------------------- |
| `agent/`  | `mlab-agent`, a C#/.NET 10 Windows service. `MLab.Agent.Core` holds the logic and runs anywhere. `MLab.Agent` is the Windows side. |
| `server/` | `mlab-pcs`, the Python server agents check in with: rooms and offline secrets, PC status, events, commands. |

The web dashboard for teachers and admins (ADR 0009), which `mlab-pcs` serves, is in
[`apps/dashboard/`](../dashboard/): it also holds the Accounts section (ADR 0010).

## Status

- **Agent:** unit-tested on Linux, including contract tests against the server's JSON.
  - **Tested on Windows 11 Pro (2026-12-13):** Kerberos check-in, profile wipe, the full
    offline-unlock cycle, the Wi-Fi lock, restarts, the shared-folder cleanup, the clock sync
    at boot, the Veyon config and key import, and the wallpaper. Results are in
    `spikes/samba-ad-trial/README.md`.
  - **App installs (agent 0.5.0, 2026-12-14):** 7-Zip picked from the laptop's own list and
    upgraded, and Notepad++ installed fresh, each within seconds of a check-in. Results are in
    ADR 0007.
  - **Teacher PCs (agent 0.6.0, 2026-12-14):** the laptop was set to teacher and back. The
    room list and Master settings came and went in one check-in each. Results are in ADR 0006.
- **Server:** written and tested. Its Kerberos check-in was checked against the trial DC with a
  real computer ticket (see `spikes/samba-ad-trial/README.md`).
- **Dashboard (2026-12-15):** checked against the trial DC. Teacher and admin accounts signed in
  with real Kerberos tickets (curl), roles came from AD groups (a nested one too), and the pages
  were clicked through in Chrome. Signing in from Edge on a domain PC is still to be tried.

## Build and test

```sh
(cd server && uv sync && uv run pytest)           # server, synthetic data
(cd ../dashboard && npm ci && npm run lint && npm run build)   # dashboard -> apps/dashboard/out
cd agent
dotnet test                                        # core logic, synthetic data, runs on Linux
dotnet publish src/MLab.Agent -c Release -o dist   # dist/mlab-agent.exe, self-contained win-x64
```

## Install on a PC

From an administrator prompt (or a GPO startup script, since `install` is idempotent):

```bat
mlab-agent.exe install --server https://pcs.ad.example.org
mlab-agent.exe status
mlab-agent.exe code        & rem this room's current offline code
mlab-agent.exe sweep       & rem what the shared-folder cleanup would delete; deletes nothing
mlab-agent.exe uninstall   & rem also lifts the Wi-Fi filter, disables the offline account
                           & rem and reopens the closed folders
```

A GPO can set the server URL instead, at `HKLM\SOFTWARE\Policies\MLab\Agent\ServerUrl`. State is
kept in `C:\ProgramData\MLab\Agent`, readable only by SYSTEM and Administrators, and encrypted with
machine-scope DPAPI. Logs go to the Windows Application event log under the source `MLabAgent`.

## Windows administrators

An admin signed in with a second factor can make staff Windows administrators of single PCs, rooms or all PCs (ADR 0034): in
the dashboard, Personel > a person's menu > Bilgisayar yöneticiliği, or a PC's panel. The agent (0.16.0) adds their domain
account to the PC's Administrators group, and takes out only those it added. `mlab-agent status` lists them.

## Wallpapers

Admins add pictures in the dashboard's "Duvar kağıtları" and give them to all PCs, a kind of PC, a room or a PC, there or in a PC's
panel (ADR 0035). The closest one counts. Without one, lab PCs show `MLAB_PCS_WALLPAPER` and people on the other PCs have their
own. The pictures are kept in `wallpapers/` next to the database.

## Teacher PCs

On the server:

```sh
mlab-pcs assign lab-1 LAB1-TEACHER   # the teacher's PC goes in its room, like the others
mlab-pcs role teacher LAB1-TEACHER   # then it gets Veyon Master's settings and the room list
mlab-pcs role lab LAB1-TEACHER       # back to a lab PC
mlab-pcs role general LIB-PC01       # keeps profiles, for authorized students and staff (ADR 0029)
mlab-pcs veyon-rooms                 # the room list, as a `veyon-cli config import` file
mlab-pcs forget OLD-PC               # a PC that left the school: off the room list
```

Set `MLAB_PCS_VEYON_MASTER_CONFIG` to a copy of `server/veyon-master.example.json`. Its
disabled features are, in order: screenshots, Wake-on-LAN (the PCs are on Wi-Fi), remote log-in,
user identification, and "install updates and shut down". Master opens on the teacher's own room
and hides the teacher's PC.

Its `VncConnection` section works around a fault in Veyon 4.11.7 (4.11.6 doesn't have it): the control
window often opened black and drew only what changed, because the first full picture got lost and was asked
for again only after 10 seconds without any change. With these times it's asked for again after 0.15
seconds. Tested 2026-12-22 on VMs: black in 18 of 24 tries before, in 1 of 26 after; with constant fast changes
on the student's screen, in 1 of 5. A black window fills in after 15 seconds without changes, or opens
fine the next time. Try without this section when Veyon is updated.

Only staff may sign in to a teacher PC: teachers, PC admins, account admins and the PC's own administrators (ADR 0034).

Each room has a Veyon key pair of its own, made by the server. The room's lab PCs trust its public
half, and its teacher PC gets the private half (agent 0.9.0), so a teacher PC controls its own room
only. Set `MLAB_PCS_VEYON_KEY_GROUP` to the AD group that may use it (such as MLab Teachers): on the
teacher PC, only that group can read the key. `mlab-pcs rooms veyon-key lab-1` replaces a room's
pair, for example after a teacher PC is lost; every PC of the room has the new one at its next
check-in.

The teacher program, `mlab-teacher` (ADR 0014, [`teacher-app/`](teacher-app/)), shows the dashboard
and opens Veyon's remote-control window for a PC from its live view. Where Veyon Master is
installed, Ekranlar also has a "Veyon Master" button that starts it (0.3.0, ADR 0016).

The agent installs Veyon and the program, from files on the server:
- `MLAB_PCS_VEYON_INSTALLER`: Veyon's own installer, under its published name
  (`veyon-4.11.7.0-win64-setup.exe`). Lab PCs get it without Master, teacher PCs with Master.
- `MLAB_PCS_TEACHER_APP`: `mlab-teacher-<version>.exe`. Teacher PCs only.

To move to a new Veyon, install it on one PC by hand and try it, then replace the file: every PC
installs it at its next check-in.

## Updating the agent (ADR 0017)

From 0.10.0 on, agents update themselves to the version the server has (`MLAB_PCS_AGENT`, set by
`deploy/bootstrap.sh`). Test PCs get a new version at once, the others when an admin releases it, in
the dashboard (Bilgisayarlar > Ajan güncellemesi) or on the server:

```sh
mlab-pcs agent                    # the server's version, who gets it, and what the PCs have
mlab-pcs agent test LAB1-PC01     # the PCs that get a new version first
mlab-pcs agent release            # every PC may have this version
mlab-pcs agent hold               # stop: only test PCs get it
```

A PC updates while nobody is signed in. If the new version doesn't check in with the server within 10
minutes, the old one puts itself back and reports `agent-update-failed`. An agent never goes back to an
older version on the server's word: to undo a released version, raise `<Version>` in
`agent/Directory.Build.props` and build again. Every change to the agent needs a new `<Version>`.

## Windows updates (ADR 0018)

With `MLAB_PCS_UPDATES=true`, agents from 0.11.3 on turn Windows' automatic updates off and install only
released updates. The test PCs (the same ones as for the agent) get an update at once. The others get it
after three weeks, or only when an admin releases it: that's the setting in the dashboard's Güncellemeler.

```sh
mlab-pcs updates                    # the updates, who gets them, and the PCs that lack them
mlab-pcs updates mode approve       # wait for an admin (auto: after three weeks)
mlab-pcs updates release KB5143579  # to every PC now; hold: to none; undecide: back to the setting
```

A PC installs while nobody is signed in and restarts within `MLAB_PCS_UPDATE_HOURS`. An update that fails
twice on a test PC, or after which a test PC doesn't come back, is held. Antivirus definitions always
install; drivers, optional updates and yearly versions never do. Before joining a new PC, let Windows
Update finish on it: from then on it's three weeks behind.

## Dashboard (ADR 0009)

Teachers and admins sign in with their Windows account (Kerberos). On other devices they can
sign in with their password through Authelia, if it's set up (see "Password sign-in" below).
Admins see and change everything. Teachers see the PCs of the rooms an admin gave them, the app
catalog, and their rooms' activity for today. Every change is recorded (`mlab-pcs changes`).

To set it up:
1. Create two AD groups, for example `MLab PC Admins` and `MLab Teachers`, and name them in
   `MLAB_PCS_ADMINS` and `MLAB_PCS_TEACHERS`.
2. Add the service account's own principal to the server's keytab, next to its `HTTP/` one, so
   the server can read groups over LDAPS (exporting doesn't change the password):
   ```sh
   samba-tool domain exportkeytab pcs.keytab --principal=HTTP/pcs.ad.example.org
   samba-tool domain exportkeytab pcs.keytab --principal=mlab-pcs-svc@AD.EXAMPLE.ORG
   ```
3. Set `MLAB_PCS_LDAP_URL` (and its CA), build the dashboard, and set `MLAB_PCS_DASHBOARD` to
   `apps/dashboard/out`. It's served at the server's own address, such as `https://pcs.ad.example.org:8443/`.
4. Let school PCs' browsers sign in to it, by GPO: Edge and Chrome `AuthServerAllowlist` =
   `pcs.ad.example.org`, Firefox `Authentication` > `SPNEGO` the same. Private (InPrivate,
   incognito) windows don't sign in with Windows.
5. For the Accounts section (ADR 0010): create a third group, for example `MLab Account Admins`,
   and name it in `MLAB_PCS_ACCOUNT_ADMINS`; run `mlab-registry serve` on the same machine
   (`registry/README.md`); and set `MLAB_PCS_REGISTRY_URL` and `MLAB_PCS_REGISTRY_TOKEN` to its
   address and token. Everyone who can sign in may then reset a student's password; account
   admins manage the rest. Account admins without a lab PC role see only Accounts.

### Password sign-in (ADR 0012)

For teachers' and admins' own laptops and phones. Authelia checks the password against AD, and a
second factor for whoever turned one on (ADR 0026), and the server takes roles from AD as before.

1. Register the server as an OIDC client in Authelia: client ID `mlab-dashboard`, redirect URI
   `<dashboard address>/api/manage/oidc/callback`, scopes `openid profile groups`, PKCE `S256`,
   `client_secret_basic`, and the policy `one_factor`. The trial's
   `spikes/samba-ad-trial/authelia/configuration.yml` is a working example.
2. Set `MLAB_PCS_OIDC_ISSUER`, `MLAB_PCS_DASHBOARD_URL` and `MLAB_PCS_OIDC_CLIENT_SECRET` (and
   `MLAB_PCS_OIDC_CA_FILE` if Authelia's certificate is from the internal CA). The sign-in screen
   then shows "Şifreyle giriş".
3. `MLAB_PCS_OIDC_MFA` says who must have a second factor: `off` (default: each person's choice), `admins` or `everyone`.
   With `MLAB_PCS_OIDC_NOTICE_FILE`, Authelia's notice file, people turn theirs on and off under "Hesabım".

Authelia can't sign in an account that must still change its slip password. `deploy/` puts our own sign-in page in
front of it (ADR 0024), which changes the password first, through this server (`/api/signin/password`; its
`krb5.conf` needs `kpasswd_server` next to `kdc`). Signed-in users
change theirs under "Hesabım".

### Screens (ADR 0013)

"Ekranlar" in the dashboard: a room's thumbnails, a live view of one PC and its screen lock, for
the same people who see those PCs. The server gets the pictures from Veyon's WebAPI, which keeps
the Veyon connection to each PC being watched (about 17 MB each while someone watches).

1. Run the WebAPI on the server, listening on loopback only, with `MALLOC_ARENA_MAX=2` so memory
   goes back after watching. The trial's `spikes/samba-ad-trial/veyon-master/webapi.sh` runs it
   in Docker from Veyon's Ubuntu package.
2. Set `MLAB_PCS_VEYON_WEBAPI` (such as `http://127.0.0.1:11080`). The server signs in to a lab
   PC with its room's own key, which the PC gets with `MLAB_PCS_VEYON_CONFIG`. For other PCs
   (teacher PCs, PCs in no room), also set `MLAB_PCS_VEYON_KEY_NAME` and
   `MLAB_PCS_VEYON_PRIVATE_KEY`: a key pair those PCs trust (`MLAB_PCS_VEYON_KEYS_DIR`). Keep
   that file readable by the server's user only.
3. If the PCs' Veyon access rules allow only teacher PCs, allow the server's address too.

### Room actions (ADR 0016)

With screens set up, Ekranlar also runs actions on a whole room or the ticked PCs: lock and unlock,
lock keyboard and mouse, a message, a website, a program, sign out, restart and shut down. The live
view offers the same for its one PC. Teachers act on their rooms, admins on every room. Nothing more
to set up, except:
- **The WebAPI's connection limit is 40** (Veyon's default is 32): a watched room of 30, a live view
  and one action's eight. `deploy/images/veyon/Dockerfile` and the trial's `webapi.sh` set it at
  every start (`veyon-cli config set WebAPI/ConnectionLimit 40`).
- **Programs come only from a list admins keep** (Programlar in the dashboard): a name and a command
  line, such as `"C:\Program Files\GeoGebra\GeoGebra.exe"`. One list for the whole school; a program
  a PC lacks just doesn't start there. "Program ekle" offers what the PCs have: the agent (0.12.0)
  reports the Start menu every user gets, without uninstallers and Windows' own tools. Store apps
  aren't in it, nor what a user installed for themselves; add those with "Elle ekle".

How the server runs one: 8 PCs at a time across the server, one action per room at a time, and an
answer within 30 seconds. Teacher PCs are never part of one; PCs that are off, have no Veyon key or
(except for unlocks, restarts and shutdowns) have nobody signed in are skipped and reported. Each
action is one entry in Değişiklikler, with the room, the PCs and the counts: a website by its host
only, a message without its text. The text is kept apart for 7 days, for admins (from the entry)
and for its sender, then deleted.

### Commands and SSH (ADR 0032)

Off unless `MLAB_REMOTE=true`. A lab admin who signed in with a second factor gets "Uzaktan" in a PC's panel: a PowerShell
command that runs as SYSTEM, and SSH for one public key and a limited time. On the server:

```bash
mlab pcs run LAB1-PC07 'Get-NetAdapter'
mlab pcs ssh open LAB1-PC07 --minutes 60 < key.pub     # prints the ssh command and the PC's host key
mlab pcs ssh close LAB1-PC07
```

Only the server can reach a PC's SSH, so from elsewhere go through it: `ssh -J <server> -p 2222 mlab-ssh@<PC's address>`.

## Activity log (ADR 0008)

Off until an admin turns parts on: in the dashboard (Activity > On / off), or with
`mlab-pcs activity --set sessions,apps,web` (`off` to stop). Turning a part on needs the school's
approval first (ADR 0008). `MLAB_PCS_ACTIVITY_ALLOWED=none` locks it off for good. To read it:

```sh
mlab-pcs activity --user 1409 --since 2h           # one student's last two hours, in local time
mlab-pcs activity --pc LAB1-PC07 --since 2026-12-15 --kind web
mlab-pcs activity --lookups                         # who looked at the log, and for what
```

Every read of the log, here or in the dashboard, is itself recorded. Entries go after
`MLAB_PCS_ACTIVITY_DAYS` (14). A part switched off is deleted on the server at once, and the
agents stop and clear their DNS log.

## Apps (ADR 0007)

On the server:

```sh
mlab-pcs apps installed PC-NAME       # what a PC has, matched to winget packages
mlab-pcs apps add 7-zip --from PC-NAME   # pick an app from that PC for every lab PC
mlab-pcs apps add Notepad++.Notepad++    # or add any winget package by ID
mlab-pcs apps search geogebra            # look in winget's catalog
mlab-pcs apps                            # the catalog, and how many PCs have each app
mlab-pcs apps remove 7zip.7zip           # stop installing it (PCs keep it for now)
```

`add` downloads the installer into `MLAB_PCS_APPS_DIR` and keeps it only if its SHA-256 matches
winget's manifest. Each PC installs it at its next check-in. Progress shows in
`mlab-pcs events` as `app-installing`, `app-installed` and `app-failed` (with the installer's exit
code).
