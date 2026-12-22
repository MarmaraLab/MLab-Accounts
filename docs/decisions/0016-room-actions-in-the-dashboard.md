# 0016: Room actions in the dashboard, through Veyon's WebAPI

- Status: Accepted
- Date: 2026-12-21

## Context

- **Ekranlar (ADR 0013)** shows a room's screens and locks one PC at a time, through Veyon's WebAPI
  on the server. The teacher program (ADR 0014) shows the same page.
- **Everything else a teacher does to a room** (lock it, send a message, open a site, sign
  students out, restart, shut down) needs Veyon Master on the room's teacher PC (ADR 0006). A
  teacher on a phone or their own laptop (ADR 0012) can't, and nothing is recorded.
- **The WebAPI can start any feature on a PC it's connected to** (`PUT feature/<uid>`), with the
  keys the server already holds. This was checked in Veyon 4.11.7's source; the facts are below.
- **Lab PCs are on Wi-Fi.** These commands go from the server to each PC, as the screens do. Nothing
  goes between PCs.

The options weighed:

| Option | For | Against |
| --- | --- | --- |
| **The WebAPI, from the PC server** | Already running, with each room's key; instant; one connection per PC, shared with the screens; the server checks and records each action | A connection costs about 17 MB while open; some features need Master |
| Commands through our agent's check-in | Works even where the server can't reach the PCs | Up to 30 s late; the agent would need its own lock screen and message window, which Veyon already has |
| Veyon Master only (today) | Nothing to build | Teacher PC only; nothing recorded |

## Decision

**Room actions in Ekranlar, run by the PC server through the WebAPI,** with the same connections,
keys and rules as the screens (ADR 0013).

### The actions

| Dashboard | Veyon feature | On the PC |
| --- | --- | --- |
| "Ekranları kilitle" / "Kilitleri aç" | `ScreenLock` | Screen covered, keyboard and mouse locked |
| "Klavye ve fareyi kilitle" | `InputDevicesLock` | Keyboard and mouse locked, screen still visible |
| "Mesaj gönder" | `TextMessage` | A message window |
| "Web sitesi aç" | `OpenWebsite` | The site in the student's default browser |
| "Program başlat" | `StartApp` | A program, run as the signed-in student |
| "Oturumu kapat" | `UserLogoff` | Signs the student out, forced |
| "Yeniden başlat" | `Reboot` | Restarts at once, forced |
| "Kapat" | `PowerDown` | Shuts down at once, forced |

- **The two locks exclude each other.** Starting one stops the other first: Veyon Master does
  this for its "modes", but through the WebAPI nothing does. "Kilitleri aç" stops both.
- **Messages:** plain text, up to 500 characters. The server escapes it as HTML and keeps line
  breaks, since Veyon shows rich text. The window's title is the sender's name.
- **Websites:** `http` and `https` only, and a bare name gets `https://`. Veyon itself would open
  any scheme (`file:`, `ms-settings:`) with the student's rights.
- **Programs: only from a list admins keep,** never a command line typed in a room action.
  - Each entry has a name and a command line, such as
    `"C:\Program Files\GeoGebra\GeoGebra.exe"`. It's kept in the server's database, edited by
    admins in the dashboard, and adding or removing one is recorded.
  - **One list for the whole school,** as the app catalog is (ADR 0007): a program that's
    missing on a PC just doesn't start there. Lists per room can come with catalogs per room.
  - Why a list: Veyon runs any command line it's given, as the student. From any signed-in device,
    that could read or send the student's files.
  - The app catalog (ADR 0007) can't fill the list: winget's installer manifests don't name the
    program to start.

### Who, and on which PCs

- **Teachers:** the rooms an admin gave them, as for the offline codes. **Admins:** every room.
  Account admins without a lab role: none. The server checks the room and each PC on every
  request.
- **The whole room,** or only the ticked PCs when any are ticked (a tick box on each thumbnail).
  The live view offers the same actions for its one PC.
- **Skipped without asking Veyon,** and reported:
  - teacher PCs (below);
  - PCs shown as off ("kapalı");
  - PCs with no Veyon key ("anahtar yok");
  - for everything but "Kilitleri aç", restart and shut down: PCs where nobody was signed in at the
    agent's last check-in ("boş"). There Veyon locks nothing and signs nobody out, and it would
    hold a message or site for whoever signs in next.
- **Asks first:** "Oturumu kapat", "Yeniden başlat" and "Kapat". The dialog gives the number of
  PCs and, when someone is signed in, "Kaydedilmemiş işler kaybolur."
  - All three are forced by Veyon: open programs are closed without saving.
  - A sign-out also makes our agent wipe the profile (ADR 0006). The Desktop and Documents survive
    on `H:`; downloads, browser data and unsaved work don't.
  - Locks, messages, sites and programs don't ask: their own dialog is the confirmation, or one
    click undoes them.

### How the server runs an action

- **One request:** `POST /api/manage/rooms/<room>/actions`, with the write header: the action, its
  text, address or program, and the ticked PCs (none means the whole room). It answers when every
  PC has a result, within 30 seconds.
- **8 PCs at a time, across the server.** The WebAPI handles each request on one of its threads,
  as many as its connection limit, and refuses the rest (HTTP 429). A sign-in to a PC that doesn't
  answer holds a thread for 15 seconds, and watched screens need theirs.
- **For each PC:** its existing connection, or a sign-in with the key it trusts, then
  `PUT feature/<uid>`.
  - Timeouts: the sign-in 20 s (the WebAPI gives up at 15), the command 5 s, and the lock's
    confirmation 3 s, as for one PC.
  - A PC that failed in the last 30 seconds isn't tried again (ADR 0013).
  - What's left at 30 seconds is reported as "zaman aşımı".
  - **A new connection is waited for, up to 8 s, before anything is sent** (found on a test VM,
    2026-12-22). The WebAPI answers the sign-in before the connection is up; until the first
    picture arrives it shows every lock as off, and closing it drops the command. An unlock was
    reported as done while the PC stayed locked.
  - **A lock that's showing is gone before the other starts:** the keyboard lock keeps the picture
    that was on the screen when it started.
- **What "done" means:**
  - Locks: the PC reports the lock. For an unlock, it's asked a second after the command.
  - Everything else: Veyon accepted the command. The WebAPI only queues it on the connection, and
    can't tell whether the PC carried it out. Sign-outs and shutdowns show in the PC list at the
    next check-in.
- **Connections:**
  - One per PC, shared with the screens. One the screens already had is left as it was.
  - One the action opened itself is closed once the command is out: after the lock is confirmed,
    or a second after the command, still within its slot of eight. Closing at once could drop the
    queued command.
  - So an action adds at most 8 connections (about 140 MB) to what's being watched.
  - A sign-out, restart or shutdown drops the connection anyway: on Windows, Veyon restarts its
    server at every sign-in and sign-out.
- **The WebAPI's limit goes from 32 to 40 connections,** set when its container starts
  (`veyon-cli config set WebAPI/ConnectionLimit 40`): a watched room of 30, a live view and one
  action's eight.
- **One action per room at a time.** A second one, a double click for example, gets "Bu derslikte
  bir işlem sürüyor." (409).
- **No retries.** The teacher can click again.

### In the dashboard

- **A bar above the thumbnails:** "Ekranları kilitle", "Kilitleri aç", and a menu with the rest.
  With PCs ticked it says how many ("3 seçili").
- **The result is one toast with counts,** such as "27 kilitlendi · 2 kapalı · 1 ulaşılamadı:
  LAB1-04". PCs are named only when they failed.

### Records and personal data

- **Değişiklikler** records one entry per action, as for the one-PC lock: who, the action, the
  room, the PCs (or "tümü") and the counts. It's kept a year and read by admins (ADR 0009).
  - Messages: the entry itself, without the text. The text is kept apart, **7 days**, so the
    school can check what was sent (below).
  - Websites: the host only (`eba.gov.tr`). A path or query can hold a name, or a link to a
    student's work.
  - Programs: the entry's name.
  - No students: an entry names PCs, not who was signed in.
- **The server log** has the same line, plus each failed PC's reason. Never the text or the full
  address.
- **A message's text is kept 7 days, then deleted.** Admins read it from the action's entry in
  Değişiklikler; teachers see only their own. A message can name a student, so it isn't kept
  longer than a school needs to answer "what was sent to the room?".
- **The full address lives only for the request.** The WebAPI's own debug log blanks every
  feature's arguments.

### Teacher PCs

- **Never part of a room action,** even when named. The dashboard already leaves them out of
  Ekranlar.
- They don't trust their room's key (`key_for`). The server's own key may open them, but locking
  or shutting down the teacher's PC from its own room's bar would shut the teacher out. Veyon
  Master skips its own PC when it locks, for the same reason.

### With the live view's lock

- **The same Veyon feature, and the PC's own state is the truth.** After a room lock, the live view
  shows "Kilidi aç"; unlocking one PC there leaves the rest locked.
- **A lock lives in the student's session.** It ends at sign-out or restart, and at the sign-in
  screen Veyon locks nothing, so the next student never inherits it.
- **A lock outlives the server's connection.** A PC that drops off the Wi-Fi while locked stays
  locked until it's back and unlocked, or restarted.

### With the offline unlock (ADR 0005)

- **No change.** A PC in offline mode can't reach the DC, which runs on the same server as the PC
  server (ADR 0011), so it normally can't be reached for actions either: it shows as off and is
  skipped.
- **If a PC reaches the PC server but not the DC,** the offline account's session is an ordinary
  session. The actions work, and a sign-out wipes its profile; once the DC is back, the agent
  disables the account at that sign-out.

### What stays in Veyon Master

- **Remote control:** the WebAPI has no mouse or keyboard input (ADR 0014's button stays).
- **Screen broadcast** (Veyon's "Demo"):
  - Veyon's source allows driving it through the WebAPI. The demo server runs on the PC being shown,
    the others connect to it on port 11400, and Master only coordinates.
  - It stays in Master for now. That traffic runs between PCs, which ADR 0006's Wi-Fi test hasn't
    cleared. Showing the teacher's screen needs the server's own key on the teacher PC, and a
    teacher on a phone has no screen to show.
  - Showing one student's screen to the room is a candidate for a later ADR, after the Wi-Fi test.
- **File transfer and screenshots:** the WebAPI refuses them by name, because they would read and
  write files as the WebAPI's own process.
- **Remote sign-in:** it needs a student's password, which our code never handles. It's off in
  Master's config.
- **Power on (Wake-on-LAN): not possible through the WebAPI.**
  - Every feature needs a signed-in connection to the PC first, and a PC that's off has none.
  - Veyon sends the wake-up packet from the machine running the feature, with a MAC address that
    the WebAPI's connections don't have.
  - Lab PCs are on Wi-Fi, where waking from shutdown is rarely supported. It's off in Master's
    config too.
- **In the teacher program: a "Veyon Master" button** where Master is installed (teacher PCs, ADR
  0014). `hello` also reports `master`, and a `master` message starts `veyon-master.exe`, which
  uses the room's private key that only that PC holds. A teacher's own laptop has no Master and no
  button.

### Veyon facts (4.11.7 source)

- `PUT /api/v1/feature/<uid>` with the `Connection-Uid` header and
  `{"active": true|false, "arguments": {...}}`. The WebAPI checks the connection and the feature,
  runs it on that one PC, and answers without waiting for the PC.
- The server finds features by name in `GET feature`, as it does for the lock, so a missing one
  gives a clear error.
- A PC ignores features listed in its config's `DisabledFeatures`. Lab PCs disable none; teacher
  PCs disable power on, remote sign-in, screenshots, user identification, and "install updates and
  shut down" (ADR 0006).

| Feature | UID | Arguments |
| --- | --- | --- |
| `ScreenLock` | `ccb535a2-1d24-4cc1-a709-8b47d2b2ac79` | none; `active: false` unlocks |
| `InputDevicesLock` | `e4a77879-e544-4fec-bc18-e534f33b934c` | none |
| `TextMessage` | `e75ae9c8-ac17-4d00-8f0d-019348346208` | `text` (rich text, cleaned on the PC, at most 64 KiB), `title` (at most 256), `icon` (1: information) |
| `OpenWebsite` | `8a11a75d-b3db-48b6-b9cb-f8422ddd5b0c` | `websiteUrls`: a list |
| `StartApp` | `da9ca56a-b2ad-4fff-8f8a-929b2927b442` | `applications`: a list of command lines, split at spaces unless the program is in quotes |
| `UserLogoff` | `7311d43d-ab53-439e-a03a-8cb25f7ed526` | none |
| `Reboot` | `4f7d98f0-395a-4fff-b968-e49b8d0f748c` | none |
| `PowerDown` | `6f5a27a0-0e2f-496e-afcc-7aae62eede10` | none |
| `PowerDownDelayed` (not used) | `352de795-7fc4-4850-bc57-525bcb7033f5` | `shutdownTimeout`, seconds (default 60): a countdown with no cancel |

Not offered: `PowerOn` (`f483c659-…`), `PowerDownConfirmed` (asks the student), and
`InstallUpdatesAndPowerDown`.

## Consequences

- **Teachers can run a room from any device on the school network,** without Veyon Master, and
  every action is recorded.
- **Memory:** an action on a room nobody watches adds at most 8 connections at a time, about
  140 MB. At its new limit of 40, the WebAPI peaks at about 700 MB. That's over the stack's 1 GB
  target only while screens are in use, as ADR 0013 says.
- **A dashboard session can now disrupt a lesson** (sign-outs, shutdowns). A stolen teacher
  password reaches only that teacher's rooms, from the school network (ADR 0012), and the record
  shows who did it. Teacher PCs' Veyon Master can already do all of this.
- **Veyon's access rules on the PCs,** which must allow the server's address (ADR 0013), now gate
  actions too.
- **A command to a PC that dropped off the Wi-Fi** since its last check-in is reported as sent
  but does nothing: the WebAPI drops it on a dead connection without saying so.
- **Adds to ADR 0013** (the one-PC lock is unchanged) and **ADR 0014** (the `master` message).
- **Settled when it was accepted:**
  - Message texts are kept 7 days.
  - "Kapat" shuts down at once, without Veyon's 60-second countdown (`PowerDownDelayed`): the
    confirmation dialog is the warning.
  - Teachers can restart and shut down their rooms' PCs, as Veyon Master allows.
  - The message window's title is the sender's name.
  - One program list for the whole school.

## To test

- Each action on the trial laptop through the WebAPI:
  - a message with Turkish letters and line breaks; a site; a program from the list;
  - a sign-out, then the agent's wipe; a restart; a shutdown.
- Switching between the two locks; a lock at the sign-in screen; a message to a PC at the sign-in
  screen, which must not appear after the next sign-in.
- A room of PCs (the test VM and the laptop, plus PCs that are off): timings at 8 at a time, the
  results, the toast.
- The limit of 40 connections, with one room watched and an action on another.
- The full address absent from the server log, the change record and the WebAPI's log; the
  message text absent from all three, and gone from the database after 7 days.
