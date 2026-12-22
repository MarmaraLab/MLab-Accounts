"""Windows updates wait for a release (ADR 0018)."""

from __future__ import annotations

import dataclasses
import os
from datetime import timedelta
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from mlab_pcs import winupdates
from mlab_pcs.app import create_app
from mlab_pcs.cli import main
from mlab_pcs.config import Settings
from mlab_pcs.db import Database, WinUpdate, iso

from conftest import T0
from test_app import checkin, report
from test_manage import WRITE, clock, directory, sign_in, world  # noqa: F401 (fixtures)

REALM = "AD.MLAB.TEST"
NOV, DEC, NET = (f"00000000-0000-0000-0000-{n:012d}" for n in (1, 2, 3))
TEST_PC, OTHER = "LAB1-PC01", "LAB2-PC01"
DAY = timedelta(days=1)


def raw(update: str, build: str | None = None, **extra) -> dict:
    return {"id": update, "title": f"Update {update[-1]}", "kb": f"KB{update[-1]}", "build": build,
            "published": "2025-12-01", "security": True, **extra}


def u(update: str, days: int, build: str | None = None, state: str | None = None) -> WinUpdate:
    return WinUpdate(update, "t", None, build, None, True, iso(T0 - days * DAY), state)


@pytest.fixture
def on(settings: Settings) -> Settings:
    return dataclasses.replace(settings, updates=True)


@pytest.fixture
def client(on: Settings, world: Database, auth, directory, clock) -> TestClient:  # noqa: F811
    world.set_agent_test_pcs([TEST_PC])
    return TestClient(create_app(on, world, auth, now=clock, directory=directory), base_url="https://testserver")


def install(client: TestClient, pc: str, **extra) -> list[str]:
    r = checkin(client, report(**extra), principal=f"{pc}$@{REALM}")
    assert r.status_code == 200
    return r.json()["config"]["updates"]["install"]


def event(kind: str, **data) -> dict:
    return {"id": f"{abs(hash((kind, str(data)))):032x}"[:32], "time": iso(T0), "kind": kind, "data": data}


def test_after_three_weeks_unless_held_or_released_sooner() -> None:
    def ok(update: WinUpdate, mode: str = "auto", test: bool = False) -> bool:
        return bool(winupdates.allowed([update], mode, test, None, T0))
    assert not ok(u(DEC, 20)) and ok(u(DEC, 21))
    assert not ok(u(DEC, 400), "approve")
    assert ok(u(DEC, 0, state="released"), "approve")
    assert ok(u(DEC, 0), test=True) and ok(u(DEC, 0), "approve", test=True)
    assert not ok(u(DEC, 400, state="held")) and not ok(u(DEC, 400, state="held"), test=True)


def test_a_pc_two_months_behind_gets_the_newest_settled_monthly_update() -> None:
    def ids(missing: list[WinUpdate], days: int = 60, mode: str = "auto") -> list[str]:
        return winupdates.allowed(missing, mode, False, iso(T0 - days * DAY), T0)
    assert ids([u(NOV, 20, "26300.9900"), u(DEC, 7, "26300.10251"), u(NET, 20)]) == [DEC]
    assert ids([u(NOV, 20, "26300.9900"), u(DEC, 6, "26300.10251")]) == [NOV]           # not settled
    assert ids([u(NOV, 20, "26300.9900"), u(DEC, 7, "26300.10251", "held")]) == [NOV]
    assert ids([u(DEC, 7, "26300.10251")], days=59) == []
    assert ids([u(DEC, 7, "26300.10251")], mode="approve") == []
    # By number, not as text.
    assert ids([u(NOV, 20, "26300.9900"), u(DEC, 20, "26300.10251")]) == [DEC]


def test_test_pcs_first_then_everyone(client: TestClient, clock) -> None:  # noqa: F811
    assert install(client, TEST_PC, updates=[raw(DEC, "26300.10251")]) == [DEC]
    assert install(client, OTHER, updates=[raw(DEC, "26300.10251")]) == []
    clock.t += 21 * DAY
    assert install(client, OTHER) == [DEC]                        # the list as last reported
    assert install(client, OTHER, updates=[]) == []               # installed


def test_off_by_default(settings: Settings, db: Database, auth) -> None:
    client = TestClient(create_app(settings, db, auth, now=lambda: T0))
    assert "updates" not in checkin(client, report(updates=[raw(DEC)])).json()["config"]
    assert db.win_updates() == []


def test_a_failure_on_a_test_pc_holds_it_for_all(client: TestClient, world: Database, clock) -> None:  # noqa: F811
    install(client, OTHER, updates=[raw(DEC), raw(NET)], events=[event("update-failed", id=NET, error="0x1")])
    install(client, TEST_PC, updates=[raw(DEC), raw(NET)], events=[event("update-failed", id=DEC, error="0x800F0922")])
    states = {x.id: (x.state, x.reason) for x, _ in world.win_updates()}
    assert states[NET] == (None, None)                            # not a test PC
    assert states[DEC][0] == "held" and "0x800F0922" in states[DEC][1]
    clock.t += 40 * DAY
    assert install(client, OTHER) == [NET]
    assert world.changes()[0].action == "update held"


def test_an_admins_word_stands_over_a_failure(client: TestClient, world: Database) -> None:  # noqa: F811
    install(client, TEST_PC, updates=[raw(DEC)])
    world.decide_update(DEC, "released", T0)
    install(client, TEST_PC, events=[event("update-failed", id=DEC, error="0x1")])
    assert world.win_updates()[0][0].state == "released"


def test_a_test_pc_that_doesnt_come_back_holds_the_update(client: TestClient, world: Database) -> None:  # noqa: F811
    install(client, TEST_PC, updates=[raw(DEC)], events=[event("update-restart", ids=DEC)])
    winupdates.check_restarts(world, T0 + timedelta(hours=23))
    assert world.win_updates()[0][0].state is None
    winupdates.check_restarts(world, T0 + DAY)
    assert world.win_updates()[0][0].state == "held"


def test_a_test_pc_that_came_back_is_fine(client: TestClient, world: Database) -> None:  # noqa: F811
    install(client, TEST_PC, updates=[raw(DEC)], events=[event("update-restart", ids=DEC)])
    install(client, TEST_PC)
    winupdates.check_restarts(world, T0 + 5 * DAY)
    assert world.win_updates()[0][0].state is None


def test_the_builds_age_starts_when_it_changes(client: TestClient, world: Database, clock) -> None:  # noqa: F811
    install(client, OTHER, windowsBuild="26300.9900")
    clock.t += 5 * DAY
    install(client, OTHER, windowsBuild="26300.9900")
    assert world.pc(OTHER).build_since == iso(T0)
    install(client, OTHER, windowsBuild="26300.10251")
    assert world.pc(OTHER).build_since == iso(T0 + 5 * DAY)


def test_bad_entries_are_dropped(client: TestClient, world: Database) -> None:  # noqa: F811
    install(client, OTHER, updates=[raw("x"), {"id": DEC}, 5, raw(NET, "junk")], windowsBuild="'; --")
    (only, _), = world.win_updates()
    assert (only.id, only.build) == (NET, None)
    assert checkin(client, report(updates=[raw(DEC)] * 201), principal=f"{OTHER}$@{REALM}").status_code == 400


def test_the_dashboard(client: TestClient, world: Database) -> None:  # noqa: F811
    install(client, OTHER, updates=[raw(DEC, "26300.10251")], windowsBuild="26300.9900", restartPending=True)
    sign_in(client, "ogretmen1")
    assert client.get("/api/manage/updates").status_code == 403
    client.cookies.clear()
    assert sign_in(client, "bt-yonetici").json()["updates"] is True
    page = client.get("/api/manage/updates").json()
    assert (page["mode"], page["testPcs"], page["oldestWaiting"]) == ("auto", [TEST_PC], 0)
    (row,) = page["updates"]
    assert (row["missing"], row["everyone"], row["daysLeft"]) == ([OTHER], False, 21)
    assert {p["name"]: p["restartPending"] for p in page["pcs"]}[OTHER] is True

    page = client.put("/api/manage/updates", json={"mode": "approve"}, headers=WRITE).json()
    assert page["mode"] == "approve" and page["updates"][0]["daysLeft"] is None
    put = lambda state, i=DEC: client.put(f"/api/manage/updates/{i}", json={"state": state}, headers=WRITE)  # noqa: E731
    assert put("released").json()["updates"][0]["everyone"] is True
    assert put("held").json()["updates"][0]["state"] == "held"
    assert put(None).json()["updates"][0]["state"] is None
    assert put("maybe").status_code == 400 and put("held", NET).status_code == 404
    assert client.put("/api/manage/updates", json={"mode": "never"}, headers=WRITE).status_code == 400
    assert [c.action for c in world.changes()][:4] == ["update undecided", "update held", "update released", "update mode"]


def test_the_command_line(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    for key in [k for k in os.environ if k.startswith("MLAB_PCS_")]:
        monkeypatch.delenv(key)   # what an earlier test's command line loaded
    env = tmp_path / ".env"
    env.write_text(f"MLAB_PCS_DB={tmp_path / 'pcs.sqlite3'}\nMLAB_PCS_REALM={REALM}\nMLAB_PCS_UPDATES=true\n")
    db = Database(tmp_path / "pcs.sqlite3")
    db.record_checkin(OTHER, f"{OTHER}$@{REALM}", T0, "0.11.0", None, None, {}, [])
    db.record_updates(OTHER, "26300.9900", [u(DEC, 0)], T0)

    def run(*args: str) -> int:
        return main(["--env", str(env), *args])
    assert run("updates", "mode", "approve") == 0 and db.update_mode() == "approve"
    assert run("updates", "release", "KB9") == 1 and run("updates", "release", DEC) == 0
    capsys.readouterr()
    assert run("config", OTHER) == 0 and DEC in capsys.readouterr().out
    assert run("updates") == 0 and "released" in capsys.readouterr().out


def test_hours_are_checked(settings: Settings) -> None:
    assert dataclasses.replace(settings, update_hours="17-7").problems()
    assert not [p for p in dataclasses.replace(settings, update_hours="17:00-07:00").problems() if "HOURS" in p]
