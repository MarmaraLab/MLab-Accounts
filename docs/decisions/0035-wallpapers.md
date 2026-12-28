# 0035: Wallpapers from the dashboard, for PCs, rooms and kinds of PC

- Status: Proposed
- Date: 2026-12-28
- Adds to ADR 0006 (one school wallpaper on lab PCs) and ADR 0009 (the dashboard).

## Context

- There was one wallpaper for every PC, a file on the server (`MLAB_PCS_WALLPAPER`). Changing it took a shell there.
- It showed only on PCs in the lab PCs' OU, where Group Policy names the agent's file. General and teacher PCs have no such policy.
- Admins want their own picture for one PC, a room, or a kind of PC.

## Options

How a PC without the policy gets a picture:

- **Group Policy for the other OUs too.** People there could never choose their own, even with no picture given.
- **The wallpaper policy written into each user's registry.** It has to reach every profile, those of people who aren't signed
  in too, and be taken out of all of them later.
- **The setting Windows' own device management uses** (`PersonalizationCSP` in the machine's registry). Chosen: one place for the
  whole PC, and it leaves each person's own choice as it was.

## Decision

- **Admins add pictures in the dashboard** ("Duvar kağıtları") and give them to all PCs, a kind of PC (lab, general, teacher), a
  room or a PC. The closest one counts: PC, room, kind, all, then `MLAB_PCS_WALLPAPER`, then Windows' own. Teachers don't see it.
- **The browser makes each picture a JPEG** of at most 3840 pixels a side. The server checks it, at most 20 MiB, and leaves out
  everything but the picture, such as a camera's place. At most 50 are kept, next to the database, so they're in the nightly backup.
- **A PC gets only its own**: the config names the picture's hash, and `/api/agent/wallpaper` answers with the picture of the PC
  that asks.
- **A picture given in the dashboard is everyone's on that PC** (agent 0.17.0): the offline account's and administrators' too. Nobody can
  change it. When it's taken back, everyone's own returns. `MLAB_PCS_WALLPAPER` still shows only where Group Policy says so.
- **Those signed in see the change at once.** Windows looks at the setting only at sign-in, unless a program in the session asks. So
  the agent starts itself there as that user, for a moment.
- **Uninstalling the agent takes the setting back.**

## Consequences

- Agents before 0.17.0 show a given picture on lab PCs only, from the next sign-in.
- On lab PCs with Education or Enterprise the lock screen shows the same picture, since its policy names the same file.
- Microsoft's documentation is unclear about Windows Pro. We tried it there and on Enterprise (2026-12-28): it works on both, at
  sign-in and for someone already signed in.
- The setting's registry form isn't documented by Microsoft. If a Windows update changes it, lab PCs keep their wallpaper through
  Group Policy.
