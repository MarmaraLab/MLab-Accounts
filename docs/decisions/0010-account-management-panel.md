# 0010: Account management in the dashboard

- Status: Accepted (2026-12-20)
- Date: 2026-12-19

## Context

The registry (ADR 0004) is a command line on the server: `import`, `reset`, `review`, `list`. The
school staff who handle student lists don't use SSH. Teacher and admin accounts aren't made by
anything yet; in the trial they were made by hand. And a student who forgets their password in a
lesson needs a new one then, not after someone logs in to the server.

The dashboard (ADR 0009) already signs teachers and admins in with Windows, and is meant to grow
into the school's larger lab app.

## Decision

**An Accounts section in the dashboard.** The dashboard moves from `apps/lab-pcs/dashboard/` to
`apps/dashboard/`: it's no longer only about lab PCs. Its sections:

| Section | What it does |
| --- | --- |
| Students | Search by name, number, username or class. A student's page shows their classes by year and their history; there an account admin fixes the name, changes the class, or disables and re-enables the account. Account admins can also tick students in the list (or a whole class at once) to reset their passwords, move them to a class, or disable and re-enable them together. |
| Password reset | A new initial password, shown once, to read out or print. The student must change it at the next sign-in. |
| Import | Upload the school's `.xlsx`, `.xls` or `.csv`. A preview shows who would be created, moved, brought back or disabled, and what needs a decision. Nothing changes until it's confirmed. The new accounts' slips come back as a page to print. Its Decisions tab holds the reused-number cases (ADR 0004) as buttons: the same student, a new one, or ignore the row. |
| Staff | Add a teacher or admin with their name and role; disable one who leaves; reset their password. |
| History | Every change, with who made it. |

**Who can do what:**

| | Teacher | PC admin | Account admin |
| --- | --- | --- | --- |
| Reset a student's password | Yes | Yes | Yes |
| Find a student: by name, number or username, at most 20 results, active students only | Yes | Yes | Yes |
| The full student list, a student's page and history | No | No | Yes |
| Import, decisions, edit students, actions on many students at once | No | No | Yes |
| Staff: add, disable, reset, change role | No | No | Yes |

Teachers can reset any active student's password, not only their own classes': there's no
timetable yet. Each reset is recorded with the teacher's name.

Account admins are members of a new AD group named in `MLAB_PCS_ACCOUNT_ADMINS`, for IT and
whoever handles the student lists. They need not be teachers or PC admins: one who is neither
signs in to the dashboard and sees only Accounts. The dashboard's other roles (ADR 0009) are
unchanged.

**Staff accounts:**
- The username is `name.surname`: the first given name and the whole surname, lowercase, with
  Turkish letters spelled in ASCII (`ç→c ğ→g ı→i İ→i ö→o ş→s ü→u`) and spaces, hyphens and
  apostrophes dropped. "Ayşe Nur Kaya-Öztürk" becomes `ayse.kayaozturk`. If the name is taken,
  a number is added (`ayse.kaya2`), and it's cut to fit AD's 20 characters.
- Like students' usernames (ADR 0001), a staff username is never given to anyone else, and it
  doesn't change when the name does.
- Accounts go in `OU=Staff` under the registry's OU. The role sets the group: teacher, PC admin,
  and optionally account admin, each named in the registry's settings.
- Staff get an `H:` home folder like students, with their own quota (`MLAB_QUOTA_STAFF`, 5 GB by
  default). The lab PCs redirect Desktop and Documents to `H:` for everyone who signs in.
- Their initial password follows the slip rules: two words and two digits, changed at the first
  sign-in.
- Someone who leaves is disabled, not deleted. When disabled accounts are deleted is still open.

**Passwords** are made by the registry, set in AD, and shown once in the browser. They're never
stored, and never written to the server's logs. The command line still writes its slip files.

Searches carry student names in their URLs, so neither server logs those: the registry keeps no
access log, and the PC server's leaves out query strings.

**The registry runs as its own service.** `mlab-registry serve` listens on the server itself
only. It holds the credentials that change AD, and it runs the home-folder commands. The PC
server holds neither:
- The PC server signs the user in (ADR 0009) and passes `/api/accounts/...` requests on to the
  registry, with the user's account and what they may do.
- The registry trusts those requests only with a shared token from both servers' settings
  (`MLAB_PCS_REGISTRY_TOKEN` and `MLAB_REGISTRY_TOKEN`).
- Whoever takes over the PC server could still ask the registry for changes, as anyone who signs
  in. This split narrows the PC server's reach but doesn't remove it. The PC server could already
  install software on every PC (ADR 0007), so it needs that level of protection anyway.

**Imports from the browser:**
- The uploaded file is read and deleted at once. The preview is kept in memory for 30 minutes.
- Applying a preview is refused if a student changed after it was made, by another import, an
  edit or a decision. Password resets and staff changes don't count: they can't change a plan.
- Disabling students needs their number typed in, as on the command line.

**Actions on many students** go to the registry as one request, of at most 1,000 students. The
registry does each student on its own: one that AD refuses is reported with the reason, and the
others still go through, so a refusal halfway never loses the passwords already set. Class groups
and home folders are updated once, at the end. Teachers reset one student at a time.

**Every change is recorded** with who made it: from the dashboard, the user's account; from the
command line, `<user> (command line)`.

## Consequences

- A teacher could reset a student's password and sign in as them. The student would find their
  password no longer works, and the reset is recorded with the teacher's name. This is accepted
  so that forgotten passwords get fixed during the lesson.
- An import of hundreds of new students runs within one request and can take minutes.
- The server runs one more process. It's small, and the deploy bootstrap starts it with the
  others.
- Staff are added one at a time. Importing a staff list could reuse the student import later.
- The interface is in Turkish, like the rest of the dashboard, and so are the registry's messages it shows.
