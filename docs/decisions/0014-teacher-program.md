# 0014: A teacher program on stock Veyon

- Status: Accepted (2026-12-20)
- Date: 2026-12-20

## Context

- **Teachers work in two programs today:** the dashboard in a browser (ADR 0009) and Veyon Master
  for remote control (ADR 0006).
- **The dashboard can't take over a PC:** it shows screens and locks them (ADR 0013), but Veyon's
  WebAPI has no mouse or keyboard input.
- **A browser can't start a program by itself,** so a web page can't open Veyon's control window.
- **The teacher's PC already has what remote control needs:** stock Veyon, and its room's private
  key, readable by the teachers' group only (ADR 0006, agent 0.9.0).
- **After the main developer graduates,** the system should run for years with little or no
  maintenance. Whatever we build here has to survive that.

The options weighed:

| Option | For | Against |
| --- | --- | --- |
| **Our own program around stock Veyon** | Little code, in C# like the agent; Veyon updates come from its authors | Veyon's control window opens beside ours, not inside it |
| A fork of Veyon with our features built in | One program; Veyon's window could sit inside ours | A large C++/Qt code base to merge on every release (8 releases from July to December 2026); nobody to rebuild it after graduation; Veyon runs with full rights on every PC, so a fork that stops getting Veyon's security fixes keeps known holes |
| A link the browser hands to Windows (`mlab-veyon:` registered on teacher PCs) | No program of our own | A browser prompt on first use; nothing more than the button |

Veyon's licence (GPL-2.0-or-later) would allow the fork. Maintenance rules it out.

## Decision

**`mlab-teacher`, a small Windows program:** the dashboard in a window of its own, which can open
stock Veyon's remote-control window for one PC. Its code is in `apps/lab-pcs/teacher-app/`.

**How it's built:**
- **The window:** Windows Forms with Microsoft's WebView2, the Edge engine that comes with Windows
  11 and updates itself.
- **One exe:** a self-contained, single-file `mlab-teacher.exe` (about 52 MB), so the PC needs no
  .NET install.
- **Testable on Linux:** everything but the window is in `MLab.Teacher.Core`, with no Windows
  APIs.
- **Its server:** `--server`, `MLAB_SERVER_URL`, or else the address the agent uses (from Group
  Policy, then what its installer wrote), so a teacher PC with the agent needs no setup. Without
  any of these, see "On a teacher's own PC" below.

**Sign-in:**
- **On a school PC,** the program allows Windows sign-in (Kerberos) to the PC server only
  (`--auth-server-allowlist`), as the browser policy does for Edge.
- **Password sign-in** (ADR 0012) runs inside the program.

**What it shows:**
- **The dashboard,** plus the sign-in pages the server names: `GET /api/manage/app`, with no
  session, lists Authelia's address when password sign-in is on.
- **The dashboard's printable slips,** blob addresses only a dashboard page can make, open in a
  window of the program: they hold new passwords.
- **Anything else** opens in the default browser, where its address shows. The program has no
  address bar.
- **Saved passwords and form autofill are off.** A teacher PC may be shared.

**The button:**
- **In the dashboard:** in the live view, "Veyon'da kontrol et" appears when the dashboard runs
  inside the program and Veyon is installed. In a browser, nothing changes.
- **Messages, both ways in JSON:** the page sends `hello` and the program answers with its version
  and whether Veyon is there. A `veyon` message names a PC's address, and the program then runs
  `veyon-cli remoteaccess control <address>`.
- **The address** comes from the server (`veyonHost`): the PC's check-in address while fresh, else
  its DNS name, the same one Veyon Master's room list uses.

**Safety:**
- **Only the dashboard's own pages are answered.** Messages from any other origin are dropped and
  logged.
- **The address** must be a DNS name or an IP address. It's passed to veyon-cli as one argument,
  with no shell, so it can't add options.
- **Veyon decides what it reaches.** The program checks no roles: a teacher PC holds its own
  room's key only, so Veyon reaches that room and nothing else.
- **The log** (`%LOCALAPPDATA%\MLab\Teacher\teacher.log`) records starts, Veyon windows opened,
  pages sent to the browser and messages refused. Never page content. It starts again after 1 MB.

**Veyon stays stock, pinned by the server:**
- **The installer:** `MLAB_PCS_VEYON_INSTALLER` is Veyon's own Windows installer, under the
  name Veyon publishes it with (`veyon-4.11.7.0-win64-setup.exe`). The version is read from that
  name. winget has Veyon only at 4.9.8.
- **How it's installed:** the server adds it to every PC's apps (ADR 0007), ahead of the catalog's,
  and the agent downloads it, checks its hash and runs it silently, as for any app:
  - lab PCs: `/S /NoMaster`. A Veyon already there at that version or newer is kept as it is.
  - teacher PCs: `/S`, with Master, once over whatever is there. No version check here: Veyon
    registers one uninstall entry (`Veyon`) with or without Master, so it can't tell whether
    Master is missing.
- **Nothing updates by surprise:** a new installer file means a new hash, and every PC installs
  it. To move to a new Veyon: try it on one PC by hand, then replace the file. That needs no
  developer.
- **An upgrade keeps Veyon's settings and keys:** they're in the registry and in
  `C:\ProgramData\Veyon\keys`. The installer replaces only its own folder.
- **Features Veyon lacks** go to Veyon as contributions rather than into a fork.

**The program, installed by the agent:**
- **The exe:** `MLAB_PCS_TEACHER_APP` is `mlab-teacher-<version>.exe`, as the build names it.
- **Teacher PCs only:** the server adds it to their apps after Veyon, and the agent runs
  `mlab-teacher.exe install`.
- **What `install` does:**
  - copies the program to `C:\Program Files\MLab\Teacher`;
  - adds "MLab" shortcuts to the Start menu and the public desktop;
  - writes an uninstall entry, `MLabTeacher`, with its version.
- **Upgrades:** a newer exe replaces an older one, even while a teacher has it open: the open copy
  is renamed and deleted at the next install.
- **`uninstall`** removes the shortcuts and the entry. The exe goes at the next restart.
- **A PC that stops being a teacher PC keeps the program:** the agent doesn't uninstall apps yet
  (ADR 0007). It's harmless there: it holds no key and only opens the dashboard's sign-in.

**On a teacher's own PC** (no agent, ADR 0012's personal devices):
- **The download:** the dashboard's account menu offers "Programı indir" on Windows, outside the
  program, to anyone signed in (`/api/manage/teacher-app`, the file in `MLAB_PCS_TEACHER_APP`).
- **The address, found:** the browser records where a download came from (Windows' "mark of the
  web", the file's `Zone.Identifier` stream). The program reads it from its own exe, and counts it
  only when it's the dashboard's download address.
- **The first start asks:** a small window, "Sunucu adresi", filled in from the download. A typed
  name with no port means 8443, then 443. It closes only on an address whose
  `/api/manage/app` answers as an MLab server, and it says why otherwise: unreachable, a
  certificate the PC doesn't trust, or not an MLab server.
- **Kept per Windows user** (`%LOCALAPPDATA%\MLab\Teacher\server.txt`), and checked at each
  start: when it stops answering, the window asks again with the old address filled in.
- **Not announced on the network:** the server could announce itself with mDNS/DNS-SD, but:
  - school Wi-Fi often blocks multicast between devices, and that network isn't ours to set up;
  - any device could announce a fake server and collect teachers' passwords on a look-alike
    sign-in page, so the teacher would have to check the address anyway.
- **Windows warns on the first start** ("Windows protected your PC") about a downloaded program
  without a code signature. Signing needs a paid certificate; until then the teacher clicks
  "More info", then "Run anyway". Programs installed by the agent carry no download mark and
  get no warning.

**Other systems:**
- **Windows:** everything. Every school teacher PC runs it.
- **Linux:** Veyon runs there, but our agent doesn't, so a Linux PC would get no room key. The
  core would carry over, with a WebKitGTK window. Built only if a Linux teacher PC turns up.
- **macOS:** Veyon has no macOS version (only Windows and Linux packages, and an open request
  for macOS). On a Mac the program could only show the dashboard, which the browser already does.
- **A cross-platform window library** (Photino, over WebView2, WebKitGTK and WKWebView) was
  considered. Its last release was in January 2025, and it doesn't say which page a message came
  from, which the safety rule above needs.

## Tested (trial, 2026-12-20)

On the Windows laptop, the program was started in the signed-in session of `hesap-yonetici` and
driven through WebView2's debugging port:
- **Windows sign-in:** it opened the dashboard signed in, with no password.
- **hello:** the program answered with version 0.1.0 and Veyon present.
- **Password sign-in:** going to password sign-in showed Authelia inside the program, and the
  program came back to Ekranlar signed in as `ogretmen1`.
- **The button:** the live view showed "Veyon'da kontrol et". A click started
  `veyon-cli remoteaccess control` with the laptop's address, as the program's log recorded.
- **What wasn't tested:**
  - Veyon's window controlling a PC: the laptop is the only Windows PC, and as a lab PC it holds
    no private key.
  - Slips printing from the program.

Installing (same day):
- **As a lab PC,** the agent kept the Veyon 4.11.7.0 that was already there ("already installed").
- **Made a teacher PC,** it installed Veyon with Master in 26 seconds, then the program 5 seconds
  later, with its shortcuts and uninstall entry.
- **After the reinstall,** Veyon's service ran with its keys, including the room's private key.
- **The program's folder** can be changed by Administrators and SYSTEM only.
- **Back as a lab PC,** the agent kept Veyon as it was. `mlab-teacher uninstall`, run by hand,
  removed the shortcuts and the entry.

On a teacher's own PC (0.2.0, same day), with the agent's address hidden from the program for the
test:
- **The download:** Edge, signed in to the dashboard, downloaded the program through the menu's
  address. The file's mark said `HostUrl=https://pcs.ad.mlab.test:8443/api/manage/teacher-app`.
- **First start:** the window asked, already filled in with `pcs.ad.mlab.test:8443`. "Bağlan"
  saved the address and opened the dashboard, signed in.
- **Second start:** straight to the dashboard.
- **A saved address that stopped answering:** the window came back, saying "Sunucuya ulaşılamadı.".

## Consequences

- **Teachers get one program,** and Veyon Master stays installed for what the dashboard lacks
  (screen broadcast, many PCs at once).
- **Two files to keep on the server,** Veyon's installer and the program. Every new PC gets both
  through the agent, with no installing by hand.
- **A teacher's own laptop needs no typing:** download from the dashboard, run, click "Bağlan".
  Typing the address works too, as a name rather than an IP once ADR 0012's names exist.
- **The dashboard learns one new field** (`veyonHost`) and one unauthenticated endpoint
  (`/api/manage/app`), which reveals only Authelia's address. Anyone who starts a password
  sign-in sees that address anyway.
- **To check before accepting:**
  - Veyon's window from a real teacher PC to a lab PC of its room.
  - Printing slips.
