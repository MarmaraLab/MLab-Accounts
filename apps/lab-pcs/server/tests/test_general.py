"""General PCs (ADR 0029): a lab PC that keeps profiles, for authorized students and staff only."""

import dataclasses
import sqlite3

import pytest
from starlette.testclient import TestClient

from mlab_pcs import agentconfig, db as dbmod
from mlab_pcs.app import create_app
from mlab_pcs.cli import main
from mlab_pcs.config import Settings
from mlab_pcs.db import Database

from conftest import T0
from test_app import checkin, report


def test_its_config(settings: Settings, db: Database) -> None:
    s = dataclasses.replace(settings, teacher_groups=("MLab Teachers",), admin_groups=("MLab PC Admins",),
                            account_admin_groups=("MLab Account Admins",), wipe_enabled=True, wipe_shared=True)
    db.add_room("lab-1", "S" * 32, T0)
    room = db.room("lab-1")
    lab, general = agentconfig.build(s, room), agentconfig.build(s, room, role="general")

    assert general["signIn"] == {"groups": ["MLab Account Admins", "MLab General PC Users", "MLab PC Admins", "MLab Teachers"]}
    # An older agent knows only "enabled", and must not delete anybody's profile.
    assert general["wipe"]["enabled"] is False and general["wipe"]["offlineOnly"] is True and general["wipe"]["shared"] is True
    assert "signIn" not in lab and "offlineOnly" not in lab["wipe"]
    same = lambda c: {k: v for k, v in c.items() if k not in ("signIn", "wipe", "version")}  # noqa: E731
    assert same(general) == same(lab)      # the classroom code, Wi-Fi lock, Veyon and the rest
    assert "offline" in general


@pytest.mark.parametrize("version, old", [("0.13.2", True), ("0.14.0", False), ("0.15.1", False), ("1.0.0", False),
                                          ("x", True), (None, False)])
def test_agents_too_old_for_it(version: str | None, old: bool) -> None:
    assert agentconfig.too_old_for_general(version) is old


def test_a_check_in_brings_it_and_reports_it(settings: Settings, db: Database, auth) -> None:
    app = TestClient(create_app(settings, db, auth, now=lambda: T0))
    assert "signIn" not in checkin(app, report()).json()["config"]
    db.set_role("LAB1-PC07", "general")
    assert checkin(app, report()).json()["config"]["signIn"]["groups"] == ["MLab General PC Users"]
    checkin(app, report(signInLimited=True))
    assert db.pc("LAB1-PC07").status["signInLimited"] is True


def test_an_older_database_keeps_its_roles(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "old.sqlite3"
    monkeypatch.setattr(dbmod, "SCHEMA_VERSION", 16)
    old = Database(path)
    old.set_role("T1", "teacher")
    old.assign("L1", None)
    with pytest.raises(sqlite3.IntegrityError):
        old.set_role("G1", "general")
    monkeypatch.undo()
    new = Database(path)
    new.set_role("G1", "general")
    assert {pc.name: pc.role for pc in new.pcs()} == {"T1": "teacher", "L1": "lab", "G1": "general"}
    with pytest.raises(sqlite3.IntegrityError):
        new.set_role("G1", "boss")


def test_the_command_line_protects_its_profiles(tmp_path, monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    for key in list(__import__("os").environ):
        if key.startswith("MLAB_PCS_"):
            monkeypatch.delenv(key)
    env = tmp_path / ".env"
    env.write_text(f"MLAB_PCS_DB={tmp_path / 'pcs.sqlite3'}\nMLAB_PCS_REALM=AD.EXAMPLE.TEST\n")
    run = lambda *args: main(["--env", str(env), *args])  # noqa: E731
    db = Database(tmp_path / "pcs.sqlite3")
    db.record_checkin("OLD", "OLD$@AD.EXAMPLE.TEST", T0, "0.13.2", None, None, {}, [])
    assert run("role", "general", "old") == 1 and db.pc("OLD").role == "lab"
    assert run("role", "general", "new") == 0 and db.pc("NEW").role == "general"
    assert run("forget", "new") == 1 and db.pc("NEW") is not None
    assert run("role", "lab", "new") == 0 and run("forget", "new") == 0 and db.pc("NEW") is None
