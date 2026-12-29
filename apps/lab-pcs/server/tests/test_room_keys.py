"""A Veyon key pair for each room (ADR 0006): lab PCs trust their room's public half, and the
room's teacher PC gets the private half."""

from __future__ import annotations

import dataclasses
import os
import sqlite3
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from starlette.testclient import TestClient

from mlab_pcs import agentconfig, veyonkeys
from mlab_pcs.app import create_app
from mlab_pcs.cli import main
from mlab_pcs.config import Settings
from mlab_pcs.db import Database

from conftest import T0, before_updates
from test_app import checkin, report
from test_teacher import veyon_settings  # noqa: F401  (fixture)

NAME = "room-lab-1"


@pytest.fixture
def keyed(veyon_settings: Settings) -> Settings:  # noqa: F811
    return dataclasses.replace(veyon_settings, veyon_key_group="MLab Teachers")


def test_each_room_gets_a_key_pair_its_lab_pcs_trust(keyed: Settings, db: Database, auth) -> None:
    db.add_room("lab-1", "S" * 32, T0)
    db.add_room("lab-2", "S" * 32, T0)
    db.assign("LAB1-PC07", "lab-1")
    client = TestClient(create_app(keyed, db, auth, now=lambda: T0))  # makes the missing keys
    private = db.room("lab-1").veyon_key
    assert private.startswith("-----BEGIN PRIVATE KEY-----") and db.room("lab-2").veyon_key != private

    veyon = checkin(client, report()).json()["config"]["veyon"]
    assert list(veyon["publicKeys"]) == [NAME]
    public = serialization.load_pem_public_key(veyon["publicKeys"][NAME].encode())
    assert public.public_numbers() == serialization.load_pem_private_key(private.encode(), None).public_key().public_numbers()
    assert "privateKeys" not in veyon and "keyGroup" not in veyon


def test_the_rooms_teacher_pc_gets_the_private_half(keyed: Settings, db: Database, auth) -> None:
    db.add_room("lab-1", "S" * 32, T0, veyonkeys.new_private_key())
    db.assign("LAB1-PC07", "lab-1")
    db.set_role("LAB1-PC07", "teacher")
    client = TestClient(create_app(keyed, db, auth, now=lambda: T0))

    veyon = checkin(client, report()).json()["config"]["veyon"]
    assert veyon["privateKeys"] == {NAME: db.room("lab-1").veyon_key}
    assert veyon["keyGroup"] == "MLab Teachers"
    assert NAME not in veyon["publicKeys"]  # a teacher PC doesn't trust its own room's key

    printed = repr(agentconfig.redacted(agentconfig.build(keyed, db.room("lab-1"), role="teacher")))
    assert "PRIVATE KEY" not in printed and "'room-lab-1': '***'" in printed


def test_no_private_key_without_a_group_or_a_room(veyon_settings: Settings, keyed: Settings, db: Database) -> None:  # noqa: F811
    db.add_room("lab-1", "S" * 32, T0, veyonkeys.new_private_key())
    room = db.room("lab-1")
    assert "privateKeys" not in agentconfig.build(veyon_settings, room, role="teacher")["veyon"]
    assert "privateKeys" not in agentconfig.build(keyed, None, role="teacher")["veyon"]


def test_a_new_key_changes_the_config(keyed: Settings, db: Database) -> None:
    db.add_room("lab-1", "S" * 32, T0, veyonkeys.new_private_key())
    before = agentconfig.build(keyed, db.room("lab-1"))["veyon"]
    db.set_room_veyon_key("lab-1", veyonkeys.new_private_key())
    after = agentconfig.build(keyed, db.room("lab-1"))["veyon"]
    assert after["publicKeys"][NAME] != before["publicKeys"][NAME] and after["version"] != before["version"]


def test_settings_are_checked(keyed: Settings, tmp_path: Path) -> None:
    assert keyed.problems() == []
    assert dataclasses.replace(keyed, veyon_key_group='Te"achers').problems() == [
        "MLAB_PCS_VEYON_KEY_GROUP must be one group name, such as MLab Teachers"]
    assert dataclasses.replace(keyed, veyon_key_group=r"MLAB\Fen Öğretmenleri").problems() == []
    assert dataclasses.replace(keyed, veyon_key_group="MLAB\\").problems() != []  # would escape its quote
    assert "MLAB_PCS_VEYON_KEY_GROUP needs MLAB_PCS_VEYON_CONFIG" in dataclasses.replace(keyed, veyon_config="").problems()
    keys = tmp_path / "keys"
    keys.mkdir()
    (keys / "room-lab-1.pem").write_text("-----BEGIN PUBLIC KEY-----\n")
    clash = dataclasses.replace(keyed, veyon_keys_dir=str(keys))
    assert any("would clash with a room's key" in p for p in clash.problems())
    with pytest.raises(ValueError):
        agentconfig.build(clash, None)


def test_cli_adds_and_replaces_room_keys(tmp_path: Path, keyed: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    env = tmp_path / ".env"
    env.write_text(f"MLAB_PCS_DB={tmp_path / 'cli.sqlite3'}\nMLAB_PCS_REALM=AD.MLAB.TEST\n"
                   f"MLAB_PCS_VEYON_CONFIG={keyed.veyon_config}\nMLAB_PCS_VEYON_KEY_GROUP=MLab Teachers\n")
    for name in [n for n in os.environ if n.startswith("MLAB_PCS_")]:
        monkeypatch.delenv(name)
    assert main(["--env", str(env), "rooms", "add", "lab-1"]) == 0
    db = Database(tmp_path / "cli.sqlite3")
    first = db.room("lab-1").veyon_key
    assert first
    assert main(["--env", str(env), "rooms", "veyon-key", "lab-1"]) == 0
    assert db.room("lab-1").veyon_key not in (None, first)
    assert main(["--env", str(env), "rooms", "veyon-key", "nope"]) == 1


def test_schema_7_rooms_get_keys(settings: Settings, keyed: Settings, auth) -> None:
    db = Database(settings.db_path)
    db.add_room("lab-1", "S" * 32, T0)
    with sqlite3.connect(settings.db_path) as conn:  # as an older server left it
        conn.execute("ALTER TABLE room DROP COLUMN veyon_key")
        conn.execute("DROP TABLE program")   # and what schema 9 added (ADR 0016)
        conn.execute("DROP TABLE message")
        conn.execute("DROP TABLE account_change")   # schema 18 (ADR 0030)
        conn.execute("DROP TABLE pc_admin")          # schema 20 (ADR 0034)
        conn.execute("DROP TABLE wallpaper_use")     # schema 21 (ADR 0035)
        conn.execute("DROP TABLE wallpaper")
        conn.execute("DROP TABLE pin")               # schema 22 (ADR 0037)
        conn.execute("DROP TABLE remote_command")   # schema 19 (ADR 0032)
        conn.execute("ALTER TABLE change DROP COLUMN message")
        before_updates(conn)
        conn.execute("DROP TABLE device")            # schema 24 (ADR 0039)
        conn.execute("DROP TABLE passkey")           # schema 25
        conn.execute("DROP TABLE web_session")       # as it was: later columns, and a rebuild in schema 23 (ADR 0038)
        conn.execute("CREATE TABLE web_session (id_hash TEXT PRIMARY KEY, account TEXT NOT NULL, name TEXT NOT NULL, role TEXT "
                     "CHECK (role IN ('admin', 'teacher')), accounts INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, "
                     "expires_at TEXT NOT NULL, password INTEGER NOT NULL DEFAULT 0)")
        conn.execute("INSERT INTO web_session VALUES ('h', 'bt-yonetici', 'A', 'admin', 1, 'a', 'b', 1)")
        conn.execute("UPDATE meta SET value = '7' WHERE key = 'schema_version'")
    db = Database(settings.db_path)
    assert db.room("lab-1").veyon_key is None
    with db.connect() as conn:
        assert conn.execute("SELECT count(*) FROM web_session").fetchone()[0] == 0   # everyone signs in again (ADR 0039)
    create_app(dataclasses.replace(keyed, db_path=settings.db_path), db, auth, now=lambda: T0)
    assert db.room("lab-1").veyon_key.startswith("-----BEGIN PRIVATE KEY-----")
