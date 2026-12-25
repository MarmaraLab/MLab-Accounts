# 0008: Lab PC activity log, built but off until the school approves it

- Status: Accepted (2026-12-20)
- Date: 2026-12-15

## Context

Teachers asked to look back at what happened on a lab PC: who was signed in, which apps they
opened, and which sites they visited, and when. Veyon's live view (ADR 0006) shows only the
present.

The students are minors, and this is a record of what each of them did. ADR 0006 already limits
screen monitoring to live view with no recording. A log of activity is a recording, so it needs
the school's own decision, as data controller: its purpose, who may look, how long it's kept,
and how students (and possibly parents) are told. That is legal work for the school.

So the log is built now, to show the school exactly what it would record, and it stays off
unless they approve it. If they don't, it stays off for good.

Options for sites, the most invasive part:
- **The school's DNS server's log.** It shows lookups per PC address, not per user. Lab PC
  addresses on Wi-Fi change, and our DNS is Samba's, which has no query log.
- **A browser extension** sees full addresses and page titles. That's far more than a teacher
  needs, and each browser needs its own.
- **The PC's own DNS client log (chosen).** Windows can log every lookup with the program that
  made it. A test on Windows 11 showed the program's ID in each entry, so a browser's lookups
  can be told apart from Windows' own. It records domain names only: `youtube.com`, not which
  video.

## Decision

Our agent records, on lab PCs only, the parts a master switch turns on. The switch is in the
lab PC dashboard (ADR 0009), for admins, and in `mlab-pcs activity --set`:

| Part | What's recorded | How |
| --- | --- | --- |
| `sessions` | Sign-ins and sign-outs, with the user and time | The session list the agent already reads |
| `apps` | Each app opened and closed, by its name ("Google Chrome") and file | Programs running as the signed-in user, except Windows' own. What starts at sign-in (Run keys) isn't logged as opened, but its sites are: Edge, for one, runs from sign-in. |
| `web` | Each site, roughly the registered domain (`eba.gov.tr`), with the app it was looked up from. The same site from the same session is logged again only after 30 seconds (10 minutes before agent 0.13.2, 2026-12-25). | The DNS client's event channel. The agent switches it on, closes it to everyone but SYSTEM and Administrators, and sets Chrome, Edge and Firefox to use Windows' resolver instead of their own. |

- **Off by default.** With every part off, the agents record nothing and touch nothing. Turning a
  part off deletes every entry of that part on the server at once, and makes the agents drop what
  they haven't sent, and stop and clear the DNS log.
- **Can be locked off for good:** `MLAB_PCS_ACTIVITY_ALLOWED` on the server limits which parts the
  switch can turn on. Set to `none`, nothing can turn the log on, for when the school says no.
- **Never recorded:** full web addresses, page contents, keystrokes, screenshots, or anything on
  teacher PCs.
- **Kept apart from the agent's events:** entries go in their own table, not in the agent's log on
  the PC, which every admin can read. They're kept 14 days by default (`MLAB_PCS_ACTIVITY_DAYS`,
  at most 90).
- **Every look is logged:** each read of the log, from the dashboard or `mlab-pcs activity`,
  records who looked and with what filters, kept a year. Admins see that record in the dashboard
  and with `mlab-pcs activity --lookups`. Turning parts on or off is recorded too.
- **Who can look (ADR 0009):** admins, everything within the retention period. Teachers, only the
  rooms an admin gave them, and only today. Limiting it to their own lessons needs a timetable,
  which comes later.

## Consequences

- The school can be shown the real thing, with the switch off, and decide part by part.
- Turning it on needs, from the school: the purpose (for example misuse during lessons, not
  grading), a privacy notice that tells students, a retention period, and who may look.
- Sites are approximate. A page loads names from other companies too (`ytimg.com` next to
  `youtube.com`). A VPN app hides the sites behind it, but its launch shows up under `apps`.
- While `web` is on, browsers can't use encrypted DNS. That also suits a school's DNS filtering.
- Apps that start themselves without a Run key (some Store apps) show up as opened at every
  sign-in until they're added to the agent's list of non-apps.
