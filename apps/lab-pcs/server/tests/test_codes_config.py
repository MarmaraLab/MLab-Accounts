from __future__ import annotations

import base64
from dataclasses import replace
from urllib.parse import parse_qs, unquote, urlparse

import pytest

from mlab_pcs import agentconfig, codes
from mlab_pcs.config import ConfigError, Offline, Settings, Wifi
from mlab_pcs.db import Room

SECRET = "JBSWY3DPEHPK3PXP"  # 80 bits: fine for vectors, too short for a real room

pytestmark = pytest.mark.filterwarnings("ignore:Loaded a 80-bit OTP secret")


# Shared with the agent's tests (MLab.Agent.Tests/OfflineTests.cs): both sides must agree.
@pytest.mark.parametrize("unix, expected", [
    (1765000000, "Lab791072"), (1765000599, "Lab543398"), (1765000800, "Lab969798")])
def test_codes_match_the_agent(unix: int, expected: str) -> None:
    assert codes.current(SECRET, 600, 6, "Lab", at=unix)[0] == expected


def test_seconds_left() -> None:
    assert codes.current(SECRET, 600, 6, "Lab", at=1199)[1] == 1
    assert codes.current(SECRET, 600, 6, "Lab", at=1200)[1] == 600


def test_new_secrets_are_160_bits() -> None:
    secret = codes.new_secret()
    assert len(base64.b32decode(secret)) == 20
    assert secret != codes.new_secret()


def test_provisioning_uri_carries_the_long_period() -> None:
    uri = urlparse(codes.provisioning_uri(SECRET, "lab-1", "MLab", 600, 6, "Lab"))
    query = parse_qs(uri.query)
    assert uri.scheme == "otpauth" and uri.netloc == "totp"
    assert unquote(uri.path) == "/MLab:lab-1 (Lab+kod)"
    assert query["secret"] == [SECRET] and query["period"] == ["600"] and query["issuer"] == ["MLab"]


# --- settings ----------------------------------------------------------------------------------

def test_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MLAB_PCS_LISTEN", "127.0.0.1:9443")
    monkeypatch.setenv("MLAB_PCS_REALM", "ad.mlab.test")
    monkeypatch.setenv("MLAB_PCS_WIFI_SSID", "Okul")
    monkeypatch.setenv("MLAB_PCS_WIFI_KEY", "synthetic-pass-123")
    monkeypatch.setenv("MLAB_PCS_WIFI_ALLOWED", "Okul, Okul-5G")
    monkeypatch.setenv("MLAB_PCS_WIFI_LOCK", "no")
    monkeypatch.setenv("MLAB_PCS_WIPE_KEEP", r"MLAB\Administrator, MLAB\yonetici")
    monkeypatch.setenv("MLAB_PCS_WIPE_SHARED", "off")
    monkeypatch.setenv("MLAB_PCS_RECOVERY_OFF", "false")
    monkeypatch.setenv("MLAB_PCS_WIPE_KEEP_PATHS", r"C:\ProgramData\Vendor, D:\Projects")
    s = Settings.from_env()
    assert not s.recovery_off
    assert (s.listen_host, s.listen_port, s.realm) == ("127.0.0.1", 9443, "AD.MLAB.TEST")
    assert s.wifi == Wifi(ssid="Okul", key="synthetic-pass-123", allowed=("Okul", "Okul-5G"), lock=False)
    assert s.wipe_keep == (r"MLAB\Administrator", r"MLAB\yonetici")
    assert (s.wipe_shared, s.wipe_keep_paths) == (False, (r"C:\ProgramData\Vendor", r"D:\Projects"))
    assert s.problems() == []


def test_no_ssid_means_no_wifi_section(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MLAB_PCS_WIFI_SSID", raising=False)
    assert Settings.from_env().wifi is None


def test_bad_numbers_and_booleans_are_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MLAB_PCS_OFFLINE_STEP", "ten")
    with pytest.raises(ConfigError):
        Settings.from_env()
    monkeypatch.setenv("MLAB_PCS_OFFLINE_STEP", "600")
    monkeypatch.setenv("MLAB_PCS_WIPE", "maybe")
    with pytest.raises(ConfigError):
        Settings.from_env()


@pytest.mark.parametrize("change", [
    {"wifi": Wifi(ssid='Okul"; netsh', key="synthetic-pass-123")},
    {"wifi": Wifi(ssid="ğ" * 17, key="synthetic-pass-123")},
    {"wifi": Wifi(ssid="Okul", key="short")},
    {"wifi": Wifi(ssid="Okul", key="synthetic-pass-123", allowed=("Baska",))},
    {"wifi": Wifi(ssid="Okul", security="wep", key="synthetic-pass-123")},
    {"offline": Offline(account="bad/name")},
    {"offline": Offline(prefix="La b")},
    {"offline": Offline(step=30)},
    {"checkin_seconds": 5},
    {"wipe_keep_paths": ("ProgramData",)},
    {"wipe_keep_paths": (r"\\server\share",)},
])
def test_rejects_what_agents_would_reject(settings: Settings, change: dict) -> None:
    assert replace(settings, **change).problems()


def test_serve_needs_its_files(settings: Settings) -> None:
    with pytest.raises(ConfigError, match="MLAB_PCS_KEYTAB"):
        settings.require_server()


# --- agent config ------------------------------------------------------------------------------

def test_config_for_a_pc_in_a_room(settings: Settings) -> None:
    cfg = agentconfig.build(settings, Room("lab-1", SECRET, "2026-12-13T10:00:00Z", None))
    assert cfg["offline"] == {"account": "ogrenci", "prefix": "Lab", "secret": SECRET, "stepSeconds": 600,
                              "digits": 6, "enterAfterSeconds": 120, "leaveAfterSeconds": 30, "room": "lab-1"}
    assert cfg["wifi"] == {"ssid": "Okul", "security": "wpa2-psk", "key": "synthetic-pass-123", "hidden": False,
                           "allowed": [], "lock": True}
    assert cfg["wipe"] == {"enabled": True, "keep": [r"MLAB\yonetici"], "shared": True, "keepPaths": []}
    assert cfg["checkInSeconds"] == 30 and len(cfg["version"]) == 16


def test_pcs_in_no_room_get_no_offline_unlock(settings: Settings) -> None:
    assert "offline" not in agentconfig.build(settings, None)


def test_version_is_stable_and_follows_the_secret(settings: Settings) -> None:
    room = Room("lab-1", SECRET, "", None)
    v1 = agentconfig.build(settings, room)["version"]
    assert agentconfig.build(settings, room)["version"] == v1
    assert agentconfig.build(settings, replace(room, secret=codes.new_secret()))["version"] != v1


def test_redacted_hides_secrets(settings: Settings) -> None:
    text = repr(agentconfig.redacted(agentconfig.build(settings, Room("lab-1", SECRET, "", None))))
    assert SECRET not in text and "synthetic-pass-123" not in text


def test_veyon_config_and_keys(settings: Settings, tmp_path) -> None:
    (tmp_path / "veyon.json").write_text('{"Core": {}}')
    keys = tmp_path / "keys"
    keys.mkdir()
    (keys / "teacher.pem").write_text("-----BEGIN PUBLIC KEY-----\nsynthetic\n-----END PUBLIC KEY-----\n")
    s = replace(settings, veyon_config=str(tmp_path / "veyon.json"), veyon_keys_dir=str(keys))
    veyon = agentconfig.build(s, None)["veyon"]
    assert veyon["config"] == '{"Core": {}}'
    assert list(veyon["publicKeys"]) == ["teacher"]
    assert len(veyon["version"]) == 16


def test_open_network_has_no_key(settings: Settings) -> None:
    cfg = agentconfig.build(replace(settings, wifi=Wifi(ssid="Misafir", security="open")), None)
    assert "key" not in cfg["wifi"]


def test_language_goes_to_every_pc_and_must_be_a_tag(settings: Settings) -> None:
    assert "language" not in agentconfig.build(settings, None)
    s = replace(settings, language="tr-TR")
    assert s.problems() == []
    assert agentconfig.build(s, None)["language"] == "tr-TR"
    assert agentconfig.build(s, None, role="teacher")["language"] == "tr-TR"
    for bad in ("turkish", "tr", "tr-TR'; calc", "TR-tr"):
        assert any("MLAB_PCS_LANGUAGE" in p for p in replace(settings, language=bad).problems()), bad


def test_wallpaper_must_be_a_jpeg_file(settings: Settings, tmp_path) -> None:
    good, png, big = tmp_path / "a.jpg", tmp_path / "b.png", tmp_path / "c.jpg"
    good.write_bytes(b"\xff\xd8\xff\xe0 synthetic")
    png.write_bytes(b"\x89PNG\r\n\x1a\n synthetic")
    with big.open("wb") as f:
        f.write(b"\xff\xd8\xff")
        f.truncate(20 * 1024 * 1024 + 1)
    assert replace(settings, wallpaper=str(good)).problems() == []
    for path, problem in ((tmp_path / "missing.jpg", "is not a file"), (png, "is not a JPEG"), (big, "larger than 20 MiB")):
        assert any(problem in p for p in replace(settings, wallpaper=str(path)).problems()), path
