from __future__ import annotations

import os
import stat
from datetime import timedelta

import pytest
from starlette.testclient import TestClient

from mlab_pcs.auth import computer_name
from mlab_pcs.app import create_app
from mlab_pcs.db import Database, utc_now

from conftest import REALM, T0

PC = f"LAB1-PC07$@{REALM}"
SECRET = "JBSWY3DPEHPK3PXP"


@pytest.fixture
def client(settings, db, auth) -> TestClient:
    return TestClient(create_app(settings, db, auth, now=lambda: T0))


def report(**extra) -> dict:
    body = {
        "agentVersion": "0.1.0",
        "time": "2025-12-06T05:46:40+00:00",
        "sessions": [{"id": 2, "domain": "MLAB", "user": "25-1409", "state": "active"}],
        "wifi": [{"interface": "Wi-Fi", "radioOn": True, "hardwareRadioOn": True, "connected": True, "ssid": "Okul"}],
        "wifiLocked": True,
        "offlineMode": False,
        "events": [],
    }
    body.update(extra)
    return body


def checkin(client: TestClient, body: dict, principal: str = PC):
    return client.post("/api/agent/checkin", json=body, headers={"Authorization": f"Negotiate {principal}"})


def test_without_a_ticket_the_server_asks_for_one(client: TestClient) -> None:
    r = client.post("/api/agent/checkin", json=report())
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "Negotiate"


def test_users_and_other_realms_are_refused(client: TestClient) -> None:
    assert checkin(client, report(), principal=f"25-1409@{REALM}").status_code == 403
    assert checkin(client, report(), principal="LAB1-PC07$@OTHER.REALM").status_code == 403


def test_first_checkin_records_the_pc_and_sends_its_config(client: TestClient, db: Database) -> None:
    r = checkin(client, report())
    assert r.status_code == 200
    assert r.headers["www-authenticate"] == "Negotiate bXV0dWFs"
    body = r.json()
    assert body["commands"] == []
    assert body["config"]["wifi"]["ssid"] == "Okul"
    assert "offline" not in body["config"]  # in no room yet

    pc = db.pc("LAB1-PC07")
    assert pc.principal == PC and pc.agent_version == "0.1.0" and pc.last_seen == "2025-12-06T05:46:40Z"
    assert pc.status["sessions"] == [{"id": 2, "domain": "MLAB", "user": "25-1409", "state": "active"}]
    assert pc.status["wifiLocked"] is True


def test_config_is_sent_only_when_it_changed(client: TestClient, db: Database) -> None:
    version = checkin(client, report()).json()["config"]["version"]
    assert "config" not in checkin(client, report(configVersion=version)).json()

    db.add_room("lab-1", SECRET, utc_now())
    db.assign("LAB1-PC07", "lab-1")
    cfg = checkin(client, report(configVersion=version)).json()["config"]
    assert cfg["offline"]["secret"] == SECRET and cfg["offline"]["room"] == "lab-1"


def test_events_are_stored_once(client: TestClient, db: Database) -> None:
    event = {"id": "e1", "time": "2025-12-06T05:40:00+00:00", "kind": "offline-mode-on", "data": {"room": "lab-1"}}
    checkin(client, report(events=[event]))
    checkin(client, report(events=[event]))  # resent after a lost response
    events = db.events("LAB1-PC07")
    assert [(e.id, e.kind, e.data) for e in events] == [("e1", "offline-mode-on", {"room": "lab-1"})]


def test_the_start_menu_is_stored_and_replaced(client: TestClient, db: Database) -> None:
    draw, notes = '"C:\\Draw\\draw.exe"', '"C:\\Notes\\notes.exe" --new'
    checkin(client, report(programs=[{"name": " Çizim ", "command": draw}, {"name": "Notes", "command": notes},
                                     {"name": "", "command": draw}, {"name": "Bad", "command": '"C:\\x.exe'}, "nonsense"]))
    checkin(client, report(programs=[{"name": "Çizim", "command": draw.upper()}]), principal=f"LAB1-PC08$@{REALM}")
    assert sorted((c.lower(), n) for _, c, n in db.found_programs()) == [(draw.lower(), 2), (notes.lower(), 1)]
    checkin(client, report())   # not sent: as last reported
    assert len(db.found_programs()) == 2
    db.add_program("Notes", notes, T0)   # in the admins' list already: not offered again
    assert [n for _, _, n in db.found_programs()] == [2]
    checkin(client, report(programs=[]))   # sent, and empty
    assert [n for _, _, n in db.found_programs()] == [1]
    db.forget("LAB1-PC08")
    assert db.found_programs() == []
    assert checkin(client, report(programs=[{}] * 501)).status_code == 400
    assert checkin(client, report(programs="x")).status_code == 400


def test_malformed_events_are_dropped_not_fatal(client: TestClient, db: Database) -> None:
    junk = [{"id": "", "time": "x", "kind": "k"}, "nonsense", {"id": "ok", "time": "t", "kind": "k", "data": {"a": 1}}]
    assert checkin(client, report(events=junk)).status_code == 200
    assert [(e.id, e.data) for e in db.events()] == [("ok", {"a": None})]


def test_commands_are_delivered_once(client: TestClient, db: Database) -> None:
    checkin(client, report())
    db.add_command("LAB1-PC07", "maintenance", utc_now(), until=T0 + timedelta(minutes=30))
    first = checkin(client, report()).json()["commands"]
    assert [(c["kind"], c["until"]) for c in first] == [("maintenance", "2025-12-06T06:16:40Z")]
    assert checkin(client, report()).json()["commands"] == []


def test_bad_and_huge_reports(client: TestClient) -> None:
    headers = {"Authorization": f"Negotiate {PC}", "Content-Type": "application/json"}
    assert client.post("/api/agent/checkin", content=b"not json", headers=headers).status_code == 400
    assert client.post("/api/agent/checkin", content=b"[1, 2]", headers=headers).status_code == 400
    assert client.post("/api/agent/checkin", content=b"x" * 1_000_001, headers=headers).status_code == 413
    assert checkin(client, report(events="lots")).status_code == 400


def test_healthz(client: TestClient) -> None:
    assert client.get("/healthz").text == "ok"


def test_computer_name() -> None:
    assert computer_name("lab1-pc07$@ad.mlab.test", REALM) == "LAB1-PC07"
    assert computer_name("25-1409@AD.MLAB.TEST", REALM) is None
    assert computer_name("HTTP/pcs.ad.mlab.test@AD.MLAB.TEST", REALM) is None
    assert computer_name("A-NAME-LONGER-THAN-15$@AD.MLAB.TEST", REALM) is None


def test_database_is_private(db: Database) -> None:
    assert stat.S_IMODE(os.stat(db.path).st_mode) == 0o600


def test_prune_events(db: Database) -> None:
    from mlab_pcs.db import Event

    db.record_checkin("LAB1-PC07", PC, T0, "0.1.0", None, None, {}, [Event("old", "LAB1-PC07", "t", "k", {})])
    assert db.prune_events(T0 + timedelta(days=1)) == 1
    assert db.events() == []


JPEG = b"\xff\xd8\xff\xe0" + b"synthetic image bytes" * 10


def test_wallpaper_hash_in_config_and_file_behind_kerberos(settings, db, auth, tmp_path) -> None:
    import dataclasses
    import hashlib

    path = tmp_path / "wallpaper.jpg"
    path.write_bytes(JPEG)
    client = TestClient(create_app(dataclasses.replace(settings, wallpaper=str(path)), db, auth, now=lambda: T0))

    config = checkin(client, report()).json()["config"]
    assert config["wallpaper"] == {"sha256": hashlib.sha256(JPEG).hexdigest()}

    assert client.get("/api/agent/wallpaper").status_code == 401
    assert client.get("/api/agent/wallpaper", headers={"Authorization": f"Negotiate 25-1409@{REALM}"}).status_code == 403
    r = client.get("/api/agent/wallpaper", headers={"Authorization": f"Negotiate {PC}"})
    assert (r.status_code, r.headers["content-type"], r.content) == (200, "image/jpeg", JPEG)

    path.write_bytes(JPEG + b"changed")  # a new file means a new hash, so a new config version
    os.utime(path, ns=(1, 2))
    changed = checkin(client, report(configVersion=config["version"])).json()["config"]
    assert changed["wallpaper"]["sha256"] == hashlib.sha256(JPEG + b"changed").hexdigest()


def test_no_wallpaper_set(client: TestClient) -> None:
    assert "wallpaper" not in checkin(client, report()).json()["config"]
    assert client.get("/api/agent/wallpaper", headers={"Authorization": f"Negotiate {PC}"}).status_code == 404
