from __future__ import annotations

from pathlib import Path

import pytest

from mlab_pcs.cli import main
from mlab_pcs.db import Database


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for key in list(__import__("os").environ):
        if key.startswith("MLAB_PCS_"):
            monkeypatch.delenv(key)
    path = tmp_path / ".env"
    path.write_text(
        f"MLAB_PCS_DB={tmp_path / 'pcs.sqlite3'}\n"
        "MLAB_PCS_REALM=AD.MLAB.TEST\n"
        "MLAB_PCS_WIFI_SSID=Okul\n"
        "MLAB_PCS_WIFI_KEY=synthetic-pass-123\n")
    return path


def run(env: Path, *args: str) -> int:
    return main(["--env", str(env), *args])


def test_rooms_assign_code_and_config(env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(env, "rooms", "add", "lab-1") == 0
    assert run(env, "rooms", "add", "lab-1") == 1  # already exists
    assert run(env, "assign", "lab-1", "lab1-pc01", "LAB1-PC02") == 0
    capsys.readouterr()

    assert run(env, "rooms") == 0
    assert "lab-1  2" in capsys.readouterr().out

    assert run(env, "code", "lab-1") == 0
    assert capsys.readouterr().out.startswith("Lab")

    assert run(env, "config", "LAB1-PC01") == 0
    out = capsys.readouterr().out
    assert '"room": "lab-1"' in out and '"secret": "***"' in out and "synthetic-pass-123" not in out


def test_rotate_changes_the_code_secret(env: Path, tmp_path: Path) -> None:
    run(env, "rooms", "add", "lab-1")
    db = Database(tmp_path / "pcs.sqlite3")
    before = db.room("lab-1").secret
    assert run(env, "rooms", "rotate", "lab-1") == 0
    assert db.room("lab-1").secret != before


def test_enroll_prints_the_uri(env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    run(env, "rooms", "add", "lab-1")
    capsys.readouterr()
    assert run(env, "enroll", "lab-1") == 0
    assert "otpauth://totp/MLab:lab-1" in capsys.readouterr().out


def test_commands_need_a_known_pc(env: Path) -> None:
    assert run(env, "maintenance", "LAB1-PC09") == 1
    run(env, "rooms", "add", "lab-1")
    run(env, "assign", "lab-1", "LAB1-PC09")
    assert run(env, "maintenance", "LAB1-PC09", "--minutes", "30") == 0
    assert run(env, "wipe", "LAB1-PC09") == 0


def test_bad_names_are_refused(env: Path) -> None:
    assert run(env, "rooms", "add", "Lab 1") == 1
    assert run(env, "rooms", "add", "none") == 1
    assert run(env, "assign", "none", "not/a/pc") == 1


def test_invalid_settings_stop_every_command(env: Path) -> None:
    bad = env.with_name("bad.env")
    bad.write_text(env.read_text().replace("synthetic-pass-123", "short"))
    assert main(["--env", str(bad), "pcs"]) == 2
