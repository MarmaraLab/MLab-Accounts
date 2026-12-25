from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from mlab_pcs import veyonkeys
from mlab_pcs.auth import AuthResult
from mlab_pcs.config import Settings, Wifi
from mlab_pcs.db import Database

REALM = "AD.MLAB.TEST"
T0 = datetime(2025, 12, 6, 5, 46, 40, tzinfo=timezone.utc)  # unix 1765000000


@pytest.fixture(autouse=True)
def small_veyon_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Rooms' Veyon keys are 4096-bit RSA; tests make small ones, which are quicker."""
    monkeypatch.setattr(veyonkeys, "KEY_BITS", 1024)


def before_updates(conn) -> None:
    """Takes out what schemas 10 to 15 added (ADRs 0018, 0016, 0025 and 0026), for tests that upgrade an older database."""
    for table in ("win_update", "pc_update", "pc_program", "shared_file", "profile", "student_flag"):
        conn.execute(f"DROP TABLE {table}")
    for column in ("build", "build_since", "update_restart_at", "update_restart_ids"):
        conn.execute(f"ALTER TABLE pc DROP COLUMN {column}")


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        db_path=tmp_path / "pcs.sqlite3",
        realm=REALM,
        wifi=Wifi(ssid="Okul", key="synthetic-pass-123"),
        wipe_keep=(r"MLAB\yonetici",),
    )


@pytest.fixture
def db(settings: Settings) -> Database:
    return Database(settings.db_path)


class FakeAuthenticator:
    """Accepts `Negotiate <principal>` and echoes a mutual-auth token."""

    def authenticate(self, authorization: str | None) -> AuthResult:
        if not authorization or not authorization.startswith("Negotiate "):
            return AuthResult(None)
        return AuthResult(authorization.split(" ", 1)[1], "bXV0dWFs")


@pytest.fixture
def auth() -> FakeAuthenticator:
    return FakeAuthenticator()
