"""`mlab-registry homes`: every account's folder, NT ACL and quota again, e.g. after a restore
(ADR 0011). Fake directory and fake file server; synthetic names and numbers."""

import pytest

from mlab_registry import cli, homes
from mlab_registry.apply import Registry
from mlab_registry.config import Config
from mlab_registry.db import Database
from mlab_registry.plan import make_plan
from mlab_registry.sources import Row

from conftest import FakeDirectory


@pytest.fixture
def server(tmp_path, monkeypatch):
    """A registry with three students (one left) and two staff (one left), made the usual way.
    Returns a runner for the command line and the home jobs account creation gave."""
    for key, value in {"MLAB_DB": str(tmp_path / "r.sqlite3"), "MLAB_HOME_SHARE": r"\\dc1.ad.example.org\users",
                       "MLAB_HOMES_PATH": "/srv/users", "MLAB_HOMES_EXEC": "",
                       "MLAB_QUOTA_DEFAULT": "1g", "MLAB_QUOTA_STAFF": "5g"}.items():
        monkeypatch.setenv(key, value)
    db, created = Database(tmp_path / "r.sqlite3"), []
    reg = Registry(Config.from_env(), db, FakeDirectory(), write_slips=False,
                   ensure_homes=lambda jobs: created.extend(jobs) or [j.username for j in jobs])
    reg.apply(make_plan([Row("1409", "Ayşe Nur", "Yılmaz", "9-A", "t"), Row("663", "Işıl", "Çelik", "9-A", "t"),
                         Row("100", "Can", "Er", "12-B", "t")], db.people(2026), 2026))
    reg.set_active("26-100", False, 2026)
    reg.add_staff("Şükrü", "Öztürk", "teacher")
    reg.add_staff("İpek", "Işık", "admin", accounts=True)
    reg.update_staff("ipek.isik", active=False)
    db.close()

    calls = []
    monkeypatch.setattr(homes, "ensure", lambda cfg, jobs: calls.append(list(jobs)) or [j.username for j in jobs])

    def run(*args):
        calls.clear()
        return cli.main(["--env-file", str(tmp_path / "no.env"), "homes", *args]), calls

    return run, created


def test_a_dry_run_counts_and_changes_nothing(server, capsys):
    run, _ = server
    code, calls = run()
    out = capsys.readouterr().out
    assert code == 0 and calls == []
    assert "students      3  (2 active, 1 disabled), quota 1g each" in out
    assert "staff         2  (1 active, 1 disabled), quota 5g each" in out
    assert "Dry run" in out and "26-1409" not in out  # names only with -v

    run("-v")
    out = capsys.readouterr().out
    assert "26-100                student  disabled  1g" in out
    assert "ipek.isik             staff    disabled  5g" in out


def test_apply_gives_every_account_what_creation_gave_it(server, capsys):
    run, created = server
    code, calls = run("--apply")
    assert code == 0
    jobs = [j for call in calls for j in call]
    assert sorted(jobs, key=lambda j: j.username) == sorted(created, key=lambda j: j.username)
    assert {j.username: j.quota for j in jobs} == {"26-1409": "1g", "26-663": "1g", "26-100": "1g",
                                                   "sukru.ozturk": "5g", "ipek.isik": "5g"}
    assert "home folders ready: 5 of 5" in capsys.readouterr().out


def test_the_script_runs_xfs_quota_once_per_folder(server):
    cfg = Config.from_env()
    script = homes.script(cfg, [homes.student_job(cfg, "26-1409", "S-1-5-21-1-2-3-1101"),
                                homes.staff_job(cfg, "sukru.ozturk", "S-1-5-21-1-2-3-1104")])
    quota_lines = [line for line in script.splitlines() if line.startswith("xfs_quota")]
    assert quota_lines == [
        "xfs_quota -x -c 'project -s -p /srv/users/26-1409 1101' -c 'limit -p bhard=1g 1101' /srv/users >/dev/null",
        "xfs_quota -x -c 'project -s -p /srv/users/sukru.ozturk 1104' -c 'limit -p bhard=5g 1104' /srv/users"
        " >/dev/null"]
    # xfs_quota exits 0 when it can't reach the quotas, so the script checks the project took.
    assert ("[ \"$(xfs_io -c lsproj /srv/users/26-1409)\" = 'projid = 1101' ]"
            " || { echo 'no quota project on /srv/users/26-1409' >&2; exit 1; }") in script
    assert ("samba-tool ntacl set 'O:BAG:BAD:PAI(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;S-1-5-21-1-2-3-1101)'"
            " /srv/users/26-1409 --service=users") in script


def test_quota_none_and_chosen_accounts(server, monkeypatch, capsys):
    run, _ = server
    monkeypatch.setenv("MLAB_QUOTA_DEFAULT", "none")
    code, calls = run("26-663", "ipek.isik", "--apply")
    assert code == 0
    assert [(j.username, j.quota) for j in calls[0]] == [("26-663", ""), ("ipek.isik", "5g")]
    assert "no quota (MLAB_QUOTA_DEFAULT=none)" in capsys.readouterr().out

    code, calls = run("26-9999")
    assert code == 1 and calls == []
    assert "not accounts the registry made: 26-9999" in capsys.readouterr().err


def test_a_long_run_goes_in_batches_and_reports_how_far_it_got(server, monkeypatch, capsys):
    run, _ = server
    monkeypatch.setattr(cli, "HOMES_BATCH", 2)
    code, calls = run("--apply")
    assert code == 0 and [len(c) for c in calls] == [2, 2, 1]
    assert "  4/5\n" in capsys.readouterr().out

    def failing(cfg, jobs):
        if len(seen) == 1:
            raise homes.HomesError("xfs_quota: cannot set limits")
        seen.append(jobs)
        return [j.username for j in jobs]

    seen = []
    monkeypatch.setattr(homes, "ensure", failing)
    code, _ = run("--apply")
    captured = capsys.readouterr()
    assert code == 1 and "home folders ready: 2 of 5" in captured.out
    assert "re-running continues safely" in captured.err


def test_accounts_without_a_sid_are_skipped(server, tmp_path, capsys):
    run, _ = server
    db = Database(tmp_path / "r.sqlite3")
    with db.conn:
        db.conn.execute("UPDATE person SET ad_sid = NULL WHERE username = '26-663'")
    db.close()
    code, calls = run("--apply")
    assert code == 0 and "26-663" not in [j.username for j in calls[0]]
    assert "skipped       1  no AD SID in the registry: 26-663" in capsys.readouterr().out
