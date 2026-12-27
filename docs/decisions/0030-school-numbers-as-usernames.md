# 0030: School numbers as usernames, and deleting accounts

- Status: Accepted
- Date: 2026-12-27
- Changes the username, number reuse and leavers parts of ADR 0001 (decisions 1 and 7), and what ADR 0010 says about deleting.

## Context

- ADR 0001 made usernames `{yy}-{number}` so that a number given to a new student never brings the old one's files, records
  or app identity with it. Students would rather type the number they already know.
- The year in the name is only needed while the old account, or anything kept under its name, still exists. Nothing deleted
  accounts until now: leavers were disabled and kept.
- The school also wants to start each year with empty home folders, except for some students' (projects, for instance).
- A student's number can change while they stay the same person, and so can their name.
- What is kept under a username: the AD account, the home folder, the activity log (ADR 0008) and the flags (ADR 0027). The
  registry's own records use an internal ID.

## Decision

- **A student's username is their school number**, `1409`. A number belongs to one account at a time, disabled ones included.
- **A number can only go to someone else once the old account is deleted.** An import does that itself for a disabled
  account under another name: the preview lists each one, and the admin confirms by typing how many accounts it disables or
  deletes. An active account under another name stays a decision for a person, as before.
- **Deleting an account** removes the AD account, the home folder, the student's records in the registry, and their activity
  log entries and flags. Account admins can do it at once, for one student, for many, or for those missing from an import.
  Disabling stays the default. The history keeps the number, the date and who did it.
- **Leavers are deleted after a waiting period**, 30 days unless changed. Account admins set the days, or turn it off, in
  the dashboard (Dönem sonu). It counts from the day the account was disabled; for accounts disabled before this version,
  from the day of the update.
- **Clearing files**, for the start of a year: Dönem sonu empties every student's home folder except those marked "Dosyaları
  saklansın". The mark is set per student, for many, or from a spreadsheet with a number column. Rows whose name doesn't match
  the account's are shown and not marked. Accounts and passwords stay.
- **The mark also protects a leaver**: while it's on, the account isn't deleted by the waiting period, by an import or by hand.
- **The same person under a new number** keeps everything: the account is renamed in AD (same SID), the folder is moved, and
  the log and flags follow. An account admin does it on the student's page. An import that has a known name under a new
  number asks (Kararlar) instead of opening a second account.
- **How the PC server learns of it:** the registry records each deletion and renaming, with its time, in a list. The PC server
  fetches the list after every change made through it, and hourly, carries it out and confirms it. It keeps the list for the
  activity log's lifetime, so entries a PC sends late, from before the change, are dropped or renamed too.
- **Accounts made before this** keep working. `mlab registry plain-usernames --apply` renames them.

## Consequences

- Easier: students sign in with their number, and what a student leaves behind is really deleted.
- Deleting can't be undone from the dashboard. The nightly backups still hold the files, until they expire.
- **Web apps for students need care.** Authelia keys OIDC `sub`, and second factors, by username, and `sub` can't be deleted
  with its command line. Nothing a student can sign in to on the web keeps anything today: the dashboard and connected
  apps (ADR 0028) are for staff. Before the first app for students, it must get an ID that isn't the username (the
  registry's or AD's `objectGUID`).
- A deleted student's Windows profile stays on the general PCs they used (ADR 0029), under their old SID. A new student with
  the number can't open it.
- Change a number while the student is signed out: Windows keeps using the old name until the next sign-in. What the log
  still gets under the old name is moved or deleted within the hour.
- On a general PC the student has used before, the first sign-in after a new number shows an error about the old Desktop
  folder. `H:` works, and signing in once more puts Desktop and Documents right (tested on Windows 11). Lab PCs aren't
  affected: they delete profiles.
- Usernames are easier to guess. They never were a secret; passwords and the lockout protect accounts.
- Staff usernames are still never reused (ADR 0010), and staff accounts are only disabled.
