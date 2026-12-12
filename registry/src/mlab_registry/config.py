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
    db_path: Path
    slips_dir: Path
    school_name: str
    web_url: str

    @classmethod
    def from_env(cls) -> Config:
        e = os.environ.get
        quota = e("MLAB_QUOTA_DEFAULT", "1g").strip()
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
    def share_name(self) -> str:
        """`\\\\dc1.example\\users` -> `users`."""
        return self.home_share.rsplit("\\", 1)[-1]
