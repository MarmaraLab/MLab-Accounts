"""Settings from environment variables; every one is documented in apps/lab-pcs/server/.env.example.

The checks mirror the agent's (MLab.Agent.Core/ConfigRules.cs): the server refuses to start with
a config that agents would reject, rather than every PC silently keeping its old one.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from mlab_pcs import veyonkeys

MAX_WALLPAPER = 20 * 1024 * 1024


def _json_object_problem(path: Path) -> str | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        return "is not a readable file"
    except ValueError:
        return "is not valid JSON"
    return None if isinstance(value, dict) else "must hold a JSON object"


def wallpaper_problem(path: Path) -> str | None:
    """Why the wallpaper file can't be sent to PCs, or None. Windows' wallpaper policy takes JPEG."""
    if not path.is_file():
        return "is not a file"
    if path.stat().st_size > MAX_WALLPAPER:
        return f"is larger than {MAX_WALLPAPER // (1024 * 1024)} MiB"
    with path.open("rb") as f:
        if f.read(3) != b"\xff\xd8\xff":
            return "is not a JPEG image"
    return None


class ConfigError(Exception):
    pass


def load_env_file(path: Path) -> None:
    """Minimal KEY=VALUE reader for a .env file. Values already in the environment win."""
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        if "\0" in value or not key.strip().isidentifier():
            raise ConfigError(f"{path}, line {number}: invalid setting for {key.strip()!r}")
        os.environ.setdefault(key.strip(), value)


_ACCOUNT = re.compile(r'^[^"/\\\[\]:;|=,+*?<>@\s][^"/\\\[\]:;|=,+*?<>@]{0,19}$')
_PREFIX = re.compile(r"^[A-Za-z0-9\-_.!]{0,16}$")
_PASSPHRASE = re.compile(r"^[\x20-\x7e]{8,63}$")
_HEX_KEY = re.compile(r"^[0-9A-Fa-f]{64}$")
# An absolute local Windows path, matching the agent's check.
UPDATE_MODES = {"auto": "üç hafta sonra otomatik", "approve": "onay bekler"}  # for the change log
_HOURS = re.compile(r"^([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d$")
_LANGUAGE = re.compile(r"^[a-z]{2,3}-[A-Z]{2}$")  # the agent checks the same
# Installers the server hands out by itself (ADR 0014), named as published, with the version in the name.
VEYON_INSTALLER = re.compile(r"^veyon-(\d+\.\d+\.\d+(?:\.\d+)?)-win64-setup\.exe$")
AGENT = re.compile(r"^mlab-agent-(\d{1,5}\.\d{1,5}\.\d{1,5})\.exe$")
TEACHER_APP = re.compile(r"^mlab-teacher-(\d+\.\d+\.\d+)\.exe$")
_LOCAL_PATH = re.compile(r'^[A-Za-z]:\\(?:[^\\/:*?"<>|\x00-\x1f]+(?:\\[^\\/:*?"<>|\x00-\x1f]+)*\\?)?$')
_ROOM = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")


def valid_ssid(ssid: str) -> bool:
    """1-32 bytes, and nothing that could break out of a quoted netsh argument."""
    return (bool(ssid) and len(ssid.encode("utf-8")) <= 32
            and not any(c == '"' or unicodedata.category(c) == "Cc" for c in ssid))


# A Windows group name, optionally DOMAIN\group: no characters Windows refuses in one, and nothing that
# could leave its quotes on the agent's veyon-cli command line.
_GROUP_NAME = re.compile(r'^[^"\x00-\x1f/\[\]:;|=,+*?<>]{1,256}(?<!\\)$')


def valid_room(name: str) -> bool:
    return bool(_ROOM.match(name))


@dataclass(frozen=True)
class Offline:
    account: str = "ogrenci"
    prefix: str = "Lab"
    step: int = 600
    digits: int = 6
    enter_after: int = 120
    leave_after: int = 30


@dataclass(frozen=True)
class Wifi:
    ssid: str
    security: str = "wpa2-psk"
    key: str | None = None
    hidden: bool = False
    allowed: tuple[str, ...] = ()
    lock: bool = True


# The activity log's parts (ADR 0008) and the entries each one records.
ACTIVITY_KINDS = {
    "sessions": ("sign-in", "sign-out"),
    "apps": ("app-open", "app-close"),
    "web": ("web",),
}


# The change log's details are shown in the dashboard, which is in Turkish.
_PART_NAMES = {"sessions": "oturumlar", "apps": "uygulamalar", "web": "siteler"}
ROLE_NAMES = {"lab": "lab bilgisayarı", "general": "genel bilgisayar", "teacher": "öğretmen bilgisayarı"}


def activity_text(parts: tuple[str, ...] | list[str]) -> str:
    """How a switch of the activity log reads in the change log."""
    return ", ".join(_PART_NAMES.get(p, p) for p in parts) or "kapalı"


def activity_kinds(parts: tuple[str, ...] | list[str]) -> set[str]:
    """The entries kept for these parts of the activity log."""
    return {kind for part in parts if part in ACTIVITY_KINDS for kind in ACTIVITY_KINDS[part]}


_GROUP = re.compile(r'^[^"/\\\[\]:;|=,+*?<>@]{1,64}$')


INSIDE, EVERYWHERE = "inside", "everywhere"   # where an app lets students in (ADR 0038)


@dataclass(frozen=True)
class ConnectedApp:
    """Another app on this server, behind this server's sign-in (ADR 0028)."""
    id: str
    title: str        # in the dashboard's menu
    url: str          # its address inside the school
    public_url: str   # and from outside; empty: none
    icon: str = ""    # a Lucide icon's name, for the start page (ADR 0037); empty: the title's first letter
    students: str = ""   # inside, everywhere, or empty: staff only


def connected_apps(text: str) -> tuple[ConnectedApp, ...]:
    """MLAB_PCS_CONNECTED: `id|title|inside address|public address|icon|students`, with ; between apps."""
    apps = []
    for entry in filter(None, (part.strip() for part in text.split(";"))):
        fields = [f.strip() for f in entry.split("|")] + ["", "", "", "", ""]
        apps.append(ConnectedApp(fields[0], fields[1], fields[2].rstrip("/"), fields[3].rstrip("/"), fields[4], fields[5]))
    return tuple(apps)


@dataclass(frozen=True)
class Settings:
    db_path: Path = Path("data/pcs.sqlite3")
    listen_host: str = "0.0.0.0"
    listen_port: int = 8443
    tls_cert: str = ""
    tls_key: str = ""
    keytab: str = ""
    realm: str = ""
    checkin_seconds: int = 30
    offline: Offline = Offline()
    wifi: Wifi | None = None
    wipe_enabled: bool = True
    wipe_keep: tuple[str, ...] = ()
    wipe_shared: bool = True
    recovery_off: bool = True
    wipe_keep_paths: tuple[str, ...] = ()
    veyon_config: str = ""
    veyon_keys_dir: str = ""
    veyon_master_config: str = ""
    veyon_key_group: str = ""
    wallpaper: str = ""
    language: str = ""
    updates: bool = False                    # Windows updates wait for a release (ADR 0018)
    update_hours: str = "17:00-07:00"        # when a PC may be restarted for one, local time
    veyon_installer: str = ""
    teacher_app: str = ""
    agent: str = ""   # the agent PCs update themselves to (ADR 0017)
    apps_dir: Path = Path("data/apps")
    remote: bool = False                     # commands to PCs and temporary SSH (ADR 0032)
    openssh: str = ""                        # Microsoft's OpenSSH-Win64.zip, for the SSH part
    keep_awake: bool = True                  # a plugged-in PC doesn't go to sleep by itself
    issuer: str = "MLab"
    event_days: int = 90
    # The activity log's parts the dashboard may turn on (ADR 0009). Which are on is in the database.
    activity_allowed: tuple[str, ...] = tuple(ACTIVITY_KINDS)
    activity_days: int = 14
    # The dashboard (ADR 0009): who may sign in, and how the server reads their groups.
    admin_groups: tuple[str, ...] = ()
    teacher_groups: tuple[str, ...] = ()
    account_admin_groups: tuple[str, ...] = ()   # ADR 0010
    students_ou: str = "OU=Students,OU=MLab"      # where the registry puts students' accounts (ADR 0038)
    general_group: str = "MLab General PC Users"  # the students who may use general PCs (ADR 0029)
    service_account: str = "mlab-pcs-svc"
    ldap_url: str = ""
    ldap_ca_file: str = ""
    ldap_tls_name: str = ""
    dashboard_dir: str = ""
    # The registry's web service, which the Accounts section is passed on to (ADR 0010).
    registry_url: str = ""
    registry_token: str = ""
    # Password sign-in through Authelia's OIDC, for devices without a Windows sign-in (ADR 0012).
    dashboard_url: str = ""
    oidc_issuer: str = ""
    oidc_client_id: str = "mlab-dashboard"
    oidc_client_secret: str = ""
    oidc_ca_file: str = ""
    oidc_mfa: str = "off"
    keep_days: int = 30          # how long a device stays signed in without being used, if its user asked for that (ADR 0039)
    oidc_notice_file: str = ""
    # The same dashboard from outside the school (ADR 0022): its public address, and Authelia's.
    public_url: str = ""
    public_issuer: str = ""
    connected: tuple[ConnectedApp, ...] = ()   # other apps behind this server's sign-in (ADR 0028)
    home_url: str = ""   # the start page's public address (ADR 0037); empty: there's no start page
    public: bool = False         # these are for a public address (public_side)
    oidc_via: str = ""   # set by public_side(): where this server reaches that Authelia itself
    # Files admins share from the dashboard (ADR 0025): the folder, the public address of links that need no
    # sign-in, and how much all files may take.
    files_dir: str = ""
    files_url: str = ""
    files_max_gb: int = 20
    # Screens in the dashboard, through Veyon's WebAPI (ADR 0013): its address, and the key it signs in with to
    # PCs without a room key of their own (teacher PCs, PCs in no room).
    veyon_webapi: str = ""
    veyon_key_name: str = "teacher"
    veyon_private_key: str = ""

    @classmethod
    def from_env(cls) -> Settings:
        e = os.environ.get
        host, _, port = e("MLAB_PCS_LISTEN", "0.0.0.0:8443").strip().rpartition(":")
        ssid = e("MLAB_PCS_WIFI_SSID", "").strip()
        wifi = None
        if ssid:
            key = e("MLAB_PCS_WIFI_KEY", "")
            wifi = Wifi(
                ssid=ssid,
                security=e("MLAB_PCS_WIFI_SECURITY", "wpa2-psk").strip(),
                key=key or None,
                hidden=_bool("MLAB_PCS_WIFI_HIDDEN", False),
                allowed=_list("MLAB_PCS_WIFI_ALLOWED"),
                lock=_bool("MLAB_PCS_WIFI_LOCK", True),
            )
        return cls(
            db_path=Path(e("MLAB_PCS_DB", "data/pcs.sqlite3")),
            listen_host=host or "0.0.0.0",
            listen_port=_int_value("MLAB_PCS_LISTEN", port),
            tls_cert=e("MLAB_PCS_TLS_CERT", "").strip(),
            tls_key=e("MLAB_PCS_TLS_KEY", "").strip(),
            keytab=e("MLAB_PCS_KEYTAB", "").strip(),
            realm=e("MLAB_PCS_REALM", "").strip().upper(),
            checkin_seconds=_int("MLAB_PCS_CHECKIN_SECONDS", 30),
            offline=Offline(
                account=e("MLAB_PCS_OFFLINE_ACCOUNT", "ogrenci").strip(),
                prefix=e("MLAB_PCS_OFFLINE_PREFIX", "Lab").strip(),
                step=_int("MLAB_PCS_OFFLINE_STEP", 600),
                digits=_int("MLAB_PCS_OFFLINE_DIGITS", 6),
                enter_after=_int("MLAB_PCS_OFFLINE_ENTER_AFTER", 120),
                leave_after=_int("MLAB_PCS_OFFLINE_LEAVE_AFTER", 30),
            ),
            wifi=wifi,
            wipe_enabled=_bool("MLAB_PCS_WIPE", True),
            wipe_keep=_list("MLAB_PCS_WIPE_KEEP"),
            wipe_shared=_bool("MLAB_PCS_WIPE_SHARED", True),
            wipe_keep_paths=_list("MLAB_PCS_WIPE_KEEP_PATHS"),
            recovery_off=_bool("MLAB_PCS_RECOVERY_OFF", True),
            veyon_config=e("MLAB_PCS_VEYON_CONFIG", "").strip(),
            veyon_keys_dir=e("MLAB_PCS_VEYON_KEYS_DIR", "").strip(),
            veyon_master_config=e("MLAB_PCS_VEYON_MASTER_CONFIG", "").strip(),
            veyon_key_group=e("MLAB_PCS_VEYON_KEY_GROUP", "").strip(),
            wallpaper=e("MLAB_PCS_WALLPAPER", "").strip(),
            language=e("MLAB_PCS_LANGUAGE", "").strip(),
            updates=_bool("MLAB_PCS_UPDATES", False),
            update_hours=e("MLAB_PCS_UPDATE_HOURS", "").strip() or "17:00-07:00",
            veyon_installer=e("MLAB_PCS_VEYON_INSTALLER", "").strip(),
            teacher_app=e("MLAB_PCS_TEACHER_APP", "").strip(),
            agent=e("MLAB_PCS_AGENT", "").strip(),
            apps_dir=Path(e("MLAB_PCS_APPS_DIR", "data/apps").strip() or "data/apps"),
            remote=_bool("MLAB_PCS_REMOTE", False),
            openssh=e("MLAB_PCS_OPENSSH", "").strip(),
            keep_awake=_bool("MLAB_PCS_KEEP_AWAKE", True),
            issuer=e("MLAB_PCS_ISSUER", "MLab").strip() or "MLab",
            event_days=_int("MLAB_PCS_EVENT_DAYS", 90),
            activity_allowed=_parts("MLAB_PCS_ACTIVITY_ALLOWED"),
            activity_days=_int("MLAB_PCS_ACTIVITY_DAYS", 14),
            admin_groups=_list("MLAB_PCS_ADMINS"),
            teacher_groups=_list("MLAB_PCS_TEACHERS"),
            account_admin_groups=_list("MLAB_PCS_ACCOUNT_ADMINS"),
            students_ou=e("MLAB_PCS_STUDENTS_OU", "").strip() or "OU=Students,OU=MLab",
            general_group=e("MLAB_PCS_GENERAL_GROUP", "").strip() or "MLab General PC Users",
            service_account=e("MLAB_PCS_SERVICE_ACCOUNT", "mlab-pcs-svc").strip(),
            ldap_url=e("MLAB_PCS_LDAP_URL", "").strip(),
            ldap_ca_file=e("MLAB_PCS_LDAP_CA_FILE", "").strip(),
            ldap_tls_name=e("MLAB_PCS_LDAP_TLS_NAME", "").strip(),
            dashboard_dir=e("MLAB_PCS_DASHBOARD", "").strip(),
            registry_url=e("MLAB_PCS_REGISTRY_URL", "").strip().rstrip("/"),
            registry_token=e("MLAB_PCS_REGISTRY_TOKEN", ""),
            dashboard_url=e("MLAB_PCS_DASHBOARD_URL", "").strip().rstrip("/"),
            oidc_issuer=e("MLAB_PCS_OIDC_ISSUER", "").strip().rstrip("/"),
            oidc_client_id=e("MLAB_PCS_OIDC_CLIENT_ID", "mlab-dashboard").strip() or "mlab-dashboard",
            oidc_client_secret=e("MLAB_PCS_OIDC_CLIENT_SECRET", ""),
            oidc_ca_file=e("MLAB_PCS_OIDC_CA_FILE", "").strip(),
            oidc_mfa=e("MLAB_PCS_OIDC_MFA", "off").strip().lower() or "off",
            keep_days=int(e("MLAB_PCS_KEEP_DAYS", "").strip() or 30),
            oidc_notice_file=e("MLAB_PCS_OIDC_NOTICE_FILE", "").strip(),
            public_url=e("MLAB_PCS_PUBLIC_URL", "").strip().rstrip("/").lower(),
            public_issuer=e("MLAB_PCS_PUBLIC_OIDC_ISSUER", "").strip().rstrip("/"),
            home_url=e("MLAB_PCS_HOME_URL", "").strip().rstrip("/").lower(),
            connected=connected_apps(e("MLAB_PCS_CONNECTED", "")),
            files_dir=e("MLAB_PCS_FILES_DIR", "").strip(),
            files_url=e("MLAB_PCS_FILES_URL", "").strip().rstrip("/").lower(),
            files_max_gb=_int("MLAB_PCS_FILES_MAX_GB", 20),
            veyon_webapi=e("MLAB_PCS_VEYON_WEBAPI", "").strip().rstrip("/"),
            veyon_key_name=e("MLAB_PCS_VEYON_KEY_NAME", "teacher").strip() or "teacher",
            veyon_private_key=e("MLAB_PCS_VEYON_PRIVATE_KEY", "").strip(),
        )

    def activity_on(self, stored: tuple[str, ...]) -> tuple[str, ...]:
        """The activity log's parts that are on: those switched on, if MLAB_PCS_ACTIVITY_ALLOWED allows them."""
        return tuple(part for part in ACTIVITY_KINDS if part in stored and part in self.activity_allowed)

    def is_online(self, last_seen: str | None, now: datetime) -> bool | None:
        """Whether a PC last seen at `last_seen` (as stored) is online: it missed at most two check-ins.
        None if it never checked in."""
        if not last_seen:
            return None
        seen = datetime.strptime(last_seen, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        return (now - seen).total_seconds() <= 3 * self.checkin_seconds + 15

    @property
    def dashboard_on(self) -> bool:
        """Whether anyone can sign in to the dashboard: some group is named."""
        return bool(self.admin_groups or self.teacher_groups or self.account_admin_groups)

    @property
    def password_on(self) -> bool:
        """Whether devices without a Windows sign-in can sign in with a password (ADR 0012)."""
        return bool(self.oidc_issuer)

    def public_side(self) -> Settings:
        """These settings as they apply to someone at the public address (ADR 0022): Authelia's
        public address, and a client of its own there."""
        return replace(self, dashboard_url=self.public_url, oidc_issuer=self.public_issuer, oidc_via=self.oidc_issuer, public=True,
                       oidc_client_id=f"{self.oidc_client_id}-public")

    def home_side(self) -> Settings:
        """These settings as they apply to someone at the start page's address (ADR 0037): a client of its own."""
        return replace(self.public_side(), dashboard_url=self.home_url, oidc_client_id=f"{self.oidc_client_id}-home")

    def app_side(self, app: ConnectedApp, public: bool) -> Settings:
        """These settings as they apply to someone at a connected app's address: a client of its own in Authelia."""
        side = self.public_side() if public else self
        return replace(side, dashboard_url=app.public_url if public else app.url,
                       oidc_client_id=f"mlab-app-{app.id}{'-public' if public else ''}")

    def connected_at(self, host: str | None) -> tuple[ConnectedApp, bool] | None:
        """The connected app a request's Host header names, and whether it's its public address."""
        name = (host or "").lower()
        for app in self.connected:
            for url, public in ((app.url, False), (app.public_url, True)):
                if url and name.removesuffix(":443") == url.lower().removeprefix("https://"):
                    return app, public
        return None

    def is_public(self, host: str | None) -> bool:
        """Whether a request's Host header names a public address: the dashboard's, that of the sign-in
        page this server gives to the proxy in front of Authelia (ADR 0024), the shared files' or the start page's."""
        names = {url.lower().removeprefix("https://") for url in (self.public_url, self.public_issuer) if url}
        return (host or "").lower().removesuffix(":443") in names or self.is_files(host) or self.is_home(host)

    def is_home(self, host: str | None) -> bool:
        """Whether a request's Host header names the start page's address (ADR 0037)."""
        name = self.home_url.lower().removeprefix("https://")
        return bool(name) and (host or "").lower().removesuffix(":443") == name

    def is_files(self, host: str | None) -> bool:
        """Whether a request's Host header names the shared files' public address (ADR 0025)."""
        name = self.files_url.lower().removeprefix("https://")
        return bool(name) and (host or "").lower().removesuffix(":443") == name

    def needs_second_factor(self, admin: bool) -> bool:
        """Whether a password sign-in must have used a second factor, whatever the user chose (ADR 0026): `admin`
        is a PC admin or an account admin."""
        return self.oidc_mfa == "everyone" or (self.oidc_mfa == "admins" and admin)

    @property
    def second_factor_on(self) -> bool:
        """Whether staff can turn their own second factor on and off in the dashboard (ADR 0026)."""
        return bool(self.oidc_issuer and self.oidc_notice_file)

    @property
    def screens_on(self) -> bool:
        """Whether the dashboard can show PCs' screens, through Veyon's WebAPI."""
        return bool(self.veyon_webapi)

    @property
    def accounts_on(self) -> bool:
        """Whether the dashboard's Accounts section is set up (ADR 0010)."""
        return bool(self.registry_url)

    def base_dn(self) -> str:
        return ",".join(f"DC={label}" for label in self.realm.lower().split("."))

    def problems(self) -> list[str]:
        """Everything an agent would reject, plus settings the server itself can't use."""
        errors: list[str] = []
        if not 10 <= self.checkin_seconds <= 3600:
            errors.append("MLAB_PCS_CHECKIN_SECONDS must be 10-3600")
        o = self.offline
        if not _ACCOUNT.match(o.account):
            errors.append("MLAB_PCS_OFFLINE_ACCOUNT is not a valid local account name")
        if not _PREFIX.match(o.prefix):
            errors.append("MLAB_PCS_OFFLINE_PREFIX must be 0-16 letters, digits or -_.!")
        if not 60 <= o.step <= 86400:
            errors.append("MLAB_PCS_OFFLINE_STEP must be 60-86400")
        if not 6 <= o.digits <= 8:
            errors.append("MLAB_PCS_OFFLINE_DIGITS must be 6-8")
        for name, value in (("ENTER_AFTER", o.enter_after), ("LEAVE_AFTER", o.leave_after)):
            if not 0 <= value <= 3600:
                errors.append(f"MLAB_PCS_OFFLINE_{name} must be 0-3600")
        if (w := self.wifi) is not None:
            if not valid_ssid(w.ssid):
                errors.append("MLAB_PCS_WIFI_SSID is not a valid network name")
            if any(not valid_ssid(s) for s in w.allowed):
                errors.append("MLAB_PCS_WIFI_ALLOWED has an invalid network name")
            if w.allowed and w.ssid not in w.allowed:
                errors.append("MLAB_PCS_WIFI_ALLOWED must include MLAB_PCS_WIFI_SSID")
            if w.security == "open":
                if w.key:
                    errors.append("MLAB_PCS_WIFI_KEY must be empty for an open network")
            elif w.security == "wpa2-psk":
                if not w.key or not (_PASSPHRASE.match(w.key) or _HEX_KEY.match(w.key)):
                    errors.append("MLAB_PCS_WIFI_KEY must be 8-63 printable ASCII characters or 64 hex digits")
            else:
                errors.append("MLAB_PCS_WIFI_SECURITY must be wpa2-psk or open")
        if any(not k.strip() for k in self.wipe_keep):
            errors.append("MLAB_PCS_WIPE_KEEP has an empty entry")
        if any(not _LOCAL_PATH.match(p) for p in self.wipe_keep_paths):
            errors.append(r"MLAB_PCS_WIPE_KEEP_PATHS must hold absolute paths such as C:\Folder")
        if self.veyon_config and not Path(self.veyon_config).is_file():
            errors.append("MLAB_PCS_VEYON_CONFIG is not a file")
        if self.veyon_keys_dir and not Path(self.veyon_keys_dir).is_dir():
            errors.append("MLAB_PCS_VEYON_KEYS_DIR is not a directory")
        if self.veyon_master_config:
            if not self.veyon_config:
                errors.append("MLAB_PCS_VEYON_MASTER_CONFIG needs MLAB_PCS_VEYON_CONFIG")
            elif (problem := _json_object_problem(Path(self.veyon_master_config))):
                errors.append(f"MLAB_PCS_VEYON_MASTER_CONFIG {problem}")
        if self.veyon_key_group:
            if not self.veyon_config:
                errors.append("MLAB_PCS_VEYON_KEY_GROUP needs MLAB_PCS_VEYON_CONFIG")
            elif not _GROUP_NAME.match(self.veyon_key_group):
                errors.append("MLAB_PCS_VEYON_KEY_GROUP must be one group name, such as MLab Teachers")
        if self.veyon_keys_dir and Path(self.veyon_keys_dir).is_dir():
            for path in Path(self.veyon_keys_dir).glob("*.pem"):
                if path.stem.startswith(veyonkeys.PREFIX):
                    errors.append(f"MLAB_PCS_VEYON_KEYS_DIR: {path.name} would clash with a room's key "
                                  f"(names starting with {veyonkeys.PREFIX} are the rooms')")
        if self.wallpaper and (problem := wallpaper_problem(Path(self.wallpaper))):
            errors.append(f"MLAB_PCS_WALLPAPER {problem}")
        if not _HOURS.match(self.update_hours):
            errors.append("MLAB_PCS_UPDATE_HOURS must be two times such as 17:00-07:00")
        if self.language and not _LANGUAGE.match(self.language):
            errors.append("MLAB_PCS_LANGUAGE must be a language tag such as tr-TR")
        for name, path, pattern, example in (
                ("MLAB_PCS_VEYON_INSTALLER", self.veyon_installer, VEYON_INSTALLER, "veyon-4.11.7.0-win64-setup.exe"),
                ("MLAB_PCS_TEACHER_APP", self.teacher_app, TEACHER_APP, "mlab-teacher-0.1.0.exe"),
                ("MLAB_PCS_AGENT", self.agent, AGENT, "mlab-agent-0.10.0.exe")):
            if not path:
                continue
            if not Path(path).is_file():
                errors.append(f"{name} is not a file")
            elif not pattern.match(Path(path).name):
                errors.append(f"{name} must keep its published name, such as {example}: the version is read from it")
        if self.openssh and not Path(self.openssh).is_file():
            errors.append("MLAB_PCS_OPENSSH is not a file")
        if self.event_days < 1:
            errors.append("MLAB_PCS_EVENT_DAYS must be at least 1")
        if unknown := [part for part in self.activity_allowed if part not in ACTIVITY_KINDS]:
            errors.append(f"MLAB_PCS_ACTIVITY_ALLOWED: unknown {', '.join(unknown)} "
                          f"(use {', '.join(ACTIVITY_KINDS)}, or none)")
        if not 1 <= self.activity_days <= 90:
            errors.append("MLAB_PCS_ACTIVITY_DAYS must be 1-90")
        return errors

    def require_valid(self) -> None:
        if errors := self.problems():
            raise ConfigError("; ".join(errors) + " (see apps/lab-pcs/server/.env.example)")

    def require_server(self) -> None:
        """Check the settings `serve` needs on top of a valid agent config."""
        self.require_valid()
        missing = [name for name, value in (
            ("MLAB_PCS_KEYTAB", self.keytab), ("MLAB_PCS_REALM", self.realm),
            ("MLAB_PCS_TLS_CERT", self.tls_cert), ("MLAB_PCS_TLS_KEY", self.tls_key)) if not value]
        if missing:
            raise ConfigError("missing settings: " + ", ".join(missing) + " (see apps/lab-pcs/server/.env.example)")
        for name, value in (("MLAB_PCS_KEYTAB", self.keytab), ("MLAB_PCS_TLS_CERT", self.tls_cert),
                            ("MLAB_PCS_TLS_KEY", self.tls_key)):
            if not Path(value).is_file():
                raise ConfigError(f"{name}: no such file: {value}")
        if errors := self.dashboard_problems():
            raise ConfigError("; ".join(errors) + " (see apps/lab-pcs/server/.env.example)")

    def dashboard_problems(self) -> list[str]:
        errors: list[str] = []
        if not _GROUP.match(self.general_group):
            errors.append("MLAB_PCS_GENERAL_GROUP must be one group name")
        if not re.fullmatch(r"OU=[^,=]+(,OU=[^,=]+)*", self.students_ou, re.I):
            errors.append("MLAB_PCS_STUDENTS_OU must be the students' OU without the domain, such as OU=Students,OU=MLab")
        if any(not _GROUP.match(g) for g in (*self.admin_groups, *self.teacher_groups, *self.account_admin_groups)):
            errors.append("MLAB_PCS_ADMINS, MLAB_PCS_TEACHERS and MLAB_PCS_ACCOUNT_ADMINS hold AD group names, "
                          "separated by commas")
        if self.registry_url:
            if not re.fullmatch(r"http://(127\.0\.0\.1|localhost|\[::1\]):[0-9]{1,5}", self.registry_url):
                errors.append("MLAB_PCS_REGISTRY_URL must be the registry service on this machine, "
                              "such as http://127.0.0.1:8450")
            if len(self.registry_token) < 32:
                errors.append("MLAB_PCS_REGISTRY_TOKEN must be at least 32 characters, the same as the "
                              "registry's MLAB_REGISTRY_TOKEN")
        if self.dashboard_on:
            if not self.ldap_url.startswith("ldaps://"):
                errors.append("MLAB_PCS_LDAP_URL must be an ldaps:// address of a domain controller")
            if not _ACCOUNT.match(self.service_account):
                errors.append("MLAB_PCS_SERVICE_ACCOUNT must be the server's AD account name")
            if self.ldap_ca_file and not Path(self.ldap_ca_file).is_file():
                errors.append(f"MLAB_PCS_LDAP_CA_FILE: no such file: {self.ldap_ca_file}")
        if self.oidc_issuer:
            if not re.fullmatch(r"https://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/[A-Za-z0-9._~/-]*)?", self.oidc_issuer):
                errors.append("MLAB_PCS_OIDC_ISSUER must be Authelia's https:// address")
            if not re.fullmatch(r"https://[A-Za-z0-9.-]+(:[0-9]{1,5})?", self.dashboard_url):
                errors.append("MLAB_PCS_DASHBOARD_URL must be the https:// address people open the dashboard at, "
                              "such as https://pcs.ad.example.org:8443 (password sign-in returns there)")
            if not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", self.oidc_client_id):
                errors.append("MLAB_PCS_OIDC_CLIENT_ID must be the client's ID in Authelia")
            if len(self.oidc_client_secret) < 32:
                errors.append("MLAB_PCS_OIDC_CLIENT_SECRET must be at least 32 characters, the secret whose "
                              "hash is in Authelia's client settings")
            if self.oidc_ca_file and not Path(self.oidc_ca_file).is_file():
                errors.append(f"MLAB_PCS_OIDC_CA_FILE: no such file: {self.oidc_ca_file}")
            if self.oidc_mfa not in ("admins", "everyone", "off"):
                errors.append("MLAB_PCS_OIDC_MFA must be admins, everyone or off")
            if not 0 <= self.keep_days <= 90:
                errors.append("MLAB_PCS_KEEP_DAYS must be 0-90 (0: nobody stays signed in)")
            if not self.dashboard_on:
                errors.append("MLAB_PCS_OIDC_ISSUER needs the dashboard's groups (MLAB_PCS_ADMINS, ...)")
        if self.public_url or self.public_issuer:
            for name, value in (("MLAB_PCS_PUBLIC_URL", self.public_url), ("MLAB_PCS_PUBLIC_OIDC_ISSUER", self.public_issuer)):
                if not re.fullmatch(r"https://[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+", value):
                    errors.append(f"{name} must be a public https:// address without a port, such as https://panel.example.org "
                                  "(set both or neither)")
            if not self.oidc_issuer:
                errors.append("MLAB_PCS_PUBLIC_URL needs password sign-in (MLAB_PCS_OIDC_ISSUER)")
            if self.public_url == self.dashboard_url.lower():
                errors.append("MLAB_PCS_PUBLIC_URL must differ from MLAB_PCS_DASHBOARD_URL")
        if self.home_url:
            if not re.fullmatch(r"https://[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+", self.home_url):
                errors.append("MLAB_PCS_HOME_URL must be a public https:// address without a port, such as https://example.org")
            if not self.public_url:
                errors.append("MLAB_PCS_HOME_URL needs the dashboard's public address (MLAB_PCS_PUBLIC_URL)")
            if self.home_url in {u.lower() for u in (self.dashboard_url, self.oidc_issuer, self.public_url, self.public_issuer, self.files_url)}:
                errors.append("MLAB_PCS_HOME_URL must be an address of its own")
        if self.connected:
            if not self.oidc_issuer:
                errors.append("MLAB_PCS_CONNECTED needs password sign-in (MLAB_PCS_OIDC_ISSUER)")
            ours = {u.lower() for u in (self.dashboard_url, self.oidc_issuer, self.public_url, self.public_issuer, self.files_url,
                                       self.home_url) if u}
            urls = [u.lower() for app in self.connected for u in (app.url, app.public_url) if u]
            if len(set(urls)) != len(urls) or ours & set(urls) or len({a.id for a in self.connected}) != len(self.connected):
                errors.append("MLAB_PCS_CONNECTED: every app needs a name and addresses of its own")
            for app in self.connected:
                if not (re.fullmatch(r"[a-z0-9][a-z0-9-]{0,30}", app.id) and app.id not in ("panel", "files")
                        and re.fullmatch(r"[a-z0-9-]{0,40}", app.icon) and 0 < len(app.title) <= 40
                        and app.students in ("", INSIDE, EVERYWHERE)
                        and re.fullmatch(r"https://[A-Za-z0-9.-]+(:[0-9]{1,5})?", app.url)
                        and (not app.public_url or re.fullmatch(r"https://[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+", app.public_url))):
                    errors.append(f"MLAB_PCS_CONNECTED: {app.id!r} must be id|title|https://inside:port|https://public|icon|students "
                                  "(the last three may be empty; students: inside or everywhere)")
                if app.public_url and not self.public_url:
                    errors.append(f"MLAB_PCS_CONNECTED: {app.id}'s public address needs MLAB_PCS_PUBLIC_URL")
        if self.files_url:
            if not re.fullmatch(r"https://[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+", self.files_url):
                errors.append("MLAB_PCS_FILES_URL must be a public https:// address without a port, such as https://files.example.org")
            # An address of its own keeps files apart from the dashboard's and the sign-in page's cookies.
            if self.files_url in (self.public_url, self.public_issuer.lower()):
                errors.append("MLAB_PCS_FILES_URL must be an address of its own")
            if not self.files_dir:
                errors.append("MLAB_PCS_FILES_URL needs MLAB_PCS_FILES_DIR")
        if self.files_dir and self.files_max_gb < 1:
            errors.append("MLAB_PCS_FILES_MAX_GB must be at least 1")
        if self.veyon_webapi:
            # A private key travels in every sign-in to a PC, so plain HTTP only on this machine.
            m = re.fullmatch(r"(https?)://(\[[0-9a-fA-F:]+\]|[A-Za-z0-9.-]+)(:[0-9]{1,5})?", self.veyon_webapi)
            if not m:
                errors.append("MLAB_PCS_VEYON_WEBAPI must be the WebAPI's address, such as http://127.0.0.1:11080")
            elif m.group(1) == "http" and m.group(2) not in ("127.0.0.1", "localhost", "[::1]"):
                errors.append("MLAB_PCS_VEYON_WEBAPI must be https:// unless it's on this machine")
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", self.veyon_key_name):
                errors.append("MLAB_PCS_VEYON_KEY_NAME must be the Veyon key's name, such as teacher")
            # Lab PCs in a room are reached with the room's own key, which they get only with
            # MLAB_PCS_VEYON_CONFIG; the configured key is for every other PC.
            if self.veyon_private_key and not Path(self.veyon_private_key).is_file():
                errors.append("MLAB_PCS_VEYON_PRIVATE_KEY must be the Veyon key's private PEM file")
            elif not self.veyon_private_key and not self.veyon_config:
                errors.append("MLAB_PCS_VEYON_WEBAPI needs MLAB_PCS_VEYON_CONFIG (rooms' own keys) or "
                              "MLAB_PCS_VEYON_PRIVATE_KEY")
            if not self.dashboard_on:
                errors.append("MLAB_PCS_VEYON_WEBAPI needs the dashboard's groups (MLAB_PCS_ADMINS, ...)")
        if self.dashboard_dir and not (Path(self.dashboard_dir) / "index.html").is_file():
            errors.append(f"MLAB_PCS_DASHBOARD has no index.html (build it: cd apps/dashboard && "
                          f"npm ci && npm run build): {self.dashboard_dir}")
        return errors


def _parts(name: str) -> tuple[str, ...]:
    """A list of activity log parts: all of them when unset, none for `none`."""
    if name not in os.environ:
        return tuple(ACTIVITY_KINDS)
    parts = [part.lower() for part in _list(name)]
    return () if parts in ([], ["none"]) else tuple(dict.fromkeys(parts))


def _int(name: str, default: int) -> int:
    return _int_value(name, os.environ.get(name, str(default)))


def _int_value(name: str, raw: str) -> int:
    try:
        return int(raw.strip())
    except ValueError:
        raise ConfigError(f"{name} must be a number, not {raw!r}") from None


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise ConfigError(f"{name} must be true or false, not {raw!r}")


def _list(name: str) -> tuple[str, ...]:
    return tuple(item.strip() for item in os.environ.get(name, "").split(",") if item.strip())
