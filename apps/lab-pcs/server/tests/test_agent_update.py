"""Who is offered the server's agent (ADR 0017): test PCs at once, the others once it's released."""

from __future__ import annotations

import dataclasses
import hashlib
import os
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from mlab_pcs import agentconfig
from mlab_pcs.app import create_app
from mlab_pcs.cli import main
from mlab_pcs.config import Settings
from mlab_pcs.db import AgentRollout, Database

from conftest import T0
from test_app import PC, checkin, report
from test_manage import WRITE, clock, directory, sign_in, world  # noqa: F401 (fixtures)

EXE = b"synthetic agent"
SHA = hashlib.sha256(EXE).hexdigest()
OFFER = {"version": "0.10.0", "sha256": SHA}
URL = "/api/manage/agent-update"


@pytest.fixture
def files(settings: Settings, tmp_path: Path) -> Settings:
    (tmp_path / "mlab-agent-0.10.0.exe").write_bytes(EXE)
    return dataclasses.replace(settings, agent=str(tmp_path / "mlab-agent-0.10.0.exe"))


@pytest.fixture
def dash(files: Settings, world: Database, auth, directory, clock) -> TestClient:  # noqa: F811
    return TestClient(create_app(files, world, auth, now=clock, directory=directory), base_url="https://testserver")


def test_test_pcs_first_then_everyone(files: Settings, settings: Settings) -> None:
    offer = agentconfig.agent_offer
    assert offer(files, AgentRollout(), "LAB1-PC01") is None
    assert offer(files, AgentRollout(("LAB1-PC01",)), "LAB1-PC01") == OFFER
    assert offer(files, AgentRollout(("LAB1-PC01",)), "LAB1-PC02") is None
    assert offer(files, AgentRollout((), SHA), "LAB1-PC02") == OFFER
    # Released covers that file only: the next version starts with the test PCs again.
    Path(files.agent).write_bytes(b"synthetic agent, built again")
    assert offer(files, AgentRollout((), SHA), "LAB1-PC02") is None
    assert offer(settings, AgentRollout(("LAB1-PC01",), SHA), "LAB1-PC01") is None  # no file


def test_an_offer_changes_the_config_version(settings: Settings) -> None:
    assert agentconfig.build(settings, None, agent=OFFER)["version"] != agentconfig.build(settings, None)["version"]


def test_a_pc_gets_the_offer_at_its_check_in_and_downloads_it(files: Settings, db: Database, auth) -> None:
    client = TestClient(create_app(files, db, auth, now=lambda: T0))
    assert "agent" not in checkin(client, report()).json()["config"]
    db.set_agent_released(SHA)
    assert checkin(client, report()).json()["config"]["agent"] == OFFER
    assert client.get(f"/api/agent/apps/{SHA}", headers={"Authorization": f"Negotiate {PC}"}).content == EXE


def test_the_file_name_must_give_the_version(settings: Settings, tmp_path: Path) -> None:
    (tmp_path / "mlab-agent.exe").write_bytes(EXE)
    assert any("MLAB_PCS_AGENT" in p for p in dataclasses.replace(settings, agent=str(tmp_path / "mlab-agent.exe")).problems())


def test_admins_roll_it_out_from_the_dashboard(dash: TestClient, world: Database) -> None:  # noqa: F811
    sign_in(dash, "bt-yonetici")
    assert dash.get(URL).json() == {"version": "0.10.0", "testPcs": [], "released": False}
    r = dash.put(URL, json={"testPcs": ["lab1-pc01"]}, headers=WRITE)
    assert r.json()["testPcs"] == ["LAB1-PC01"]
    assert dash.put(URL, json={"testPcs": ["NO-SUCH"]}, headers=WRITE).status_code == 404
    # The page showed another version than the server has now: nothing is released unseen.
    assert dash.put(URL, json={"release": "0.9.9"}, headers=WRITE).status_code == 409
    assert world.agent_rollout().released is None
    assert dash.put(URL, json={"release": "0.10.0"}, headers=WRITE).json()["released"] is True
    assert dash.put(URL, json={"release": None}, headers=WRITE).json()["released"] is False
    assert [c.action for c in world.changes()][:3] == ["agent held back", "agent released", "agent test PCs"]


def test_teachers_cant(dash: TestClient) -> None:
    sign_in(dash, "ogretmen1")
    assert dash.get(URL).status_code == 403
    assert dash.put(URL, json={"release": "0.10.0"}, headers=WRITE).status_code == 403


@pytest.mark.parametrize("body", [{}, {"testPcs": "LAB1-PC01"}, {"testPcs": ["a b"]}, {"testPcs": [1]}])
def test_bad_requests(dash: TestClient, body: dict) -> None:
    sign_in(dash, "bt-yonetici")
    assert dash.put(URL, json=body, headers=WRITE).status_code == 400


def test_the_command_line(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    for key in [k for k in os.environ if k.startswith("MLAB_PCS_")]:
        monkeypatch.delenv(key)   # what an earlier test's command line loaded
    exe = tmp_path / "mlab-agent-0.10.0.exe"
    exe.write_bytes(EXE)
    env = tmp_path / ".env"
    env.write_text(f"MLAB_PCS_DB={tmp_path / 'pcs.sqlite3'}\nMLAB_PCS_REALM=AD.MLAB.TEST\nMLAB_PCS_AGENT={exe}\n")

    def run(*args: str) -> int:
        return main(["--env", str(env), *args])
    assert run("rooms", "add", "lab-1") == 0 and run("assign", "lab-1", "LAB1-PC01", "LAB1-PC02") == 0
    assert run("agent", "test") == 1 and run("agent", "test", "NO-SUCH") == 1
    assert run("agent", "test", "lab1-pc01") == 0
    capsys.readouterr()
    assert run("config", "LAB1-PC01") == 0 and SHA in capsys.readouterr().out
    assert run("config", "LAB1-PC02") == 0 and SHA not in capsys.readouterr().out
    assert run("agent", "release") == 0 and "every PC" in capsys.readouterr().out
    assert run("config", "LAB1-PC02") == 0 and SHA in capsys.readouterr().out
    assert run("agent", "hold") == 0 and run("agent", "test", "--none") == 0
