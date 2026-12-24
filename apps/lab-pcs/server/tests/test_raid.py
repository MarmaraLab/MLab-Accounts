"""The disk arrays' state, from a made-up /sys/block."""

from __future__ import annotations

from pathlib import Path

import pytest
from starlette.testclient import TestClient

from mlab_pcs import raid
from mlab_pcs.app import create_app

from test_manage import clock, directory, world  # noqa: F401 (fixtures)


def write(path: Path, text: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text if isinstance(text, bytes) else (text + "\n").encode())


@pytest.fixture
def block(tmp_path: Path) -> Path:
    """RAID 5 on partitions of three disks, healthy."""
    root = tmp_path / "block"
    for i, disk in enumerate(("sdb", "sdc", "sdd")):
        write(root / disk / "device" / "model", "SYNTHETIC-1TB   ")
        write(root / disk / "device" / "vpd_pg80", b"\x00\x80\x00\x14     TEST-000" + str(i).encode())
        write(root / disk / f"{disk}1" / "partition", "1")
        member = root / "md0" / "md" / f"dev-{disk}1"
        write(member / "state", "in_sync")
        (member / "block").symlink_to(root / disk / f"{disk}1")
    for name, value in (("raid_disks", "3"), ("level", "raid5"), ("degraded", "0"), ("array_state", "clean"),
                        ("sync_action", "idle"), ("sync_completed", "none")):
        write(root / "md0" / "md" / name, value)
    return root


def test_no_array(tmp_path: Path) -> None:
    assert raid.arrays(tmp_path) == [] and raid.arrays(tmp_path / "nothing") == []


def test_a_healthy_array(block: Path) -> None:
    [a] = raid.arrays(block)
    assert (a["name"], a["state"], a["disks"], a["missing"], a["broken"]) == ("md0", "ok", 3, 0, [])
    assert a["working"][0] == {"name": "sdb", "model": "SYNTHETIC-1TB", "serial": "TEST-0000"}
    write(block / "md0/md/sync_action", "check")   # the monthly check is no problem
    write(block / "md0/md/sync_completed", "10 / 100")
    assert raid.arrays(block)[0]["state"] == "ok"


def test_a_failed_disk_still_there(block: Path) -> None:
    write(block / "md0/md/degraded", "1")
    write(block / "md0/md/dev-sdc1/state", "faulty,blocked")
    [a] = raid.arrays(block)
    assert (a["state"], a["missing"], a["spare"]) == ("degraded", 1, 0)
    assert [d["serial"] for d in a["working"]] == ["TEST-0000", "TEST-0002"]
    assert [d["serial"] for d in a["broken"]] == ["TEST-0001"]


def test_a_disk_that_vanished(block: Path) -> None:
    write(block / "md0/md/degraded", "1")
    write(block / "md0/md/dev-sdc1/state", "faulty")
    (block / "sdc").rename(block.parent / "gone")
    assert raid.arrays(block)[0]["broken"] == [{"name": "sdc1", "model": "", "serial": ""}]


def test_a_new_disk_being_filled(block: Path) -> None:
    write(block / "md0/md/degraded", "1")
    write(block / "md0/md/dev-sdc1/state", "spare")
    write(block / "md0/md/sync_action", "recover")
    write(block / "md0/md/sync_completed", "983 / 1000")
    [a] = raid.arrays(block)
    assert (a["state"], a["progress"], len(a["working"])) == ("rebuilding", 98, 2)


@pytest.mark.parametrize(("level", "missing", "state"), [("raid5", 2, "failed"), ("raid6", 2, "degraded"),
                                                         ("raid1", 2, "degraded"), ("raid1", 3, "failed")])
def test_how_many_disks_a_level_can_lose(block: Path, level: str, missing: int, state: str) -> None:
    write(block / "md0/md/level", level)
    write(block / "md0/md/degraded", str(missing))
    assert raid.arrays(block)[0]["state"] == state


def test_an_array_that_didnt_start(block: Path) -> None:
    write(block / "md0/md/array_state", "inactive")
    assert raid.arrays(block)[0]["state"] == "failed"


def test_only_admins_see_it(settings, world, auth, clock, directory, block, monkeypatch) -> None:  # noqa: F811
    monkeypatch.setattr(raid, "SYS_BLOCK", block)
    app = create_app(settings, world, auth, now=clock, directory=directory)
    for account, status in (("bt-yonetici", 200), ("ogretmen1", 403)):
        web = TestClient(app, base_url="https://pcs.example.test:8443")
        web.get("/api/manage/login", headers={"Authorization": f"Negotiate {account}@AD.MLAB.TEST"})
        answer = web.get("/api/manage/server")
        assert answer.status_code == status
        if status == 200:
            assert answer.json()["raid"][0]["name"] == "md0"
