# 0004: The school registry

- Status: Accepted (2026-12-13)
- Date: 2026-12-11

## Context

ADRs 0001 and 0002 need our own registry. It turns the school's student list into Samba AD
accounts, `H:` folders with quotas and password slips, and runs the yearly lifecycle: new
students, class changes, leavers, reused numbers. It has to:
- be small and portable
- never store passwords (passwords live only in AD)
- be safe to run once a year by someone who doesn't do it often

## Decision

- **A Python command-line tool, `mlab-registry`, in `registry/`.**
  - Python because the work is LDAP, spreadsheets and Samba, and all three have mature
    libraries (`ldap3`, `openpyxl`, `xlrd`). Samba's own tooling is Python too.
  - A teacher web UI can later build on the same package.
- **State lives in one SQLite file:** people, yearly enrollments, open reviews and an event log.
  - No passwords. Names, the school number and the class are stored because matching and slips
    need them.
  - AD stays the source of truth for credentials. The registry is the source of truth for who is
    a student.
- **AD writes go over LDAPS** with a bind account, with the certificate verified.
- **Home folders run on the file server:**
  - `mkdir`, then `samba-tool ntacl set` (0.25 s per folder, no admin password needed), then
    `xfs_quota` with project ID = RID.
  - The commands run locally on the DC, or through a configurable command prefix
    (`MLAB_HOMES_EXEC`; the trial uses `docker compose exec`), in one batch per run.
- **Imports read CSV, XLSX and XLS.** The header row is detected from Turkish or English column
  names. The class comes from a column, a sheet title, or `--class`.
- **Matching** (ADR 0001) is by school number plus a Turkish-casefolded name:
  - same number and name: same person (class updated)
  - number of an active student with a different name: a **review** item, with no automatic
    action
  - number of a former student with a different name: a new person (reused number)
  - same number and name as a former student: reactivated
- **Dry run by default.** `--apply` makes the changes.
  - A full import disables active students missing from the file, after confirmation. Use
    `--partial` for mid-year additions or one-class files.
- **Slips are a printable HTML page per run** (one page per class, Turkish text).
  - The file is written mode 0600 under the data directory. Passwords are never written
    anywhere else.
  - The admin prints the file, then deletes it.
- **Generated passwords** are two words from a curated ASCII Turkish list plus two digits. A
  candidate containing a 3+ letter token of the student's name or username is regenerated,
  because AD's complexity check rejects those.

## Consequences

- One `.env` and one SQLite file: easy to move and back up with the rest of `data/`.
- The registry must run on the DC host, or reach it through the command prefix, to manage home
  folders.
- Until a delegated service account exists, the bind account is the domain Administrator.
  Replacing it is a follow-up.
- Not yet:
  - deleting leavers after the grace period (the period isn't decided)
  - staff accounts
  - the teacher web UI
- The exact e-Okul export layout is unverified: header detection is deliberately loose.
