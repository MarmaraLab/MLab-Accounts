# 0029: General PCs for authorized students

- Status: Accepted
- Date: 2026-12-27

## Context

- A lab PC (ADR 0006) lets every student sign in, and deletes their profile and what they left on the disk when they sign
  out. That suits a room that a new class enters every hour.
- The school also wants PCs that some students use like their own: only the students who may, with their profile (settings,
  browser, installed per-user programs) still there the next day. Staff still see and control them through Veyon, and the
  agent stays out of the students' reach.
- Who may sign in at a PC is Windows' "Allow log on locally" right. Ways to set it:
  - **group policy on an OU**: only as right as the PC's place in AD, which changing the role in the dashboard doesn't move,
    and it takes up to two hours to apply;
  - **the agent signs people out who aren't allowed**: they get in first, and get a profile;
  - **the agent sets the right**: follows the role in the dashboard, and works without the server once it's set.

## Decision

- **A third role, `general`** ("genel bilgisayar"), next to lab and teacher, chosen in Bilgisayarlar or with
  `mlab pcs role general <pc>`.
- **Only authorized students and staff sign in.** The agent limits the "Allow log on locally" right to the PC's
  administrators, the offline account and four AD groups: teachers, PC admins, account admins and `MLab General PC Users`.
  Windows refuses everyone else at the sign-in screen. The agent looks every minute, and puts the original list back when the
  role changes or it's uninstalled. If it can't find one of the groups in the domain, it changes nothing and reports it.
- **Account admins authorize students** in Öğrenciler, one or many at a time. It's one list for all general PCs. The registry
  keeps it and the AD group in step. It counts from the student's next sign-in: someone signed in stays in.
- **Profiles stay**, with no time limit. Students' files in the shared folders stay too, and those folders aren't closed.
  Desktop and Documents are on `H:` as on lab PCs.
- **The classroom code** (ADR 0005) opens a general PC in a limited mode: the shared offline account, a normal user without
  `H:` that can't open the students' profiles. What it leaves behind is wiped when it signs out, and nobody else's.
- **Everything else is as on a lab PC**: Veyon and the room's actions, app installs, Windows updates, the Wi-Fi lock, the
  recovery menu off, and the activity log when it's on.
- **Students are normal Windows users**, not administrators, so the agent's files, service and settings need an administrator,
  as on lab PCs.
- **It needs agent 0.14.0.** The server refuses the role for a PC with an older one, which would let anyone sign in. The
  configuration also says "no wipe" in the way older agents understand.
- **Making it a lab PC deletes the profiles on it**, so the dashboard asks first, and `mlab pcs forget` refuses a general PC:
  one that checks in again would come back as a lab PC.
- **`OU=GeneralPCs`** has the lab PCs' policies without the forced wallpaper. The role works in any OU; only the wallpaper differs.

## Consequences

- A stolen or shared general PC holds students' browser data and saved sign-ins. Lab PCs never do.
- Profiles pile up on the disk, and nothing removes them. An administrator deletes one by hand when a student leaves.
- Taking the permission away doesn't sign anybody out: use "Oturumu kapat" in Ekranlar.
- Without the DC, students who signed in to the PC before still can, by Windows' cached sign-in, with the permissions they
  had then.
- Students can fill the shared folders and leave each other files there.
