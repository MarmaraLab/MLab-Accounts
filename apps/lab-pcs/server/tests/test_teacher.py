"""Teacher PCs: their config, and the room list Veyon Master shows (ADR 0006)."""

from __future__ import annotations

import dataclasses
import json
from datetime import timedelta
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from mlab_pcs import agentconfig
from mlab_pcs.app import create_app
from mlab_pcs.cli import main
from mlab_pcs.config import Settings
from mlab_pcs.db import Database

from conftest import REALM, T0
from test_app import PC, checkin, report

SERVICE_CONFIG = {"Authentication": {"Method": "1"}, "Network": {"VeyonServerPort": 11100}}
MASTER_CONFIG = {"UI": {"Language": "Turkish - Türkçe (tr_TR)"},
                 "Master": {"AutoSelectCurrentLocation": "true", "ConfirmUnsafeActions": "true"},
                 "Network": {"DemoServerPort": 11400}}


@pytest.fixture
def veyon_settings(settings: Settings, tmp_path: Path) -> Settings:
    (tmp_path / "veyon.json").write_text(json.dumps(SERVICE_CONFIG))
    (tmp_path / "master.json").write_text(json.dumps(MASTER_CONFIG, ensure_ascii=False))
    return dataclasses.replace(settings, veyon_config=str(tmp_path / "veyon.json"),
                               veyon_master_config=str(tmp_path / "master.json"))


def room_list(settings: Settings, db: Database, now=T0):
    return agentconfig.veyon_rooms(settings, db.pcs(), [r.name for r, _ in db.rooms()], now)


def test_room_list_has_every_room_and_pc_with_fresh_addresses(settings: Settings, db: Database) -> None:
    db.add_room("lab-2", "S" * 32, T0)
    db.add_room("lab-1", "S" * 32, T0)
    db.add_room("empty", "S" * 32, T0)
    db.record_checkin("LAB1-PC02", PC, T0, "0.6.0", None, "10.0.0.12", {}, [])
    db.record_checkin("LAB1-PC01", PC, T0 - timedelta(hours=2), "0.6.0", None, "10.0.0.11", {}, [])
    db.record_checkin("NEW-PC", PC, T0, "0.6.0", None, "10.0.0.99", {}, [])
    db.assign("LAB1-PC01", "lab-1")
    db.assign("LAB1-PC02", "lab-1")
    db.assign("LAB2-PC01", "lab-2")  # assigned, never checked in

    objects = room_list(settings, db)
    rows = [(o["Type"], o["Name"], o.get("HostAddress")) for o in objects]
    assert rows == [
        (2, "empty", None),
        (2, "lab-1", None),
        (3, "LAB1-PC01", "lab1-pc01.ad.mlab.test"),  # last seen 2 h ago: its DNS name, not the old address
        (3, "LAB1-PC02", "10.0.0.12"),
        (2, "lab-2", None),
        (3, "LAB2-PC01", "lab2-pc01.ad.mlab.test"),
        (2, agentconfig.UNASSIGNED, None),
        (3, "NEW-PC", "10.0.0.99"),
    ]
    by_name = {o["Name"]: o for o in objects}
    assert by_name["LAB1-PC02"]["ParentUid"] == by_name["lab-1"]["Uid"]
    assert by_name["lab-1"]["Uid"].startswith("{") and by_name["lab-1"]["Uid"].endswith("}")

    # Veyon remembers ticks by these IDs: a new address or another PC joining changes none of them.
    db.record_checkin("LAB1-PC02", PC, T0, "0.6.0", None, "10.0.0.50", {}, [])
    db.assign("NEW-PC", "lab-1")
    again = {o["Name"]: o["Uid"] for o in room_list(settings, db)}
    assert all(again[name] == o["Uid"] for name, o in by_name.items() if name != agentconfig.UNASSIGNED)


def test_teacher_config_differs_from_a_lab_pcs(veyon_settings: Settings, db: Database) -> None:
    db.add_room("lab-1", "S" * 32, T0)
    room = db.room("lab-1")
    lab = agentconfig.build(veyon_settings, room)
    teacher = agentconfig.build(veyon_settings, room, role="teacher", rooms=[{"Type": 2, "Uid": "{x}", "Name": "lab-1"}])

    assert "offline" in lab and "offline" not in teacher
    assert lab["wipe"]["enabled"] and lab["wipe"]["shared"] and lab["wifi"]["lock"]
    assert lab["recoveryOff"] and "recoveryOff" not in teacher
    assert not teacher["wipe"]["enabled"] and not teacher["wipe"]["shared"] and not teacher["wifi"]["lock"]
    assert "veyonRooms" not in lab
    assert teacher["veyonRooms"]["objects"][0]["Name"] == "lab-1"

    assert json.loads(lab["veyon"]["config"]) == SERVICE_CONFIG
    merged = json.loads(teacher["veyon"]["config"])
    assert merged["Authentication"] == {"Method": "1"}
    assert merged["Network"] == {"VeyonServerPort": 11100, "DemoServerPort": 11400}
    assert merged["Master"]["AutoSelectCurrentLocation"] == "true"
    assert merged["UI"]["Language"] == "Turkish - Türkçe (tr_TR)"
    assert lab["veyon"]["version"] != teacher["veyon"]["version"]

    # The room list has its own version: a PC's new address doesn't touch the Veyon config's.
    other = agentconfig.build(veyon_settings, room, role="teacher", rooms=[{"Type": 2, "Uid": "{y}", "Name": "lab-2"}])
    assert other["veyon"]["version"] == teacher["veyon"]["version"]
    assert other["veyonRooms"]["version"] != teacher["veyonRooms"]["version"]
    assert agentconfig.redacted(teacher)["veyonRooms"]["objects"] == "<1 rooms and PCs>"


def test_a_teacher_pc_gets_the_room_list_at_check_in(veyon_settings: Settings, db: Database, auth) -> None:
    client = TestClient(create_app(veyon_settings, db, auth, now=lambda: T0))
    assert "veyonRooms" not in checkin(client, report()).json()["config"]
    db.set_role("LAB1-PC07", "teacher")
    config = checkin(client, report()).json()["config"]
    assert [o["Name"] for o in config["veyonRooms"]["objects"]] == [agentconfig.UNASSIGNED, "LAB1-PC07"]
    assert "testclient" == config["veyonRooms"]["objects"][1]["HostAddress"]  # the check-in's address


def test_master_config_must_be_a_json_object(veyon_settings: Settings, tmp_path: Path) -> None:
    assert veyon_settings.problems() == []
    (tmp_path / "master.json").write_text("[1, 2]")
    assert "MLAB_PCS_VEYON_MASTER_CONFIG must hold a JSON object" in veyon_settings.problems()
    (tmp_path / "master.json").write_text("{nope")
    assert "MLAB_PCS_VEYON_MASTER_CONFIG is not valid JSON" in veyon_settings.problems()
    assert "MLAB_PCS_VEYON_MASTER_CONFIG needs MLAB_PCS_VEYON_CONFIG" in \
        dataclasses.replace(veyon_settings, veyon_config="").problems()


def test_cli_role_and_room_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                capsys: pytest.CaptureFixture[str]) -> None:
    for key in list(__import__("os").environ):
        if key.startswith("MLAB_PCS_"):
            monkeypatch.delenv(key)
    env = tmp_path / ".env"
    env.write_text(f"MLAB_PCS_DB={tmp_path / 'pcs.sqlite3'}\nMLAB_PCS_REALM={REALM}\n")

    def run(*args: str) -> int:
        return main(["--env", str(env), *args])

    assert run("rooms", "add", "lab-1") == 0
    assert run("assign", "lab-1", "lab1-pc01", "lab1-teacher") == 0
    assert run("role", "teacher", "lab1-teacher") == 0
    with pytest.raises(SystemExit):
        run("role", "boss", "lab1-pc01")
    capsys.readouterr()

    assert run("pcs") == 0
    out = capsys.readouterr().out
    assert "LAB1-TEACHER  lab-1  teacher" in out and "LAB1-PC01     lab-1  lab" in out

    assert run("veyon-rooms") == 0
    doc = json.loads(capsys.readouterr().out)
    assert [o["Name"] for o in doc["BuiltinDirectory"]["NetworkObjects"]] == ["lab-1", "LAB1-PC01", "LAB1-TEACHER"]

    assert run("config", "lab1-teacher") == 0
    assert "veyonRooms" in json.loads(capsys.readouterr().out)
    assert run("role", "lab", "lab1-teacher") == 0
    assert Database(tmp_path / "pcs.sqlite3").pc("LAB1-TEACHER").role == "lab"

    assert run("forget", "lab1-pc01", "nope") == 1  # one unknown PC
    capsys.readouterr()
    assert run("veyon-rooms") == 0
    doc = json.loads(capsys.readouterr().out)
    assert [o["Name"] for o in doc["BuiltinDirectory"]["NetworkObjects"]] == ["lab-1", "LAB1-TEACHER"]
