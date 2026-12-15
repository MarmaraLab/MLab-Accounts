"""The activity log (ADR 0008): off unless switched on, never from teacher PCs, every look logged."""

from __future__ import annotations

import dataclasses
import json
import os
import sqlite3
import time
from datetime import timedelta
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from mlab_pcs import agentconfig
from mlab_pcs.app import create_app
from mlab_pcs.cli import main
from mlab_pcs.config import Settings
from mlab_pcs.db import Activity, Database, iso

from conftest import REALM, T0
from test_app import checkin, report

USER = "MLAB\\25-1409"


def entry(kind: str, name: str, minutes: int = 0, detail: str | None = None, entry_id: str | None = None,
          user: str = USER) -> dict:
    return {"id": entry_id or f"{kind}-{name}-{minutes}", "time": (T0 + timedelta(minutes=minutes)).isoformat(),
            "user": user, "kind": kind, "name": name, "detail": detail}


LESSON = [
    entry("sign-in", USER),
    entry("app-open", "Google Chrome", 1, r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    entry("web", "youtube.com", 2, "Google Chrome"),
    entry("app-close", "Google Chrome", 30, r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    entry("sign-out", USER, 40),
]


def on(settings: Settings, *parts: str) -> Settings:
    return dataclasses.replace(settings, activity=parts)


def test_off_by_default_nothing_is_sent_or_kept(settings: Settings, db: Database, auth) -> None:
    assert settings.activity == ()
    assert "activity" not in agentconfig.build(settings, None)
    client = TestClient(create_app(settings, db, auth, now=lambda: T0))
    assert checkin(client, report(activity=LESSON)).status_code == 200
    assert db.activity() == []


def test_lab_pcs_get_the_parts_that_are_on_and_teacher_pcs_get_none(settings: Settings) -> None:
    cfg = agentconfig.build(on(settings, "sessions", "apps"), None)
    assert cfg["activity"] == {"sessions": True, "apps": True, "web": False}
    cfg = agentconfig.build(on(settings, "web"), None)
    assert cfg["activity"]["web"] and "ad.mlab.test" in cfg["activity"]["ignoreSites"]
    assert "msftconnecttest.com" in cfg["activity"]["ignoreSites"]
    assert "activity" not in agentconfig.build(on(settings, "sessions", "apps", "web"), None, role="teacher")


def test_check_in_keeps_only_the_parts_that_are_on(settings: Settings, db: Database, auth) -> None:
    client = TestClient(create_app(on(settings, "sessions", "web"), db, auth, now=lambda: T0))
    assert checkin(client, report(activity=LESSON)).status_code == 200
    assert checkin(client, report(activity=LESSON)).status_code == 200  # resent: stored once
    got = db.activity()
    assert [(a.kind, a.name) for a in got] == [("sign-in", USER), ("web", "youtube.com"), ("sign-out", USER)]
    assert got[0] == Activity("sign-in-MLAB\\25-1409-0", "LAB1-PC07", USER, iso(T0), "sign-in", USER, None)


def test_teacher_pcs_are_never_logged(settings: Settings, db: Database, auth) -> None:
    db.set_role("LAB1-PC07", "teacher")
    client = TestClient(create_app(on(settings, "sessions", "apps", "web"), db, auth, now=lambda: T0))
    assert checkin(client, report(activity=LESSON)).status_code == 200
    assert db.activity() == []


def test_bad_entries_are_dropped_and_too_many_refused(settings: Settings, db: Database, auth) -> None:
    client = TestClient(create_app(on(settings, "web"), db, auth, now=lambda: T0))
    bad = [{**entry("web", "a.com"), "time": "yesterday"}, {**entry("web", "b.com"), "time": "2025-12-06T05:46:40"},
           {**entry("web", "c.com"), "user": ""}, "nope", entry("web", "fine.com", detail="x" * 2000)]
    assert checkin(client, report(activity=bad)).status_code == 200
    assert [(a.name, len(a.detail or "")) for a in db.activity()] == [("fine.com", 512)]
    assert checkin(client, report(activity=[entry("web", "x.com")] * 1001)).status_code == 400


def test_queries_and_pruning(settings: Settings, db: Database) -> None:
    other = "MLAB\\25-2001"
    db.record_checkin("LAB1-PC07", "p", T0, "0.7.0", None, None, {}, [], activity=[
        Activity("1", "LAB1-PC07", USER, iso(T0), "sign-in", USER),
        Activity("2", "LAB1-PC07", USER, iso(T0 + timedelta(minutes=5)), "web", "youtube.com", "Google Chrome"),
        Activity("3", "LAB1-PC07", other, iso(T0 + timedelta(minutes=50)), "web", "eba.gov.tr", "Google Chrome"),
    ])
    assert [a.id for a in db.activity(account="25-1409")] == ["1", "2"]
    assert [a.id for a in db.activity(account="mlab\\25-1409")] == ["1", "2"]
    assert [a.id for a in db.activity(kinds={"web"})] == ["2", "3"]
    assert [a.id for a in db.activity(since=T0 + timedelta(minutes=1), until=T0 + timedelta(minutes=10))] == ["2"]
    assert [a.id for a in db.activity(limit=1)] == ["3"]  # the newest

    # Kept 14 days by default; a part that's off is deleted at once.
    assert db.prune_activity(T0 - timedelta(days=1), {"sign-in", "sign-out", "web"}, T0) == 0
    assert db.prune_activity(T0 - timedelta(days=1), {"web"}, T0) == 1
    assert db.prune_activity(T0 + timedelta(seconds=1), {"web"}, T0) == 2
    assert db.activity() == []


def test_settings_are_checked(settings: Settings) -> None:
    assert on(settings, "sessions", "apps", "web").problems() == []
    assert "MLAB_PCS_ACTIVITY: unknown screens (use sessions, apps, web)" in on(settings, "screens").problems()
    assert "MLAB_PCS_ACTIVITY_DAYS must be 1-90" in dataclasses.replace(settings, activity_days=365).problems()


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for key in list(os.environ):
        if key.startswith("MLAB_PCS_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("TZ", "Europe/Istanbul")  # UTC+3: the command shows the server's local time
    time.tzset()
    path = tmp_path / ".env"
    path.write_text(f"MLAB_PCS_DB={tmp_path / 'pcs.sqlite3'}\nMLAB_PCS_REALM={REALM}\nMLAB_PCS_ACTIVITY=sessions,apps,web\n")
    yield path
    monkeypatch.delenv("TZ")
    time.tzset()


def test_cli_shows_the_log_and_logs_each_look(env: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = Database(tmp_path / "pcs.sqlite3")
    db.record_checkin("LAB1-PC07", "p", T0, "0.7.0", None, None, {}, [], activity=[
        Activity("1", "LAB1-PC07", USER, "2099-01-01T08:00:00Z", "sign-in", USER),
        Activity("2", "LAB1-PC07", USER, "2099-01-01T08:01:00Z", "app-open", "Google Chrome", r"C:\chrome.exe"),
        Activity("3", "LAB1-PC07", USER, "2099-01-01T08:02:00Z", "web", "youtube.com", "Google Chrome"),
    ])

    assert main(["--env", str(env), "activity", "--user", "25-1409", "--kind", "apps", "--kind", "web"]) == 0
    out = capsys.readouterr().out
    assert "2099-01-01 11:01:00  LAB1-PC07  MLAB\\25-1409  opened   Google Chrome  C:\\chrome.exe" in out
    assert "visited  youtube.com" in out and "signed in" not in out

    assert main(["--env", str(env), "activity", "--since", "2099-01-01T11:01:30"]) == 0  # local time
    assert "youtube.com" in capsys.readouterr().out

    assert main(["--env", str(env), "activity", "--lookups"]) == 0
    out = capsys.readouterr().out
    assert "--user 25-1409 --kind apps,web" in out and "--since 2099-01-01T11:01:30" in out
    lookups = sqlite3.connect(tmp_path / "pcs.sqlite3").execute("SELECT by, rows FROM activity_lookup").fetchall()
    assert [rows for _, rows in lookups] == [2, 1]  # --lookups itself isn't a look at the log


def test_cli_says_when_the_log_is_off(env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    env.write_text(env.read_text().replace("MLAB_PCS_ACTIVITY=sessions,apps,web\n", ""))
    assert main(["--env", str(env), "activity", "--since", "2h"]) == 0
    assert "The activity log is off" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(["--env", str(env), "activity", "--kind", "screens"])
    assert main(["--env", str(env), "activity", "--since", "yesterday"]) != 0


def test_redacted_config_still_shows_the_switches(settings: Settings) -> None:
    cfg = agentconfig.redacted(agentconfig.build(on(settings, "apps"), None))
    assert json.loads(json.dumps(cfg))["activity"] == {"sessions": False, "apps": True, "web": False}
