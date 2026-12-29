"""Who may use the dashboard (ADR 0009): a user's role from their AD groups.

The server reads the directory over LDAPS as its own account (MLAB_PCS_SERVICE_ACCOUNT), with a
Kerberos ticket from its keytab, so no password is stored. Group membership comes from the
user's tokenGroups, which includes nested groups.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, replace
from typing import Protocol
from urllib.parse import urlparse

from mlab_pcs.config import Settings

log = logging.getLogger(__name__)

ADMIN = "admin"
TEACHER = "teacher"
ACCOUNTS = "accounts"   # account admins (ADR 0010): not a lab PC role, a right of its own

# LDAP_MATCHING_RULE_IN_CHAIN: members of a group, nested ones included.
_IN_CHAIN = "1.2.840.113556.1.4.1941"
_STATE = ["sAMAccountName", "displayName", "pwdLastSet", "userAccountControl"]
_DISABLED = 0x2   # userAccountControl: ACCOUNTDISABLE


@dataclass(frozen=True)
class Person:
    account: str                 # the AD account name (sAMAccountName), without the domain
    name: str                    # the display name, or the account name when there's none
    role: str | None = None      # admin, teacher, or None: no lab PC role
    accounts: bool = False       # an account admin (ADR 0010)
    active: bool = True          # not disabled
    student: bool = False        # an account in the students' OU
    must_change: bool = False    # their password is a temporary one, to be changed at the next sign-in
    password_set: str = ""       # AD's pwdLastSet, to notice another password by; empty: not known

    @property
    def allowed(self) -> bool:
        return self.role is not None or self.accounts


class Directory(Protocol):
    def lookup(self, account: str) -> Person | None:
        """The account, with its role and account rights; None if there's no such user."""

    def states(self, accounts: list[str]) -> dict[str, Person]:
        """Those of these accounts that exist, by name in lower case, without their roles: whether they're active and when
        their password was set. In one go, unlike `lookup`."""

    def staff(self, accounts: bool = False) -> list[Person]:
        """Everyone in the admin and teacher groups; `accounts`: and in the account admins'."""


class DirectoryError(Exception):
    pass


class LdapDirectory:
    def __init__(self, settings: Settings):
        self.s = settings
        self._lock = threading.Lock()  # one ticket fetch at a time into the shared memory cache

    def _connect(self):
        import ssl

        import gssapi
        from ldap3 import KERBEROS, NONE, SASL, Connection, Server, Tls

        s = self.s
        name = gssapi.Name(f"{s.service_account}@{s.realm}", gssapi.NameType.kerberos_principal)
        with self._lock:
            creds = gssapi.Credentials(name=name, usage="initiate",
                                       store={"client_keytab": f"FILE:{s.keytab}", "ccache": "MEMORY:mlab-pcs-ldap"})
        tls = Tls(validate=ssl.CERT_REQUIRED, ca_certs_file=s.ldap_ca_file or None,
                  valid_names=[s.ldap_tls_name] if s.ldap_tls_name else None)
        server = Server(s.ldap_url, use_ssl=True, tls=tls, get_info=NONE, connect_timeout=10)
        host = s.ldap_tls_name or urlparse(s.ldap_url).hostname  # the DC's name, for its ldap/ principal
        conn = Connection(server, authentication=SASL, sasl_mechanism=KERBEROS, sasl_credentials=(host, None, creds),
                          raise_exceptions=True, receive_timeout=30)
        conn.open()
        conn.bind()
        return conn

    def _groups(self, conn) -> dict[str, tuple[frozenset[str], str]]:
        """SID -> (what it grants, DN) for each configured group that exists."""
        from ldap3.protocol.formatters.formatters import format_sid
        from ldap3.utils.conv import escape_filter_chars

        wanted: dict[str, set[str]] = {}
        for grant, groups in ((ADMIN, self.s.admin_groups), (TEACHER, self.s.teacher_groups),
                              (ACCOUNTS, self.s.account_admin_groups)):
            for g in groups:
                wanted.setdefault(g.casefold(), set()).add(grant)
        names = "".join(f"(sAMAccountName={escape_filter_chars(g)})" for g in sorted(wanted))
        conn.search(self.s.base_dn(), f"(&(objectClass=group)(|{names}))",
                    attributes=["sAMAccountName", "objectSid", "distinguishedName"])
        found, seen = {}, set()
        for entry in _entries(conn):
            name = _text(entry, "sAMAccountName").casefold()
            sid = entry.get("raw_attributes", {}).get("objectSid") or []
            if sid and name in wanted:
                found[format_sid(sid[0])] = (frozenset(wanted[name]), entry["dn"])
                seen.add(name)
        if missing := sorted(set(wanted) - seen):
            log.warning("AD groups not found: %s", ", ".join(missing))
        return found

    def lookup(self, account: str) -> Person | None:
        import ldap3
        from ldap3.core.exceptions import LDAPException
        from ldap3.protocol.formatters.formatters import format_sid
        from ldap3.utils.conv import escape_filter_chars

        try:
            conn = self._connect()
            try:
                groups = self._groups(conn)
                conn.search(self.s.base_dn(), f"(&(objectCategory=person)(objectClass=user)"
                            f"(sAMAccountName={escape_filter_chars(account)}))",
                            attributes=_STATE)
                if not (users := _entries(conn)):
                    return None
                user = users[0]
                conn.search(user["dn"], "(objectClass=*)", search_scope=ldap3.BASE, attributes=["tokenGroups"])
                sids = {format_sid(raw) for entry in _entries(conn)
                        for raw in entry.get("raw_attributes", {}).get("tokenGroups", [])}
            finally:
                conn.unbind()
        except (LDAPException, OSError) as e:
            raise DirectoryError(f"can't read the directory: {e}") from e
        grants = set().union(*(groups[sid][0] for sid in sids if sid in groups))
        return replace(self._person(user, account), role=ADMIN if ADMIN in grants else TEACHER if TEACHER in grants else None,
                       accounts=ACCOUNTS in grants)

    def _person(self, user: dict, account: str = "") -> Person:
        """Without roles, which take their groups."""
        return Person(_text(user, "sAMAccountName") or account, _text(user, "displayName") or account,
                      active=not int(_text(user, "userAccountControl") or 0) & _DISABLED,
                      student=in_ou(user["dn"], self.s.students_ou, self.s.base_dn()),
                      must_change=_text(user, "pwdLastSet") == "0", password_set=_text(user, "pwdLastSet"))

    def states(self, accounts: list[str]) -> dict[str, Person]:
        from ldap3.core.exceptions import LDAPException
        from ldap3.utils.conv import escape_filter_chars

        found: dict[str, Person] = {}
        if not accounts:
            return found
        try:
            conn = self._connect()
            try:
                for start in range(0, len(accounts), 100):
                    names = "".join(f"(sAMAccountName={escape_filter_chars(a)})" for a in accounts[start:start + 100])
                    conn.search(self.s.base_dn(), f"(&(objectCategory=person)(objectClass=user)(|{names}))", attributes=_STATE)
                    for user in _entries(conn):
                        person = self._person(user)
                        found[person.account.lower()] = person
            finally:
                conn.unbind()
        except (LDAPException, OSError) as e:
            raise DirectoryError(f"can't read the directory: {e}") from e
        return found

    def staff(self, accounts: bool = False) -> list[Person]:
        from ldap3.core.exceptions import LDAPException
        from ldap3.utils.conv import escape_filter_chars

        people: dict[str, Person] = {}
        try:
            conn = self._connect()
            try:
                # Admins first, so someone in both groups is listed as an admin; account admins last, who may have no role.
                roles = [(ADMIN if ADMIN in grants else TEACHER, dn) for grants, dn in self._groups(conn).values()
                         if grants & {ADMIN, TEACHER}]
                if accounts:
                    roles += [(None, dn) for grants, dn in self._groups(conn).values() if ACCOUNTS in grants]
                for role, dn in sorted(roles, key=lambda g: (g[0] is None, g[0] != ADMIN)):
                    conn.search(self.s.base_dn(), f"(&(objectCategory=person)(objectClass=user)"
                                f"(memberOf:{_IN_CHAIN}:={escape_filter_chars(dn)}))",
                                attributes=["sAMAccountName", "displayName"])
                    for user in _entries(conn):
                        if account := _text(user, "sAMAccountName"):
                            person = people.setdefault(account.casefold(),
                                                       Person(account, _text(user, "displayName") or account, role))
                            if role is None:
                                people[account.casefold()] = replace(person, accounts=True)
            finally:
                conn.unbind()
        except (LDAPException, OSError) as e:
            raise DirectoryError(f"can't read the directory: {e}") from e
        return sorted(people.values(), key=lambda p: p.name.casefold())


def in_ou(dn: str, ou: str, base: str) -> bool:
    return dn.casefold().endswith(f",{ou},{base}".casefold())


def _entries(conn) -> list[dict]:
    """The search's results, without the referrals to other partitions that AD adds."""
    return [e for e in conn.response or [] if e.get("type") == "searchResEntry"]


def _text(entry, attribute: str) -> str:
    values = entry.get("raw_attributes", {}).get(attribute) or []
    return values[0].decode("utf-8", "replace").strip() if values else ""
