# 0038: Students in connected apps, and a list of people for them

- Status: Proposed
- Date: 2026-12-29
- Builds on ADRs 0028 (connected apps), 0030 (usernames) and 0037 (start page), and changes ADR 0028's "for teachers and lab
  admins" and ADR 0037's "students are refused here" for apps that let students in.

## Context

- An app for clubs and events needs students to sign in, and needs to show staff a list of people to add as members.
- So far connected apps let in teachers and lab admins only, by one rule for all of them.
- Usernames change and go to someone else later (ADR 0030), so an app can't keep things under them.
- The registry knows everyone, but its one token can change AD: an app must never have it.
- The first admin is made by `mlab first-admin`, straight in AD, so the registry doesn't list them.
- Options for the list:
  - **Each app reads AD.** Every app would need an account there and the code for it, and AD has no lasting ID of ours.
  - **The door sends the ID with each request.** It says who is there, not who else could be added.
  - **A read-only list from the registry, with its own token.** Chosen.

## Decision

- **`MLAB_APPS` gets an optional last field, `students`**: empty (staff only, as before), `inside`, or `everywhere`. Apps
  without it behave as they did.
- **The rule is one function**, `may_use_app` in `mlab_pcs/admission.py`, asked by the door at sign-in and again at every request,
  and by the start page. So a changed setting counts at once, and a cookie carried from the inside address doesn't work at the public one.
- **The app gets `X-MLab-Role: student`.** Students are the accounts in the registry's students' OU that have no staff role.
- **No second factor for students**, also with `MLAB_PCS_OIDC_MFA=everyone`: they have no page to turn one on. Nothing changes
  for staff in the same app.
- **Authelia's public policy** still refuses all but staff, except for the clients of `everywhere` apps and the start page's.
  There the PC server decides alone, as it does inside.
- **A temporary password** is replaced on the sign-in page as inside (ADR 0024), and from outside once some app is open to
  students there. Until then the account gets into no app.
- **A disabled student, or one with a new temporary password, is out at once** when it's done in the dashboard, else within the hour.
  Renaming or deleting an account ends its sessions.
- **The start page is for students too, at the public address**, once an app is open to them there. It lists only those apps, without
  the dashboard, files or "Hesabım". A student's session there gets three requests: who they are, the list and the pins. The database
  refuses a student's session for the dashboard. Inside, the start page is part of the dashboard, so students don't have it there.
- **`GET /api/directory/people`** on the registry's loopback address lists everyone: registry ID, username, name, student/teacher/admin,
  this year's class, active or not. It has a token of its own (`MLAB_DIRECTORY_TOKEN`, made by `bootstrap.sh`), which opens nothing
  else; the registry's own token doesn't open it. Without a connected app it's off.
- **The ID never changes.** Apps keep things under it. Someone no longer in the list was deleted, and the app deletes what it
  has about them.
- **`mlab-registry adopt-staff`** takes staff accounts made without the registry into it. `mlab first-admin` and every
  `bootstrap.sh` run it. In AD it changes only such an account's CN, to its username, where the registry looks for it.

## Consequences

- An app with the token has the names and classes of all students. That's more than most apps need, so it's given by hand, app by app.
- The app must check roles itself: a student is now a valid visitor.
- The registry listens on the loopback, so an app in a container needs the host's network to ask it.
- The first admin now shows up in Personel, and can be changed there like anyone else.
- `MLAB\\Administrator` has none of our roles and gets into no app, as before.
- Staff accounts made by hand outside the staff OU, or without a dot in the username, still aren't in the list.
- Whether the tunnel may carry student data stays open (ADR 0003). Students' access from outside is switched off per app with `inside`.
- Students can't yet change a password that isn't temporary on the web; on a school PC, Windows does it.
