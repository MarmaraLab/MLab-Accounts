"""The app catalog (ADR 0007): winget lookups, installer choice, check-ins and the CLI. No network:
the index is a small synthetic database and downloads are faked."""

from __future__ import annotations

import dataclasses
import hashlib
import io
import sqlite3
import zipfile
from pathlib import Path

import pytest
from starlette.testclient import TestClient

from mlab_pcs import winget
from mlab_pcs.app import create_app
from mlab_pcs.cli import main
from mlab_pcs.db import SCHEMA_VERSION, App, Database, InstalledApp

from conftest import REALM, T0, before_updates
from test_app import PC, checkin, client, report  # noqa: F401 (client is a fixture)

INSTALLER = b"MZ synthetic installer"
SHA = hashlib.sha256(INSTALLER).hexdigest()

MANIFEST = {
    "PackageIdentifier": "Example.Zipper",
    "PackageVersion": "2.1",
    "Scope": "machine",
    "Installers": [
        {"Architecture": "x86", "InstallerType": "nullsoft", "InstallerUrl": "https://example.org/z-x86.exe",
         "InstallerSha256": "A" * 64, "ProductCode": "Zipper"},
        {"Architecture": "x64", "InstallerType": "nullsoft", "InstallerUrl": "https://example.org/z-x64.exe",
         "InstallerSha256": "B" * 64, "ProductCode": "Zipper"},
        {"Architecture": "x64", "InstallerType": "wix", "InstallerUrl": "https://example.org/z-x64.msi",
         "InstallerSha256": SHA.upper(), "ProductCode": "{11111111-2222-3333-4444-555555555555}"},
        {"Architecture": "arm64", "InstallerType": "wix", "InstallerUrl": "https://example.org/z-arm.msi",
         "InstallerSha256": "C" * 64},
    ],
}


def make_index(path: Path) -> Path:
    """winget's V2 index schema, cut down to the tables we read."""
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE packages (rowid INTEGER PRIMARY KEY, id TEXT NOT NULL, name TEXT NOT NULL, moniker TEXT,
                               latest_version TEXT NOT NULL, arp_min_version TEXT, arp_max_version TEXT, hash BLOB);
        CREATE TABLE productcodes2 (productcode TEXT NOT NULL, package INT64 NOT NULL, PRIMARY KEY (productcode, package));
        INSERT INTO packages (rowid, id, name, latest_version) VALUES
            (1, 'Example.Zipper', 'Zipper', '2.1'), (2, 'Example.Player', 'Media Player', '3.0'),
            (3, 'Other.Player', 'Player Pro', '1.0');
        INSERT INTO productcodes2 VALUES ('zipper', 1), ('{11111111-2222-3333-4444-555555555555}', 1),
            ('media player', 2), ('media player', 3);
    """)
    conn.commit()
    conn.close()
    return path


# --- winget --------------------------------------------------------------------------------


def test_manifest_url_splits_the_id_like_winget_pkgs() -> None:
    assert winget.manifest_url("7zip.7zip", "26.06", "https://m") == "https://m/7/7zip/7zip/26.06/7zip.7zip.installer.yaml"
    assert winget.manifest_url("Notepad++.Notepad++", "8.9", "https://m") == \
        "https://m/n/Notepad%2B%2B/Notepad%2B%2B/8.9/Notepad%2B%2B.Notepad%2B%2B.installer.yaml"
    with pytest.raises(winget.WingetError):
        winget.manifest_url("../etc", "1", "https://m")


def test_choose_installer_prefers_x64_msi_and_keeps_its_product_code() -> None:
    i = winget.choose_installer(MANIFEST)
    assert (i.type, i.args, i.architecture, i.sha256) == ("msi", "", "x64", SHA)
    assert i.detect == "{11111111-2222-3333-4444-555555555555}"


def test_an_app_picked_from_a_pc_keeps_that_pcs_kind_of_install() -> None:
    i = winget.choose_installer(MANIFEST, same_key="ZIPPER")
    assert (i.type, i.args, i.architecture, i.detect) == ("exe", "/S", "x64", "Zipper")
    assert winget.choose_installer(MANIFEST, same_key="Unknown").type == "msi"


def test_choose_installer_silent_switches_by_type() -> None:
    def only(**fields):
        return winget.choose_installer({"Installers": [{"Architecture": "x64", "InstallerUrl": "https://e/x",
                                                        "InstallerSha256": "d" * 64, **fields}]})

    assert only(InstallerType="nullsoft").args == "/S"
    assert only(InstallerType="inno").args == "/SP- /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /ALLUSERS"
    assert only(InstallerType="exe", InstallerSwitches={"Silent": "--silent", "Custom": "--no-update"}).args == \
        "--silent --no-update"
    assert only(InstallerType="wix", InstallerSwitches={"Custom": "ALLUSERS=1"}).args == "ALLUSERS=1"
    assert only(InstallerType="inno", InstallerSwitches={"Custom": "/allusers /TASKS=desktopicon"}).args == \
        "/SP- /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /ALLUSERS /TASKS=desktopicon"
    with pytest.raises(winget.WingetError, match="exe with no known silent switch"):
        only(InstallerType="exe")
    with pytest.raises(winget.WingetError, match="for one user"):
        only(InstallerType="nullsoft", Scope="user")
    with pytest.raises(winget.WingetError, match="msstore"):
        only(InstallerType="msstore")


def test_choose_installer_inherits_root_fields() -> None:
    i = winget.choose_installer({"InstallerType": "inno", "ProductCode": "Thing_is1",
                                 "Installers": [{"Architecture": "x86", "InstallerUrl": "https://e/x",
                                                 "InstallerSha256": "e" * 64}]})
    assert (i.type, i.detect, i.architecture) == ("exe", "Thing_is1", "x86")


def test_choose_installer_merges_root_and_installer_switches() -> None:
    # Shaped like winget's Autodesk.Fusion manifest: "--quiet" at the root, the all-users switch
    # on the machine installer only.
    i = winget.choose_installer({
        "InstallerType": "exe", "InstallerSwitches": {"Silent": "--quiet", "SilentWithProgress": "--quiet"},
        "Installers": [
            {"Architecture": "x64", "Scope": "machine", "InstallerSwitches": {"Custom": "--globalinstall"},
             "InstallerUrl": "https://e/x", "InstallerSha256": "e" * 64},
            {"Architecture": "x64", "Scope": "user", "InstallerUrl": "https://e/x", "InstallerSha256": "e" * 64},
        ]})
    assert (i.type, i.args) == ("exe", "--quiet --globalinstall")


def test_index_lookups(tmp_path: Path) -> None:
    index = winget.Index(make_index(tmp_path / "index.db"))
    assert index.by_id("example.zipper") == winget.Package("Example.Zipper", "Zipper", "2.1")
    assert [p.id for p in index.by_product_code("ZIPPER")] == ["Example.Zipper"]
    assert [p.id for p in index.by_product_code("Media Player")] == ["Example.Player", "Other.Player"]
    assert [p.id for p in index.search("player")] == ["Other.Player", "Example.Player"]  # shorter names first
    assert index.search("100%") == []


def test_refresh_index_extracts_the_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_bytes = make_index(tmp_path / "src.db").read_bytes()

    def fake_download(url: str, dest: Path, max_bytes: int) -> str:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("Public/index.db", db_bytes)
        dest.write_bytes(buf.getvalue())
        return ""

    monkeypatch.setattr(winget, "_download", fake_download)
    path = winget.refresh_index(tmp_path / "apps")
    assert winget.Index(path).by_id("Example.Zipper") is not None


def test_download_installer_checks_the_hash(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_download(url: str, dest: Path, max_bytes: int) -> str:
        data = INSTALLER if url.endswith("good") else b"tampered"
        dest.write_bytes(data)
        return hashlib.sha256(data).hexdigest()

    monkeypatch.setattr(winget, "_download", fake_download)
    good = winget.Installer("https://e/good", SHA, "msi", "", None, "x64", "wix")
    assert winget.download_installer(good, tmp_path).read_bytes() == INSTALLER
    with pytest.raises(winget.WingetError, match="doesn't match"):
        winget.download_installer(dataclasses.replace(good, url="https://e/bad", sha256="f" * 64), tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == [SHA]


# --- Check-ins -------------------------------------------------------------------------------


def app_entry(**fields) -> App:
    return App(**{"id": "Example.Zipper", "name": "Zipper", "version": "2.1", "sha256": SHA, "type": "msi",
                  "args": "", "detect": "{11111111-2222-3333-4444-555555555555}",
                  "source_url": "https://example.org/z-x64.msi", "added_at": "2025-12-06T05:46:40Z", **fields})


def test_checkin_stores_the_installed_list_only_when_sent(client: TestClient, db: Database) -> None:
    apps = [{"key": "Zipper", "name": "Zipper", "version": "2.0", "publisher": "Example"},
            {"key": "x" * 300, "name": "Long"}, {"name": "no key"}, "junk"]
    assert checkin(client, report(apps=apps)).status_code == 200
    stored = db.installed()["LAB1-PC07"]
    assert stored[1] == InstalledApp("Zipper", "Zipper", "2.0", "Example")
    assert stored[0].key == "x" * 256 and len(stored) == 2

    assert checkin(client, report()).status_code == 200  # no "apps": keep the last list
    assert len(db.installed()["LAB1-PC07"]) == 2
    assert checkin(client, report(apps=[])).status_code == 200
    assert db.installed() == {}
    assert checkin(client, report(apps=[{}] * 2001)).status_code == 400


def test_catalog_goes_into_the_config_and_installers_behind_kerberos(settings, db, auth, tmp_path) -> None:
    apps_dir = tmp_path / "apps"
    apps_dir.mkdir()
    (apps_dir / SHA).write_bytes(INSTALLER)
    client = TestClient(create_app(dataclasses.replace(settings, apps_dir=apps_dir), db, auth, now=lambda: T0))

    first = checkin(client, report()).json()["config"]
    assert "apps" not in first
    db.put_app(app_entry())
    config = checkin(client, report(configVersion=first["version"])).json()["config"]
    assert config["apps"] == [{"id": "Example.Zipper", "name": "Zipper", "version": "2.1", "sha256": SHA,
                               "type": "msi", "args": "", "detect": "{11111111-2222-3333-4444-555555555555}"}]

    url = f"/api/agent/apps/{SHA}"
    assert client.get(url).status_code == 401
    assert client.get(url, headers={"Authorization": f"Negotiate 25-1409@{REALM}"}).status_code == 403
    r = client.get(url, headers={"Authorization": f"Negotiate {PC}"})
    assert (r.status_code, r.content) == (200, INSTALLER)
    # Only files of the catalog, by hash
    for other in ("f" * 64, "..%2Fpcs.sqlite3", SHA.upper()):
        assert client.get(f"/api/agent/apps/{other}", headers={"Authorization": f"Negotiate {PC}"}).status_code == 404


def test_an_app_without_a_key_learns_it_from_a_pcs_list(client: TestClient, db: Database) -> None:
    db.put_app(app_entry(id="Example.Editor", name="Example Code Editor", detect=None))
    db.put_app(app_entry(id="Example.Tool", name="Tool", detect=None, sha256="d" * 64))
    apps = [{"key": "{EDIT}_is1", "name": "Example Code Editor 1.151.1 (x64)"},
            {"key": "{EDIT-INSIDERS}_is1", "name": "Example Code Editor Insiders"},
            {"key": "Tool-A", "name": "Tool"}, {"key": "Tool-B", "name": "Tool (x86)"}]
    config = checkin(client, report(apps=apps)).json()["config"]
    detect = {a["id"]: a.get("detect") for a in config["apps"]}
    assert detect == {"Example.Editor": "{EDIT}_is1", "Example.Tool": None}  # two Tools: no guess
    assert {a.id: a.detect for a in db.apps()} == {"Example.Editor": "{EDIT}_is1", "Example.Tool": None}
    # A learned key stays, whatever PCs report later.
    checkin(client, report(apps=[{"key": "{OTHER}", "name": "Example Code Editor"}]))
    assert next(a for a in db.apps() if a.id == "Example.Editor").detect == "{EDIT}_is1"


def test_plain_names() -> None:
    from mlab_pcs.catalog import plain_name
    assert plain_name("7-Zip 26.06 (x64)") == plain_name("7-Zip") == "7-zip"
    assert plain_name("Notepad++ (64-bit x64)") == "notepad++"
    assert plain_name("Mozilla Firefox v148.0.2 x64") == "mozilla firefox"
    assert plain_name("Microsoft Visual Studio Code Insiders") != plain_name("Microsoft Visual Studio Code")


def test_version_1_database_is_upgraded(tmp_path: Path) -> None:
    path = tmp_path / "old.sqlite3"
    Database(path)
    conn = sqlite3.connect(path)
    conn.execute("DROP TABLE app")
    conn.execute("DROP TABLE pc_app")
    conn.execute("ALTER TABLE pc DROP COLUMN role")
    conn.execute("DROP TABLE activity")
    conn.execute("DROP TABLE activity_lookup")
    conn.execute("DROP TABLE account_change")
    conn.execute("DROP TABLE pc_admin")          # schema 20 (ADR 0034)
    conn.execute("DROP TABLE wallpaper_use")     # schema 21 (ADR 0035)
    conn.execute("DROP TABLE wallpaper")
    conn.execute("DROP TABLE pin")               # schema 22 (ADR 0037)
    conn.execute("DROP TABLE remote_command")
    for table in ("setting", "room_teacher", "web_session", "device", "passkey", "change", "program", "message"):
        conn.execute(f"DROP TABLE {table}")
    conn.execute("ALTER TABLE room DROP COLUMN veyon_key")
    before_updates(conn)
    conn.execute("UPDATE meta SET value = '1'")
    conn.commit()
    conn.close()

    db = Database(path)
    db.put_app(app_entry())
    assert [a.id for a in db.apps()] == ["Example.Zipper"]
    db.set_role("LAB1-PC01", "teacher")
    assert db.pc("LAB1-PC01").role == "teacher"
    assert db.activity() == []
    assert sqlite3.connect(path).execute("SELECT value FROM meta").fetchone() == (str(SCHEMA_VERSION),)


# --- CLI -------------------------------------------------------------------------------------


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for key in list(__import__("os").environ):
        if key.startswith("MLAB_PCS_"):
            monkeypatch.delenv(key)
    apps_dir = tmp_path / "apps"
    apps_dir.mkdir()
    make_index(apps_dir / winget.INDEX_FILE)
    monkeypatch.setattr(winget, "fetch_manifest", lambda package_id, version: {**MANIFEST, "PackageVersion": version})
    # Every download "matches" its manifest hash, so whichever installer is chosen gets cached.
    hashes = {i["InstallerUrl"]: i["InstallerSha256"].lower() for i in MANIFEST["Installers"]}
    monkeypatch.setattr(winget, "_download", lambda url, dest, max_bytes: (dest.write_bytes(INSTALLER), hashes[url])[1])
    path = tmp_path / ".env"
    path.write_text(f"MLAB_PCS_DB={tmp_path / 'pcs.sqlite3'}\nMLAB_PCS_REALM={REALM}\n"
                    f"MLAB_PCS_APPS_DIR={apps_dir}\n")
    return path


def run(env: Path, *args: str) -> int:
    return main(["--env", str(env), *args])


def test_pick_an_app_from_a_pc(env: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = Database(tmp_path / "pcs.sqlite3")
    db.record_checkin("LAB1-PC01", PC, T0, "0.5.0", None, None, {}, [], [
        InstalledApp("Zipper", "Zipper 2.0 (x64)", "2.0", "Example"),
        InstalledApp("Media Player", "Media Player", "3.0", None),
        InstalledApp("{ABC}", "Driver Pack", "1", None)])

    assert run(env, "apps", "installed", "lab1-pc01") == 0
    out = capsys.readouterr().out
    assert "Example.Zipper" in out and "Example.Player, Other.Player" in out

    assert run(env, "apps", "add", "driver", "--from", "LAB1-PC01") == 1
    assert "isn't in winget's catalog" in capsys.readouterr().err
    assert run(env, "apps", "add", "media player", "--from", "LAB1-PC01") == 1
    assert "several winget packages" in capsys.readouterr().err

    assert run(env, "apps", "add", "zipper", "--from", "LAB1-PC01") == 0
    assert "SHA-256 matches" in capsys.readouterr().out
    # The PC has the nullsoft install (key "Zipper"), so that's the one every PC gets.
    assert [(a.id, a.version, a.type, a.detect) for a in db.apps()] == [("Example.Zipper", "2.1", "exe", "Zipper")]

    assert run(env, "apps") == 0
    assert "Example.Zipper" in capsys.readouterr().out

    assert run(env, "apps", "add", "Example.Zipper") == 0  # by ID: the MSI, replacing the entry
    assert [(a.type, a.sha256) for a in db.apps()] == [("msi", SHA)]
    assert (tmp_path / "apps" / SHA).read_bytes() == INSTALLER

    assert run(env, "apps", "remove", "example.zipper") == 0
    assert db.apps() == [] and not (tmp_path / "apps" / SHA).exists()


def test_add_by_id_and_search(env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(env, "apps", "add", "Example.Nope") == 1
    assert run(env, "apps", "add", "Example.Zipper", "--version", "2.0") == 0
    capsys.readouterr()
    assert run(env, "apps", "search", "zip") == 0
    assert "Example.Zipper" in capsys.readouterr().out
    assert run(env, "apps", "remove", "Nope") == 1


def test_a_failed_migration_leaves_nothing_behind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from mlab_pcs import db as dbmodule

    path = tmp_path / "pcs.sqlite3"
    Database(path)
    conn = sqlite3.connect(path)
    conn.execute("DROP TABLE setting")
    conn.execute("DROP TABLE room_teacher")
    conn.execute("DROP TABLE web_session")
    conn.execute("DROP TABLE device")
    conn.execute("DROP TABLE passkey")
    conn.execute("DROP TABLE change")
    conn.execute("ALTER TABLE room DROP COLUMN veyon_key")
    conn.execute("DROP TABLE program")
    conn.execute("DROP TABLE message")
    conn.execute("DROP TABLE account_change")
    conn.execute("DROP TABLE pc_admin")          # schema 20 (ADR 0034)
    conn.execute("DROP TABLE wallpaper_use")     # schema 21 (ADR 0035)
    conn.execute("DROP TABLE wallpaper")
    conn.execute("DROP TABLE pin")               # schema 22 (ADR 0037)
    conn.execute("DROP TABLE remote_command")
    before_updates(conn)
    conn.execute("UPDATE meta SET value = '4'")
    conn.commit()
    conn.close()

    monkeypatch.setitem(dbmodule._MIGRATIONS, 4, "CREATE TABLE setting (key TEXT); CREATE TABLE broken (")
    with pytest.raises(sqlite3.OperationalError):
        Database(path)
    tables = {row[0] for row in sqlite3.connect(path).execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "setting" not in tables
    monkeypatch.undo()
    Database(path)  # the fixed migration then runs cleanly
    assert sqlite3.connect(path).execute("SELECT value FROM meta").fetchone() == (str(SCHEMA_VERSION),)
