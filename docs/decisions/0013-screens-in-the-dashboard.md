# 0013: Screens in the dashboard, through Veyon's WebAPI

- Status: Accepted (2026-12-20)
- Date: 2026-12-20

## Context

- **Today, Veyon Master on a teacher's PC** watches a room's screens (ADR 0006). That needs a
  teacher PC in each room, and a school Wi-Fi that lets that PC reach the lab PCs.
- **Teachers can now open the dashboard from any device,** their phone included (ADR 0012).
- **Veyon's WebAPI** (since 4.5; we run 4.11.7) hands out a PC's screen as a still image and
  starts features such as the screen lock. It has no mouse or keyboard input and no video. It can
  run on one machine and connect to the PCs from there.
- **Typical use:** one teacher watching one room of about 30 PCs.

Three ways to put screens in a web page were weighed:

| Way | Server cost | Remote control | Our own code |
| --- | --- | --- | --- |
| **The WebAPI's images** | Moderate: it decodes each PC's stream and makes JPEGs | No | A client for its REST API |
| Passing the raw Veyon connection to a browser VNC viewer (noVNC) | Least: bytes passed along | Yes | Veyon's undocumented sign-in, rebuilt from its source: security code by hand that a Veyon update could break |
| Re-encoding screens as video (WebRTC) | Heavy: a video encoder per stream | No | A media pipeline |

## Decision

**The WebAPI's images.** Veyon Master stays for remote control and screen broadcast.

**Where it runs:**
- The WebAPI is a container next to the PC server (`veyon-cli webapi runserver`), from Veyon's
  own Ubuntu package. It listens on the server's loopback only and holds no keys.
- The PC server signs in to each PC with a Veyon key pair that PC already trusts (ADR 0006):
  - **A lab PC in a room:** its room's own key pair (`room-<room>`, agent 0.9.0), which the server
    keeps in its database and hands out with `MLAB_PCS_VEYON_CONFIG`. Then screens need only
    `MLAB_PCS_VEYON_WEBAPI`.
  - **Any other PC** (a teacher PC, which doesn't trust its own room's key, or a PC in no room):
    an optional configured key pair, `MLAB_PCS_VEYON_KEY_NAME` and the private key's file,
    `MLAB_PCS_VEYON_PRIVATE_KEY`. Without it, those PCs show no screen.
  - A connection made with a room's old key isn't reused after `mlab-pcs rooms veyon-key`; the
    server signs in again with the new one, which the PC trusts from its next check-in.
- The key travels in each sign-in request, so `MLAB_PCS_VEYON_WEBAPI` may be plain HTTP only on
  the same machine.
- One connection per PC is shared by everyone watching it. The WebAPI drops a connection after a
  minute without requests, and the server signs in again when needed.

**Who sees what:** the same as the PC list.
- Teachers see their rooms' PCs, and admins see every PC.
- Account admins without a lab role see none.
- The server checks every picture request, not only the page.

**In the dashboard ("Ekranlar"):**
- **A room's thumbnails:** 480 pixels wide, every 2 seconds. They pause while the tab is hidden
  or a live view is open.
- **A live view of one PC:** 1280 pixels wide, up to 6 pictures a second. It's one long response
  that a plain `<img>` plays (MJPEG).
  - An unchanged screen sends nothing.
  - Each new picture is sent twice: Chrome shows a picture only once the next one starts, so the
    copy brings it up at once.
- **A screen lock button,** recorded in Değişiklikler. The server waits until the PC says it's
  locked (about a second).
- **When the live view stops:** when the dialog closes, when the session ends (checked every
  30 seconds), or when the PC stops answering.
- **PCs that are off:**
  - PCs that haven't checked in are shown as off and never asked.
  - A PC that doesn't answer is left alone for 30 seconds, because the WebAPI waits 15 seconds on
    each failed sign-in.

**Nothing is kept:** no screenshots are stored. The server log says who watched which PC live, and
for how long.

## Measured (trial, 2026-12-20)

**Setup:** the WebAPI in Docker on the development machine, and the Windows laptop at its lock
screen (1920×1080). Several connections to the one laptop stand in for a room.

| Load | WebAPI CPU (one core) | WebAPI memory | Pictures |
| --- | --- | --- | --- |
| Nobody watching | ~0% | 6–45 MB | |
| 1 PC, thumbnails | 0.2% | +~15 MB | 7 KB, 2 ms |
| 10 PCs, thumbnails | 1.5% (peak 5%) | 200 MB | 6 KB, 4 ms |
| 30 PCs, thumbnails | 10% (peak 60%, while connecting) | 510–560 MB | 6 KB, 4 ms |
| 1 PC, live at 6 a second | 2.6% | +15 MB | 30 KB, 3 ms |

- **Per watched PC:** about 17 MB.
- **Memory after a session:** by default glibc kept most of the memory of closed connections. It
  grew from about 460 to 765 MB over three rounds of 30. With `MALLOC_ARENA_MAX=2`, most of it
  went back (33 MB and 267 MB after closing), at the same peak.
- **The laptop's Veyon service,** serving up to 30 connections at once: about 12% of one core on
  average. A real PC serves one.
- **The PC server process:** 47 MB, with no measurable CPU.
- **In Chrome:** thumbnails, the live view and the lock worked, signed in as `ogretmen1` with a
  password.
- **Not measured:** moving pictures such as video, which mean more traffic from each PC and more
  decoding. Also not measured: a real room of separate PCs on the school Wi-Fi.

## Consequences

- **Memory while a room is watched:** about 550 MB. That's over the stack's 1 GB target, but fine
  on the 6 GB production server.
  - Several rooms watched at once would need a limit, for example one room per teacher.
  - The WebAPI's default limit is 32 connections: one room of 30 fits, two don't.
  - The WebAPI runs with `MALLOC_ARENA_MAX=2`.
- **The server holds every room's Veyon private key,** so whoever controls the server can view
  every screen. The server can already install software on every PC (ADR 0007).
- **Veyon's access rules on the PCs** (ADR 0006: teachers, for their own room) must also allow
  the server's address. The trial has no such rules.
- **The traffic runs from the server to the PCs,** not from a teacher's PC to the PCs. Where the
  Wi-Fi blocks traffic between wireless devices but not to a wired server, this may keep
  monitoring working without ADR 0006's fallback. To test at school.
- **Watching screens is monitoring of (probably) minors.** It falls under the same school
  approval that Veyon Master needs.
  - Open: record each view in the database, as the activity log records each read (ADR 0008).
  - Open: a switch in the dashboard.
- **ADR 0011 gains a fifth container,** started only when screens are set up.

## To test before accepting

- Moving content (a video playing) on several PCs: CPU, memory and Wi-Fi traffic.
- A real room on the school Wi-Fi, with the server wired.
- Veyon access rules that allow the server and teacher PCs only.
- Two teachers watching the same room, and a teacher on a phone through password sign-in.
