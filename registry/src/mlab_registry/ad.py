"""Samba AD over LDAPS, with the server certificate verified (ADR 0002 / 0004)."""

from __future__ import annotations

import contextlib
import ssl
import struct
import uuid
from dataclasses import dataclass

from ldap3 import BASE, LEVEL, MODIFY_ADD, MODIFY_DELETE, MODIFY_REPLACE, NONE, SIMPLE, SUBTREE, Connection, Server, Tls
from ldap3.core.exceptions import LDAPEntryAlreadyExistsResult, LDAPNoSuchObjectResult
from ldap3.utils.conv import escape_filter_chars
from ldap3.utils.dn import escape_rdn

from mlab_registry.classes import group_name
from mlab_registry.config import Config

UAC_NORMAL_ACCOUNT = 0x200
UAC_ACCOUNTDISABLE = 0x2
GLOBAL_SECURITY_GROUP = -2147483646
IN_CHAIN = "1.2.840.113556.1.4.1941"  # LDAP_MATCHING_RULE_IN_CHAIN: members of a group, nested ones included
STUDENT_CLASSES = ["top", "person", "organizationalPerson", "user"]


def sid_to_str(raw: bytes) -> str:
    count = raw[1]
    authority = int.from_bytes(raw[2:8], "big")
    subs = struct.unpack(f"<{count}I", raw[8:8 + 4 * count])
    return "S-" + "-".join(map(str, (raw[0], authority, *subs)))


def _password(value: str) -> bytes:
    return f'"{value}"'.encode("utf-16-le")


@dataclass(frozen=True)
class StaffAccount:
    dn: str
    username: str
    given: str
    surname: str
    role: str | None    # admin, teacher, or None: in neither group
    accounts: bool      # an account admin
    active: bool


class Directory:
    def __init__(self, cfg: Config):
        cfg.require_directory()
        self.cfg = cfg
        tls = Tls(validate=ssl.CERT_REQUIRED, ca_certs_file=cfg.ldap_ca_file or None,
                  valid_names=[cfg.ldap_tls_name] if cfg.ldap_tls_name else None)
        server = Server(cfg.ldap_url, use_ssl=True, tls=tls, get_info=NONE, connect_timeout=10)
        self.conn = Connection(server, user=cfg.bind_user, password=cfg.bind_password,
                               authentication=SIMPLE, auto_bind=True, raise_exceptions=True,
                               receive_timeout=60)

    def close(self) -> None:
        self.conn.unbind()

    # Helpers ----------------------------------------------------------------------------

    def user_dn(self, username: str) -> str:
        return f"CN={escape_rdn(username)},{self.cfg.students_dn}"

    def account_dn(self, username: str) -> str:
        """A student's or a staff member's DN: staff usernames have a dot (ADR 0010), students' don't."""
        ou = self.cfg.staff_dn if "." in username else self.cfg.students_dn
        return f"CN={escape_rdn(username)},{ou}"

    def _exists(self, dn: str) -> bool:
        try:
            return self.conn.search(dn, "(objectClass=*)", BASE, attributes=["1.1"])
        except LDAPNoSuchObjectResult:
            return False

    def _replace(self, dn: str, **attrs) -> None:
        self.conn.modify(dn, {k: [(MODIFY_REPLACE, v if isinstance(v, list) else [v])]
                              for k, v in attrs.items()})

    @staticmethod
    def _first(entry: dict, attr: str) -> str:
        return entry["raw_attributes"][attr][0].decode("utf-8")

    def _ids(self, dn: str) -> tuple[str, str]:
        self.conn.search(dn, "(objectClass=*)", BASE, attributes=["objectGUID", "objectSid"])
        raw = self.conn.response[0]["raw_attributes"]
        return str(uuid.UUID(bytes_le=raw["objectGUID"][0])), sid_to_str(raw["objectSid"][0])

    # Structure --------------------------------------------------------------------------

    def ensure_structure(self) -> None:
        for dn in (self.cfg.base_dn, self.cfg.students_dn, self.cfg.classes_dn, self.cfg.staff_dn):
            if not self._exists(dn):
                self.conn.add(dn, ["top", "organizationalUnit"])

    def ensure_group(self, klass: str) -> str:
        name = group_name(klass)
        dn = f"CN={escape_rdn(name)},{self.cfg.classes_dn}"
        if not self._exists(dn):
            self.conn.add(dn, ["top", "group"], {"sAMAccountName": name,
                                                  "groupType": GLOBAL_SECURITY_GROUP,
                                                  "description": f"Sınıf {klass}"})
        return dn

    def class_groups(self) -> dict[str, str]:
        """Registry-managed class groups: sAMAccountName -> DN."""
        self.conn.search(self.cfg.classes_dn, "(&(objectClass=group)(sAMAccountName=class-*))",
                         LEVEL, attributes=["sAMAccountName"])
        return {self._first(e, "sAMAccountName"): e["dn"] for e in self.conn.response
                if e.get("type") == "searchResEntry"}

    def set_group_members(self, group_dn: str, member_dns: list[str]) -> None:
        self._replace(group_dn, member=sorted(member_dns))

    # Students ---------------------------------------------------------------------------

    def create_student(self, username: str, number: str, given: str, surname: str, klass: str,
                       password: str) -> tuple[str, str]:
        """Create (or, after an interrupted run, take over) the account. Returns (GUID, SID)."""
        dn = self.user_dn(username)
        attrs = {
            "sAMAccountName": username,
            "userPrincipalName": f"{username}@{self.cfg.realm}",
            "givenName": given,
            "sn": surname,
            "displayName": f"{given} {surname}",
            "employeeID": number,
            "department": klass,
            "homeDirectory": f"{self.cfg.home_share}\\{username}",
            "homeDrive": self.cfg.home_drive,
        }
        try:
            self.conn.add(dn, STUDENT_CLASSES, {**attrs, "unicodePwd": _password(password),
                                                "userAccountControl": UAC_NORMAL_ACCOUNT,
                                                "pwdLastSet": 0})
        except LDAPEntryAlreadyExistsResult:
            self._replace(dn, **attrs)
            self.reset_password(username, password)
            self.set_enabled(username, True)
        return self._ids(dn)

    def rename_student(self, username: str, new: str, number: str) -> None:
        """The same account (SID, groups, password) under another name. Also finishes an interrupted run."""
        try:
            self.conn.modify_dn(self.user_dn(username), f"CN={escape_rdn(new)}")
        except LDAPNoSuchObjectResult:
            if not self._exists(self.user_dn(new)):
                raise
        self._replace(self.user_dn(new), sAMAccountName=new, userPrincipalName=f"{new}@{self.cfg.realm}",
                      employeeID=number, homeDirectory=f"{self.cfg.home_share}\\{new}")

    def delete_student(self, username: str) -> None:
        with contextlib.suppress(LDAPNoSuchObjectResult):  # an interrupted run got this far
            self.conn.delete(self.user_dn(username))

    # Staff (ADR 0010) -------------------------------------------------------------------

    def account_exists(self, username: str) -> bool:
        """Whether any account in the domain has this sAMAccountName, made by us or not."""
        self.conn.search(self.cfg.domain_dn, f"(sAMAccountName={escape_filter_chars(username)})",
                         SUBTREE, attributes=["1.1"])
        return any(e.get("type") == "searchResEntry" for e in self.conn.response)

    def group_dn(self, name: str) -> str:
        """A group by its name (sAMAccountName or CN), anywhere in the domain."""
        value = escape_filter_chars(name)
        self.conn.search(self.cfg.domain_dn, f"(&(objectClass=group)(|(sAMAccountName={value})(cn={value})))",
                         SUBTREE, attributes=["1.1"])
        found = [e["dn"] for e in self.conn.response if e.get("type") == "searchResEntry"]
        if len(found) != 1:
            raise ValueError(f"AD grubu {name!r}: {'bulunamadı' if not found else 'birden fazla'}")
        return found[0]

    def create_staff(self, username: str, given: str, surname: str, password: str) -> tuple[str, str]:
        """Create (or, after an interrupted run, take over) a staff account. Returns (GUID, SID)."""
        dn = self.account_dn(username)
        attrs = {
            "sAMAccountName": username,
            "userPrincipalName": f"{username}@{self.cfg.realm}",
            "givenName": given,
            "sn": surname,
            "displayName": f"{given} {surname}",
            "homeDirectory": f"{self.cfg.home_share}\\{username}",
            "homeDrive": self.cfg.home_drive,
        }
        try:
            self.conn.add(dn, STUDENT_CLASSES, {**attrs, "unicodePwd": _password(password),
                                                "userAccountControl": UAC_NORMAL_ACCOUNT,
                                                "pwdLastSet": 0})
        except LDAPEntryAlreadyExistsResult:
            self._replace(dn, **attrs)
            self.reset_password(username, password)
            self.set_enabled(username, True)
        return self._ids(dn)

    def staff_accounts(self) -> list[StaffAccount]:
        """Everyone in the staff OU, the ones the registry didn't make too. Nested groups count, as at the sign-in."""
        def members(group: str) -> set[str]:
            self.conn.search(self.cfg.staff_dn, f"(&(objectClass=user)(memberOf:{IN_CHAIN}:="
                             f"{escape_filter_chars(self.group_dn(group))}))", LEVEL, attributes=["1.1"])
            return {e["dn"] for e in self.conn.response if e.get("type") == "searchResEntry"}

        admins, teachers, accounts = (members(g) for g in (self.cfg.admins_group, self.cfg.teachers_group,
                                                           self.cfg.account_admins_group))
        self.conn.search(self.cfg.staff_dn, "(&(objectCategory=person)(objectClass=user))", LEVEL,
                         attributes=["sAMAccountName", "givenName", "sn", "userAccountControl"])
        return [StaffAccount(e["dn"], self._first(e, "sAMAccountName"), self._first(e, "givenName"), self._first(e, "sn"),
                             "admin" if e["dn"] in admins else "teacher" if e["dn"] in teachers else None, e["dn"] in accounts,
                             not int(self._first(e, "userAccountControl") or 0) & UAC_ACCOUNTDISABLE)
                for e in self.conn.response if e.get("type") == "searchResEntry"]

    def take_over(self, account: StaffAccount) -> tuple[str, str]:
        """An account made elsewhere, under the name the registry looks for. Returns (GUID, SID)."""
        dn = self.account_dn(account.username)
        if account.dn.casefold() != dn.casefold():
            self.conn.modify_dn(account.dn, f"CN={escape_rdn(account.username)}")
        return self._ids(dn)

    def set_member_of(self, username: str, wanted: list[str], managed: list[str]) -> None:
        """Put the account in the `wanted` groups and take it out of the other `managed` ones."""
        dn = self.account_dn(username)
        for group in managed:
            group_dn = self.group_dn(group)
            self.conn.search(group_dn, f"(member={escape_filter_chars(dn)})", BASE, attributes=["1.1"])
            member = any(e.get("type") == "searchResEntry" for e in self.conn.response)
            if group in wanted and not member:
                self.conn.modify(group_dn, {"member": [(MODIFY_ADD, [dn])]})
            elif group not in wanted and member:
                self.conn.modify(group_dn, {"member": [(MODIFY_DELETE, [dn])]})

    # Students and staff -----------------------------------------------------------------

    def set_class(self, username: str, klass: str) -> None:
        self._replace(self.user_dn(username), department=klass)

    def set_name(self, username: str, given: str, surname: str) -> None:
        self._replace(self.account_dn(username), givenName=given, sn=surname,
                      displayName=f"{given} {surname}")

    def set_enabled(self, username: str, enabled: bool) -> None:
        dn = self.account_dn(username)
        self.conn.search(dn, "(objectClass=user)", BASE, attributes=["userAccountControl"])
        uac = int(self._first(self.conn.response[0], "userAccountControl"))
        uac = uac & ~UAC_ACCOUNTDISABLE if enabled else uac | UAC_ACCOUNTDISABLE
        self._replace(dn, userAccountControl=uac)

    def reset_password(self, username: str, password: str) -> None:
        """New initial password: must be changed at next logon; also clears a lockout."""
        self._replace(self.account_dn(username), unicodePwd=_password(password), pwdLastSet=0,
                      lockoutTime=0)
