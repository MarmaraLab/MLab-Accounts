# mlab-registry

The school registry (ADR 0004). It reads the school's student list and keeps Samba AD in step:
- accounts with never-reused `{yy}-{number}` usernames (ADR 0001)
- class groups
- `H:` home folders with per-student quotas
- printable password slips

It also runs the yearly lifecycle: class changes, leavers, returning students and reused
numbers, and makes staff accounts (ADR 0010).

Day to day it's used from the dashboard's Accounts section (ADR 0010), through `mlab-registry
serve`. The command line below does the same jobs on the server.

## Use

```sh
cp .env.example .env              # then fill it in
uv run mlab-registry import students.xlsx            # dry run: shows the plan, changes nothing
uv run mlab-registry import students.xlsx --apply    # creates/updates accounts, writes slips
uv run mlab-registry review                          # conflicts that need a human decision
uv run mlab-registry reset 26-1409                   # new initial password + slip
uv run mlab-registry list --class 9-A
uv run mlab-registry homes --apply                   # every account's H: folder and quota again (below)
uv run mlab-registry serve                           # the web service for the dashboard (below)
```

- **Full import vs `--partial`.** A full import treats the file as the complete list of
  current students, so active students missing from it are **disabled** (you are asked to
  confirm). Use `--partial` for mid-year additions or a file covering only some classes.
- **Year.** `--year` sets the school year by its first calendar year. The default is the
  current school year, which starts in July.
- **Slips** are written to `MLAB_SLIPS_DIR`, readable only by you. Print the file, hand slips out
  by class, then delete the file: passwords aren't stored anywhere else.
- **Reviews.** A school number that belongs to an active student but comes with a different
  name is never guessed at. It becomes a review item. Resolve it with
  `review resolve ID --same` (the same student, renamed) or `--new` (a reused number: the old
  account is disabled and a new one created).

## The web service (`serve`, ADR 0010)

`mlab-registry serve` answers the dashboard's `/api/accounts/...` requests, which the PC server
(`apps/lab-pcs/server`) passes on after signing the user in. It listens on a loopback address
(`MLAB_REGISTRY_LISTEN`, `127.0.0.1:8450` by default) and accepts only requests carrying
`MLAB_REGISTRY_TOKEN`, the same secret as the PC server's `MLAB_PCS_REGISTRY_TOKEN`. The PC server
says who the user is and what they may do:
- **reset:** everyone signed in to the dashboard (teachers, PC admins, account admins) can find an
  active student, at most 20 results, and reset their password.
- **accounts:** account admins (`MLAB_PCS_ACCOUNT_ADMINS` on the PC server) also get the student
  list and pages, imports, decisions, student edits (also `POST /students/bulk`: one action on up
  to 1,000 students, each done on its own, with the ones that failed listed), staff and the
  history.

New passwords go back to the browser once, with a printable slip page; nothing is written to
`MLAB_SLIPS_DIR`. The service keeps no access log, since searches carry student names. Every
change is recorded with the dashboard user's account; changes from the command line record
`<user> (komut satırı)`.

**Staff accounts** are `name.surname` (first given name, whole surname, ASCII), never reused, in
`OU=Staff`, with an `H:` folder (`MLAB_QUOTA_STAFF`) and the groups their role needs:
`MLAB_TEACHERS_GROUP`, `MLAB_ADMINS_GROUP` and `MLAB_ACCOUNT_ADMINS_GROUP`. Those groups must
exist; they're the ones the PC server's dashboard settings name.

## Home folders after a restore (`homes`)

The nightly backup (ADR 0011) keeps the home folders' files, owners and ACLs, but not their XFS
quota projects. `mlab-registry homes` (a dry run unless `--apply`) sets them again, and also
repairs folders and quotas that drifted:
- **Which accounts:** every student and staff account in the registry's database, disabled ones
  too (leavers keep their folders). Name usernames to do only those; `-v` lists every account.
- **What each gets:** what account creation gives it, with the same commands: the folder, its NT
  ACL (hand changes to the top folder's ACL are undone), and an XFS project with the account's RID
  as its ID and a hard limit of `MLAB_QUOTA_DEFAULT` (students) or `MLAB_QUOTA_STAFF` (staff).
  With `none`, no project is set and existing limits stay as they are.
- It doesn't contact AD: the SIDs come from the database. `xfs_quota` tags every file in a folder,
  so a restore takes a while; progress shows every 100 folders, and re-running is safe.

## Where it runs

AD is changed over LDAPS. Home folders, their ACLs (`samba-tool ntacl set`) and XFS quotas need
commands on the file server: the registry runs them locally, or behind `MLAB_HOMES_EXEC`.

To run against the local trial (`spikes/samba-ad-trial/`), see `.env.example`.

## Develop

```sh
uv sync
uv run pytest
```

Tests use synthetic data only. Real student lists belong in `data/` (gitignored).
