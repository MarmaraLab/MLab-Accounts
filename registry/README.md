# mlab-registry

The school registry (ADR 0004). It reads the school's student list and keeps Samba AD in step:
- accounts with never-reused `{yy}-{number}` usernames (ADR 0001)
- class groups
- `H:` home folders with per-student quotas
- printable password slips

It also runs the yearly lifecycle: class changes, leavers, returning students and reused
numbers.

## Use

```sh
cp .env.example .env              # then fill it in
uv run mlab-registry import students.xlsx            # dry run: shows the plan, changes nothing
uv run mlab-registry import students.xlsx --apply    # creates/updates accounts, writes slips
uv run mlab-registry review                          # conflicts that need a human decision
uv run mlab-registry reset 26-1409                   # new initial password + slip
uv run mlab-registry list --class 9-A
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
