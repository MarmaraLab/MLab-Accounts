"""Settings from environment variables; every one is documented in registry/.env.example."""

from __future__ import annotations

import os
import shlex
from dataclasses import dataclass
from pathlib import Path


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


@dataclass(frozen=True)
class Config:
    realm: str
    ldap_url: str
    ldap_ca_file: str
    ldap_tls_name: str
    bind_user: str
    bind_password: str
    base_ou: str
    home_share: str
    home_drive: str
    homes_path: str
    homes_exec: tuple[str, ...]
    quota_default: str
    quota_staff: str
    teachers_group: str
    admins_group: str
    account_admins_group: str
    general_pcs_group: str
    listen: str
    token: str
    directory_token: str
    db_path: Path
    slips_dir: Path
    school_name: str
    web_url: str

    @classmethod
    def from_env(cls) -> Config:
        e = os.environ.get
        quota = e("MLAB_QUOTA_DEFAULT", "1g").strip()
        staff_quota = e("MLAB_QUOTA_STAFF", "5g").strip()
        return cls(
            realm=e("MLAB_REALM", "").strip().lower(),
            ldap_url=e("MLAB_LDAP_URL", "").strip(),
            ldap_ca_file=e("MLAB_LDAP_CA_FILE", "").strip(),
            ldap_tls_name=e("MLAB_LDAP_TLS_NAME", "").strip(),
            bind_user=e("MLAB_BIND_USER", "").strip(),
            bind_password=e("MLAB_BIND_PASSWORD", ""),
            base_ou=e("MLAB_BASE_OU", "OU=MLab").strip(),
            home_share=e("MLAB_HOME_SHARE", "").strip().rstrip("\\"),
            home_drive=e("MLAB_HOME_DRIVE", "H:").strip(),
            homes_path=e("MLAB_HOMES_PATH", "/srv/users").strip().rstrip("/"),
            homes_exec=tuple(shlex.split(e("MLAB_HOMES_EXEC", ""))),
            quota_default="" if quota.lower() in ("", "none", "off") else quota,
            quota_staff="" if staff_quota.lower() in ("", "none", "off") else staff_quota,
            teachers_group=e("MLAB_TEACHERS_GROUP", "MLab Teachers").strip(),
            admins_group=e("MLAB_ADMINS_GROUP", "MLab PC Admins").strip(),
            account_admins_group=e("MLAB_ACCOUNT_ADMINS_GROUP", "MLab Account Admins").strip(),
            general_pcs_group=e("MLAB_GENERAL_PCS_GROUP", "MLab General PC Users").strip(),
            listen=e("MLAB_REGISTRY_LISTEN", "127.0.0.1:8450").strip(),
            token=e("MLAB_REGISTRY_TOKEN", ""),
            directory_token=e("MLAB_DIRECTORY_TOKEN", "").strip(),
            db_path=Path(e("MLAB_DB", "data/registry.sqlite3")),
            slips_dir=Path(e("MLAB_SLIPS_DIR", "data/slips")),
            school_name=e("MLAB_SCHOOL_NAME", "").strip(),
            web_url=e("MLAB_WEB_URL", "").strip(),
        )

    def require_directory(self) -> None:
        """Check the settings needed to change AD and home folders."""
        missing = [name for name, value in (
            ("MLAB_REALM", self.realm), ("MLAB_LDAP_URL", self.ldap_url),
            ("MLAB_BIND_USER", self.bind_user), ("MLAB_BIND_PASSWORD", self.bind_password),
            ("MLAB_HOME_SHARE", self.home_share)) if not value]
        if missing:
            raise ConfigError("missing settings: " + ", ".join(missing) + " (see registry/.env.example)")
        if not self.ldap_url.lower().startswith("ldaps://"):
            raise ConfigError("MLAB_LDAP_URL must be ldaps:// (passwords are sent to AD)")

    def require_homes(self) -> None:
        """Check the settings needed to make home folders (`samba-tool ntacl set` names the share)."""
        if not self.home_share:
            raise ConfigError("missing settings: MLAB_HOME_SHARE (see registry/.env.example)")

    def require_server(self) -> None:
        """Check the settings `mlab-registry serve` needs, on top of require_directory."""
        self.require_directory()
        if len(self.token) < 32:
            raise ConfigError("MLAB_REGISTRY_TOKEN must be at least 32 characters "
                              "(the same value as the PC server's MLAB_PCS_REGISTRY_TOKEN)")
        if self.directory_token and (len(self.directory_token) < 32 or self.directory_token == self.token):
            raise ConfigError("MLAB_DIRECTORY_TOKEN must be at least 32 characters and not MLAB_REGISTRY_TOKEN: "
                              "it's given to apps, which may only read the list of people")
        host, _, port = self.listen.rpartition(":")
        if host.strip("[]") not in ("127.0.0.1", "::1", "localhost") or not port.isdigit():
            raise ConfigError("MLAB_REGISTRY_LISTEN must be a loopback address and port, "
                              "such as 127.0.0.1:8450: only the PC server talks to the registry")
        for name, group in (("MLAB_TEACHERS_GROUP", self.teachers_group), ("MLAB_ADMINS_GROUP", self.admins_group),
                            ("MLAB_ACCOUNT_ADMINS_GROUP", self.account_admins_group),
                            ("MLAB_GENERAL_PCS_GROUP", self.general_pcs_group)):
            if not group or any(ch in group for ch in "*()\\\0"):
                raise ConfigError(f"{name}: give a group name")

    @property
    def listen_host(self) -> str:
        return self.listen.rpartition(":")[0].strip("[]")

    @property
    def listen_port(self) -> int:
        return int(self.listen.rpartition(":")[2])

    @property
    def domain_dn(self) -> str:
        return ",".join(f"DC={part}" for part in self.realm.split("."))

    @property
    def base_dn(self) -> str:
        return f"{self.base_ou},{self.domain_dn}"

    @property
    def students_dn(self) -> str:
        return f"OU=Students,{self.base_dn}"

    @property
    def classes_dn(self) -> str:
        return f"OU=Classes,{self.base_dn}"

    @property
    def staff_dn(self) -> str:
        return f"OU=Staff,{self.base_dn}"

    @property
    def share_name(self) -> str:
        """`\\\\dc1.example\\users` -> `users`."""
        return self.home_share.rsplit("\\", 1)[-1]
