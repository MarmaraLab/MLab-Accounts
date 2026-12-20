"""Veyon and the teacher program, which the server hands out by itself (ADR 0014)."""

from __future__ import annotations

import dataclasses
import hashlib
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from mlab_pcs import agentconfig
from mlab_pcs.app import create_app
from mlab_pcs.config import Settings
from mlab_pcs.db import Database

from conftest import T0
from test_app import PC, checkin, report


@pytest.fixture
def files(settings: Settings, tmp_path: Path) -> Settings:
    (tmp_path / "veyon-4.11.7.0-win64-setup.exe").write_bytes(b"synthetic veyon installer")
    (tmp_path / "mlab-teacher-0.1.0.exe").write_bytes(b"synthetic teacher program")
    return dataclasses.replace(settings, veyon_installer=str(tmp_path / "veyon-4.11.7.0-win64-setup.exe"),
                               teacher_app=str(tmp_path / "mlab-teacher-0.1.0.exe"))


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def test_lab_pcs_get_veyon_without_master(files: Settings) -> None:
    apps = agentconfig.build(files, None)["apps"]
    assert apps == [{"id": "MLab.Veyon", "name": "Veyon", "version": "4.11.7.0", "sha256": sha(b"synthetic veyon installer"),
                     "type": "exe", "args": "/S /NoMaster", "detect": "Veyon"}]


def test_teacher_pcs_get_master_and_the_program_first(files: Settings, db: Database) -> None:
    from test_apps import app_entry
    apps = agentconfig.build(files, None, [app_entry()], role="teacher")["apps"]
    assert [(a["id"], a["args"], a.get("detect")) for a in apps] == [
        ("MLab.VeyonMaster", "/S", None),           # once, over a Veyon without Master
        ("MLab.Teacher", "install", "MLabTeacher"),
        ("Example.Zipper", "", "{11111111-2222-3333-4444-555555555555}"),
    ]
    assert apps[1]["version"] == "0.1.0" and apps[1]["sha256"] == sha(b"synthetic teacher program")


def test_nothing_without_the_files(settings: Settings) -> None:
    assert "apps" not in agentconfig.build(settings, None, role="teacher")


def test_agents_download_them_by_hash(files: Settings, db: Database, auth) -> None:
    client = TestClient(create_app(files, db, auth, now=lambda: T0))
    checkin(client, report())  # the PC exists
    get = lambda h: client.get(f"/api/agent/apps/{h}", headers={"Authorization": f"Negotiate {PC}"})  # noqa: E731
    assert get(sha(b"synthetic veyon installer")).content == b"synthetic veyon installer"
    assert get(sha(b"synthetic teacher program")).content == b"synthetic teacher program"
    assert get(sha(b"something else")).status_code == 404
    assert client.get(f"/api/agent/apps/{sha(b'synthetic veyon installer')}").status_code == 401


def test_the_names_carry_the_versions(files: Settings, tmp_path: Path) -> None:
    assert files.problems() == []
    (tmp_path / "veyon-setup.exe").write_bytes(b"x")
    (tmp_path / "mlab-teacher.exe").write_bytes(b"x")
    bad = dataclasses.replace(files, veyon_installer=str(tmp_path / "veyon-setup.exe"),
                              teacher_app=str(tmp_path / "mlab-teacher.exe"))
    assert [p.split(" must")[0] for p in bad.problems()] == ["MLAB_PCS_VEYON_INSTALLER", "MLAB_PCS_TEACHER_APP"]
    assert dataclasses.replace(files, teacher_app=str(tmp_path / "missing-0.1.0.exe")).problems() == [
        "MLAB_PCS_TEACHER_APP is not a file"]
