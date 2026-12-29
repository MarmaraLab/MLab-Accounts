"""Commands to PCs and temporary SSH (ADR 0032). Synthetic PCs, accounts and keys."""

import dataclasses
import threading
from datetime import timedelta
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from mlab_pcs import cli, remote
from mlab_pcs.app import create_app, handle_checkin, parse_report
from mlab_pcs.config import Settings
from mlab_pcs.db import iso, utc_now
from mlab_pcs.devices import hashed
from mlab_pcs.manage import COOKIE

from conftest import REALM, T0
from test_manage import WRITE, clock, directory, sign_in, world  # noqa: F401 (fixtures)

KEY = "ssh-ed25519 " + "A" * 68
PC = "LAB1-PC01"
SERVER = "10.0.0.2"


@pytest.fixture
def on(settings: Settings, tmp_path: Path) -> Settings:
    (tmp_path / "OpenSSH-Win64.zip").write_bytes(b"synthetic archive")
    return dataclasses.replace(settings, remote=True, openssh=str(tmp_path / "OpenSSH-Win64.zip"))


@pytest.fixture
def admin(on, world, auth, directory, clock) -> TestClient:
    client = TestClient(create_app(on, world, auth, now=clock, directory=directory), base_url="https://testserver")
    sign_in(client, "bt-yonetici")
    strengthen(world, client)
    checkin(on, world, clock())
    return client


def strengthen(db, client) -> None:
    """As if they had just given a code."""
    with db.connect() as conn:
        conn.execute("UPDATE device SET code_at = used_at WHERE id = (SELECT device FROM web_session WHERE id_hash = ?)",
                     (hashed(client.cookies[COOKIE]),))


def checkin(settings, db, now, pc=PC, version="0.15.0", **body):
    report = parse_report({"agentVersion": version, **body}, pc)
    return handle_checkin(db, settings, pc, f"{pc}$@{REALM}", report, "10.0.0.5", now, SERVER)


def send(client, script="hostname", **more):
    return client.post(f"/api/manage/pcs/{PC}/remote", json={"script": script, **more}, headers=WRITE)


def test_a_command_goes_out_once_and_its_output_comes_back(admin, on, world, clock) -> None:
    command = send(admin, seconds=90).json()["id"]
    answer = checkin(on, world, clock())
    assert answer["commands"] == [{"id": command, "kind": "run", "script": "hostname", "seconds": 90,
                                   "until": iso(clock() + remote.PICK_UP)}]
    assert answer["nextSeconds"] == remote.BUSY_SECONDS
    assert checkin(on, world, clock())["commands"] == []
    assert admin.get(f"/api/manage/pcs/{PC}/remote").json()["commands"][0]["state"] == "running"

    checkin(on, world, clock(), results=[{"id": command, "exitCode": 0, "output": "çıktı\n"}])
    shown = admin.get(f"/api/manage/pcs/{PC}/remote").json()["commands"][0]
    assert (shown["state"], shown["exitCode"], shown["output"], shown["by"]) == ("done", 0, "çıktı\n", "bt-yonetici")
    clock.t += timedelta(minutes=5)
    assert "nextSeconds" not in checkin(on, world, clock())
    assert world.changes(1)[0].action == "command sent" and "hostname" in world.changes(1)[0].detail


def test_only_admins_with_a_second_factor(admin, on, world, auth, directory, clock) -> None:
    client = TestClient(create_app(on, world, auth, now=clock, directory=directory), base_url="https://testserver")
    assert send(client).status_code == 401
    sign_in(client, "ogretmen1")
    strengthen(world, client)
    assert send(client).status_code == 403
    client.cookies.clear()
    assert sign_in(client, "bt-yonetici").json()["strong"] is False   # Windows sign-in: no second factor
    for r in (send(client), client.get(f"/api/manage/pcs/{PC}/remote"),
              client.post(f"/api/manage/pcs/{PC}/ssh", json={"publicKey": KEY}, headers=WRITE)):
        assert r.status_code == 403 and r.json()["code"] == "strong"
    assert admin.post(f"/api/manage/pcs/{PC}/remote", json={"script": "x"}).status_code == 403   # no write header
    assert world.remote(PC) == []


def test_turning_the_second_factor_off_ends_the_right(admin, world) -> None:
    world.set_second_factor("BT-Yonetici", False)
    assert send(admin).json()["code"] == "strong"


def test_off_by_default(settings, world, auth, directory, clock) -> None:
    client = TestClient(create_app(settings, world, auth, now=clock, directory=directory), base_url="https://testserver")
    assert sign_in(client, "bt-yonetici").json()["remote"] is False
    strengthen(world, client)
    assert send(client).status_code == 404
    world.add_remote(PC, "x", "run", "hostname", 60, clock(), clock() + timedelta(minutes=5))   # from when it was on
    answer = checkin(settings, world, clock())
    assert answer["commands"] == [] and "remote" not in answer["config"]


def test_the_config_says_it_is_on_and_keeps_pcs_awake(on, settings, world, clock) -> None:
    assert checkin(on, world, clock())["config"]["remote"] is True
    assert checkin(settings, world, clock())["config"]["keepAwake"] is True
    assert "keepAwake" not in checkin(dataclasses.replace(settings, keep_awake=False), world, clock())["config"]


def test_a_pc_cant_answer_for_another(admin, on, world, clock) -> None:
    command = send(admin).json()["id"]
    checkin(on, world, clock(), pc="LAB2-PC01", results=[{"id": command, "exitCode": 0, "output": "fake"}])
    checkin(on, world, clock())
    checkin(on, world, clock(), pc="LAB2-PC01", results=[{"id": command, "exitCode": 0, "output": "fake"}])
    assert world.remote(PC)[0].finished_at is None
    checkin(on, world, clock(), results=[{"id": command, "exitCode": 1, "output": "first"}])
    checkin(on, world, clock(), results=[{"id": command, "exitCode": 0, "output": "second"}])
    assert world.remote(PC)[0].output == "first"


def test_a_command_nobody_picked_up_never_runs(admin, on, world, clock) -> None:
    send(admin)
    clock.t += remote.PICK_UP + timedelta(seconds=1)
    assert checkin(on, world, clock())["commands"] == []
    assert admin.get(f"/api/manage/pcs/{PC}/remote").json()["commands"][0]["state"] == "late"


def test_a_command_without_an_answer_is_given_up_on(admin, on, world, clock) -> None:
    send(admin)
    checkin(on, world, clock())
    clock.t += timedelta(seconds=61) + remote.ANSWER
    assert admin.get(f"/api/manage/pcs/{PC}/remote").json()["commands"][0]["state"] == "lost"


def test_refuses_what_cant_work(admin, on, world, clock) -> None:
    for script, more in (("", {}), ("  \n", {}), ("x" * 8001, {}), (5, {}), ("x", {"seconds": 0}), ("x", {"seconds": True}),
                         ("x", {"seconds": 1801})):
        assert send(admin, script, **more).status_code == 400, (script, more)
    checkin(on, world, clock(), version="0.14.1")
    assert "0.15.0" in send(admin).json()["error"]
    checkin(on, world, clock())
    clock.t += timedelta(minutes=5)
    assert "kapalı" in send(admin).json()["error"]
    assert world.remote(PC) == []


def test_long_and_odd_results_are_cut_or_dropped() -> None:
    r = parse_report({"agentVersion": "0.15.0", "results": [
        {"id": "a", "output": "x" * 70_000, "exitCode": True}, {"output": "no id"}, "junk"]}, PC)
    assert len(r.results) == 1
    assert (len(r.results[0]["output"]), r.results[0]["truncated"], r.results[0]["exit_code"]) == (60_000, True, None)
    with pytest.raises(ValueError):
        parse_report({"results": [{}] * 21}, PC)


def ssh(client, **body):
    return client.post(f"/api/manage/pcs/{PC}/ssh", json={"publicKey": KEY + " me@home", **body}, headers=WRITE)


def test_ssh_opens_for_the_key_from_the_server_only(admin, on, world, clock) -> None:
    assert ssh(admin, minutes=30).status_code == 201
    state = lambda: admin.get(f"/api/manage/pcs/{PC}/remote").json()["ssh"]  # noqa: E731
    assert state() == {"state": "opening"}
    clock.t += timedelta(minutes=1)
    command = checkin(on, world, clock())["commands"][0]
    assert command["publicKey"] == KEY and command["from"] == SERVER
    assert command["until"] == iso(clock() + timedelta(minutes=30))   # counted from when the PC gets it
    assert len(command["sha256"]) == 64
    checkin(on, world, clock(), sshUntil=command["until"], sshHostKey="ssh-ed25519 HOST")
    assert state() == {"state": "open", "until": command["until"], "hostKey": "ssh-ed25519 HOST", "address": "10.0.0.5",
                       "port": 2222, "account": "mlab-ssh"}
    assert admin.delete(f"/api/manage/pcs/{PC}/ssh", headers=WRITE).status_code == 201
    assert state() == {"state": "closing"}
    assert checkin(on, world, clock())["commands"][0]["kind"] == "ssh-close"
    checkin(on, world, clock())
    assert state() is None


def test_ssh_that_failed_or_closed_says_so(admin, on, world, clock) -> None:
    state = lambda: admin.get(f"/api/manage/pcs/{PC}/remote").json()["ssh"]  # noqa: E731
    event = lambda i, kind, **data: {"id": i, "time": iso(clock()), "kind": kind, "data": data}  # noqa: E731
    ssh(admin)
    checkin(on, world, clock())
    checkin(on, world, clock(), events=[event("e1", "ssh-failed", error="no room"), event("e2", "ssh-closed", reason="")])
    assert state() == {"state": "failed", "error": "no room"}
    ssh(admin)
    checkin(on, world, clock())
    checkin(on, world, clock(), events=[event("e3", "ssh-closed", reason="")])
    assert state() is None
    ssh(admin)
    checkin(on, world, clock())
    clock.t += remote.OPENING   # the PC says nothing more about it
    assert state() is None


@pytest.mark.parametrize("key", ["", "hello", None, 'command="calc" ' + KEY, KEY + "\n" + KEY, "ssh-ed25519 short",
                                 "ssh-dss " + "A" * 68, "ssh-ed25519 " + "A" * 68 + "\nfrom"])
def test_refuses_anything_but_one_plain_public_key(admin, world, key) -> None:
    assert ssh(admin, publicKey=key).status_code == 400
    assert world.remote(PC) == []


def test_agents_fetch_openssh_only_while_it_is_on(admin, on, settings, world, auth, clock, directory) -> None:
    path = "/api/agent/apps/" + remote.openssh_hash(on)
    who = {"Authorization": f"Negotiate {PC}$@{REALM}"}
    assert admin.get(path, headers=who).content == b"synthetic archive"
    off = TestClient(create_app(dataclasses.replace(on, remote=False), world, auth, now=clock, directory=directory))
    assert off.get(path, headers=who).status_code == 404


def test_old_commands_go_after_a_month(admin, world, clock) -> None:
    send(admin)
    assert world.prune_remote(clock() - timedelta(days=remote.REMOTE_DAYS)) == 0
    assert world.prune_remote(clock() + timedelta(seconds=1)) == 1


def test_the_command_line_waits_for_the_answer(on, world, capsys) -> None:
    checkin(on, world, utc_now())
    args = cli.build_parser().parse_args(["run", PC, "hostname"])

    def answer() -> None:
        while not (commands := checkin(on, world, utc_now())["commands"]):
            pass
        checkin(on, world, utc_now(), results=[{"id": commands[0]["id"], "exitCode": 3, "output": "LAB1-PC01"}])

    pc = threading.Thread(target=answer)
    pc.start()
    assert cli.cmd_run(args, on, world) == 1
    pc.join()
    assert capsys.readouterr().out == "LAB1-PC01\n"
    with pytest.raises(cli.UserError):
        cli.cmd_run(args, dataclasses.replace(on, remote=False), world)
