"""The offline classroom code in the dashboard (ADR 0005): teachers get their rooms' codes and QR
codes, admins any room's, and every look is recorded without the code. Synthetic rooms and accounts."""

from __future__ import annotations

from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

from starlette.testclient import TestClient

from mlab_pcs import codes
from mlab_pcs.db import Database
from mlab_pcs.staff import Person

from conftest import T0
from test_manage import (Clock, FakeDirectory, client, clock, directory, istanbul, sign_in,  # noqa: F401 (fixtures)
                         world)


def expected(db: Database, room: str, at=T0) -> tuple[str, int]:
    return codes.current(db.room(room).secret, 600, 6, "Lab", at=at.timestamp())


def test_a_teacher_gets_their_rooms_code_and_not_anothers(client: TestClient, world: Database) -> None:
    sign_in(client, "ogretmen1")
    r = client.get("/api/manage/rooms/lab-1/code")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    code, left = expected(world, "lab-1")
    assert r.json() == {"room": "lab-1", "code": code, "prefix": "Lab", "secondsLeft": left, "step": 600,
                        "account": "ogrenci"}
    assert code.startswith("Lab") and len(code) == 9 and left == 200   # T0 is 400 s into its step

    for path in ("lab-2/code", "lab-2/enroll", "nope/code", "Lab-1/code", "..%2Flab-1/code"):
        assert client.get(f"/api/manage/rooms/{path}").status_code == 404, path


def test_the_code_counts_down_and_rolls_over(client: TestClient, world: Database, clock: Clock) -> None:
    sign_in(client, "ogretmen1")
    first = client.get("/api/manage/rooms/lab-1/code").json()
    clock.t += timedelta(seconds=60)
    later = client.get("/api/manage/rooms/lab-1/code").json()
    assert later["code"] == first["code"] and later["secondsLeft"] == first["secondsLeft"] - 60
    clock.t += timedelta(seconds=later["secondsLeft"])
    rolled = client.get("/api/manage/rooms/lab-1/code").json()
    assert (rolled["code"], rolled["secondsLeft"]) == expected(world, "lab-1", clock.t) and rolled["secondsLeft"] == 600


def test_an_admin_gets_any_rooms_code_and_qr(client: TestClient, world: Database) -> None:
    sign_in(client, "bt-yonetici")
    assert client.get("/api/manage/rooms/lab-2/code").json()["code"] == expected(world, "lab-2")[0]
    assert client.get("/api/manage/rooms/nope/code").status_code == 404

    r = client.get("/api/manage/rooms/lab-2/enroll")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    body = r.json()
    uri = urlsplit(body["uri"])
    assert uri.scheme == "otpauth" and uri.netloc == "totp"
    query = parse_qs(uri.query)
    assert query["secret"] == [world.room("lab-2").secret] and query["period"] == ["600"]
    assert query["issuer"] == ["MLab"]
    assert body["svg"].startswith("data:image/svg+xml") and body["step"] == 600


def test_signed_out_and_account_admins_get_no_codes(client: TestClient, directory: FakeDirectory) -> None:
    for path in ("lab-1/code", "lab-1/enroll"):
        assert client.get(f"/api/manage/rooms/{path}").status_code == 401
    directory.people["hesap-yonetici"] = Person("hesap-yonetici", "Deneme Hesap", None, accounts=True)
    sign_in(client, "hesap-yonetici")
    for path in ("lab-1/code", "lab-1/enroll"):
        assert client.get(f"/api/manage/rooms/{path}").status_code == 403


def test_each_look_is_recorded_without_the_code(client: TestClient, world: Database) -> None:
    sign_in(client, "ogretmen1")
    code = client.get("/api/manage/rooms/lab-1/code").json()["code"]
    client.get("/api/manage/rooms/lab-1/enroll")
    client.get("/api/manage/rooms/lab-2/code")                       # refused: not recorded
    changes = [(c.by, c.action, c.detail) for c in reversed(world.changes())]
    assert changes == [("ogretmen1", "offline code shown", "lab-1"), ("ogretmen1", "offline QR shown", "lab-1")]
    secret = world.room("lab-1").secret
    assert not any(code in str(c) or code[3:] in str(c) or secret in str(c) for c in world.changes())
