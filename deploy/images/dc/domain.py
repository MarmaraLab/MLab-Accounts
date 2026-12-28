#!/usr/bin/python3
"""mlab-domain: makes sure the domain holds what MLab needs (ADR 0011). Runs in the DC container.

    mlab-domain ensure    OUs, password rules, groups, service accounts, SPNs, DNS records, the H:
                          share's root ACL and the GPOs in /opt/mlab/gpo
    mlab-domain keytab    the PC server's keytab, written to stdout
    mlab-domain seal      takes the PCs the join account added out of its hands (every 5 minutes, by the entrypoint)

Every step checks what's there and does only what's missing, so it runs at every bootstrap.
Settings come from the environment (MLAB_REALM, MLAB_DOMAIN, MLAB_SERVER_IP), passwords from
/var/lib/mlab/secrets. Progress goes to stderr.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import ldb
from samba.auth import system_session
from samba.dcerpc import security
from samba.ndr import ndr_pack, ndr_unpack
from samba.param import LoadParm
from samba.samdb import SamDB

SECRETS = Path("/var/lib/mlab/secrets")
GPO_DIR = Path("/opt/mlab/gpo")
STATE = Path("/var/lib/samba/private/mlab")  # what each GPO and account was last given
HOMES = "/srv/users"

REALM = os.environ.get("MLAB_REALM", "").lower()   # ad.example.org
DOMAIN = os.environ.get("MLAB_DOMAIN", "").lower()  # example.org
SERVER_IP = os.environ.get("MLAB_SERVER_IP", "")
APP_NAMES = os.environ.get("MLAB_APP_NAMES", "").split()   # connected apps (ADR 0028)
BASE = ",".join(f"DC={part}" for part in REALM.split("."))

OUS = ["OU=MLab", "OU=Students,OU=MLab", "OU=Staff,OU=MLab", "OU=Classes,OU=MLab", "OU=Groups,OU=MLab",
       "OU=LabPCs,OU=MLab", "OU=GeneralPCs,OU=MLab", "OU=TeacherPCs,OU=MLab"]
GROUPS = ["MLab Teachers", "MLab PC Admins", "MLab Account Admins", "MLab General PC Users"]
LAB_PCS, GENERAL_PCS, MLAB_OU = "OU=LabPCs,OU=MLab", "OU=GeneralPCs,OU=MLab", "OU=MLab"
PC_OUS = (LAB_PCS, GENERAL_PCS, "OU=TeacherPCs,OU=MLab")

# (display name, file, linked to (relative to the domain), deny admins)
GPOS = [
    ("MLab lab PC sign-in", "lab-pc-signin.json", (LAB_PCS, GENERAL_PCS), True),
    ("MLab lab PC lockdown", "lab-pc-lockdown.json", (LAB_PCS,), True),
    ("MLab general PC lockdown", "general-pc-lockdown.json", (GENERAL_PCS,), True),
    ("MLab lab PC Education", "lab-pc-education.json", (LAB_PCS, GENERAL_PCS), True),
    ("MLab lab PC folders", "folders.ini", (LAB_PCS, GENERAL_PCS), True),
    ("MLab browser sign-in", "browser-sign-in.json", (MLAB_OU,), False),
    ("MLab domain DNS", "domain-dns.json", (MLAB_OU,), False),
]
CA_GPO = "MLab CA"
ROOT_STORE = "Software\\Policies\\Microsoft\\SystemCertificates\\Root\\Certificates"
APPLY_GROUP_POLICY = "edacfd8f-ffb3-11d1-b41d-00a0c968f939"
FOLDER_REDIRECTION = "[{25537BA6-77A8-11D2-9B6C-0000F8080861}{88E729D6-BDC1-11D1-BD2A-00C04FB9603F}]"
USER_VERSION = 65536  # a GPO's version: user changes count in the high 16 bits


def log(message: str) -> None:
    print(f"    {message}", file=sys.stderr, flush=True)


def run(*args: str, admin: bool = False, stdin: str | None = None, check: bool = True) -> str:
    """samba-tool and friends. admin: as the domain Administrator, for commands that go through the
    DC's LDAP and SMB (gpo). The password goes in PASSWD, read from its file: never on a command
    line. stdin is closed unless given, so nothing waits on a prompt."""
    env = dict(os.environ)
    if admin:
        env["PASSWD"] = (SECRETS / "admin.pw").read_text().strip()
        args = (*args, "-U", "Administrator")
    proc = subprocess.run(args, input=stdin, stdin=None if stdin is not None else subprocess.DEVNULL,
                          capture_output=True, text=True, env=env)
    if check and proc.returncode:
        sys.exit(f"{' '.join(args[:3])} failed: {(proc.stderr or proc.stdout).strip()}")
    return proc.stdout


def samdb() -> SamDB:
    lp = LoadParm()
    lp.load_default()
    return SamDB(url="/var/lib/samba/private/sam.ldb", session_info=system_session(), lp=lp)


def exists(db: SamDB, dn: str) -> bool:
    try:
        return bool(db.search(base=dn, scope=ldb.SCOPE_BASE, attrs=["dn"]))
    except ldb.LdbError:
        return False


def secret(name: str) -> str:
    return (SECRETS / name).read_text().strip()


def remembered(key: str, value: str) -> bool:
    """Whether `value` is what `key` was last given; remembered as a hash, under the DC's private
    folder, so it travels with the domain in the backup."""
    path = STATE / f"{key}.sha256"
    return path.is_file() and path.read_text() == hashlib.sha256(value.encode()).hexdigest()


def remember(key: str, value: str) -> None:
    STATE.mkdir(mode=0o700, exist_ok=True)
    (STATE / f"{key}.sha256").write_text(hashlib.sha256(value.encode()).hexdigest())


def account_dn(db: SamDB, name: str) -> str | None:
    found = db.search(base=BASE, expression=f"(sAMAccountName={ldb.binary_encode(name)})", attrs=["dn"])
    return str(found[0].dn) if found else None


# --- Steps -------------------------------------------------------------------------------------

def ensure_ous(db: SamDB) -> None:
    for ou in OUS:
        if not exists(db, f"{ou},{BASE}"):
            db.add({"dn": f"{ou},{BASE}", "objectClass": "organizationalUnit"})
            log(f"made {ou}")


# At least 7 characters, and nothing else: no character classes, no expiry (an expired password can't
# sign in through Authelia), no waiting before another change. A history of one: the password on a slip
# can't be "changed" to itself.
PASSWORD_RULES = {
    "Password complexity": ("--complexity", "off"),
    "Minimum password length": ("--min-pwd-length", "7"),
    "Password history length": ("--history-length", "1"),
    "Minimum password age (days)": ("--min-pwd-age", "0"),
    "Maximum password age (days)": ("--max-pwd-age", "0"),
}


def ensure_password_rules() -> None:
    now = dict(line.split(": ", 1) for line in run("samba-tool", "domain", "passwordsettings", "show").splitlines()
               if ": " in line)
    wrong = [f"{option}={value}" for name, (option, value) in PASSWORD_RULES.items() if now.get(name, "").strip() != value]
    if wrong:
        run("samba-tool", "domain", "passwordsettings", "set", *wrong)
        log(f"password rules: {' '.join(wrong)}")


def ensure_groups(db: SamDB) -> None:
    for group in GROUPS:
        if account_dn(db, group) is None:
            run("samba-tool", "group", "add", group, "--groupou=OU=Groups,OU=MLab")
            log(f"made the group {group}")
    # A PC admin is a teacher too: only teachers may read the room keys that Veyon Master on a teacher PC uses.
    teachers, admins = account_dn(db, "MLab Teachers"), account_dn(db, "MLab PC Admins")
    if not db.search(base=teachers, scope=ldb.SCOPE_BASE, expression=f"(member={ldb.binary_encode(admins)})", attrs=["dn"]):
        run("samba-tool", "group", "addmembers", "MLab Teachers", "MLab PC Admins")
        log("put MLab PC Admins in MLab Teachers")


def ensure_service_account(db: SamDB, name: str, password_file: str, description: str) -> str:
    """In CN=Users, outside OU=MLab, so the registry's rights there don't reach it."""
    password = secret(password_file)
    if account_dn(db, name) is None:
        db.newuser(name, password, description=description)
        log(f"made the service account {name}")
    elif not remembered(f"password-{name}", password):
        db.setpassword(f"(sAMAccountName={ldb.binary_encode(name)})", password,
                       force_change_at_next_login=False)
        log(f"set {name}'s password from the secrets")
    db.setexpiry(f"(sAMAccountName={ldb.binary_encode(name)})", 0, no_expiry_req=True)
    remember(f"password-{name}", password)
    return account_dn(db, name) or ""


def sid_of(db: SamDB, name: str) -> str:
    found = db.search(base=BASE, expression=f"(sAMAccountName={ldb.binary_encode(name)})", attrs=["objectSid"])
    return str(ndr_unpack(security.dom_sid, found[0]["objectSid"][0]))


def acl_of(db: SamDB, dn: str) -> str:
    found = db.search(base=dn, scope=ldb.SCOPE_BASE, attrs=["nTSecurityDescriptor"])
    return ndr_unpack(security.descriptor, found[0]["nTSecurityDescriptor"][0]).as_sddl()


def add_ace(dn: str, ace: str) -> None:
    run("samba-tool", "dsacl", "set", "-H", "/var/lib/samba/private/sam.ldb", f"--objectdn={dn}", f"--sddl={ace}")


def ensure_registry_rights(db: SamDB) -> None:
    """mlab-registry-svc gets full control of OU=MLab and everything under it (ADR 0011), and
    nothing elsewhere: it makes and changes students, staff, classes and the staff groups there."""
    sid = sid_of(db, "mlab-registry-svc")
    dn = f"{MLAB_OU},{BASE}"
    if sid not in acl_of(db, dn):
        add_ace(dn, f"(A;CI;GA;;;{sid})")
        log("gave mlab-registry-svc full control of OU=MLab")


# The account that puts PCs on the domain (ADR 0033): typed on every PC, so it may do little.
JOIN_ACCOUNT, JOIN_PASSWORD = "kurulum", "join.pw"
COMPUTER_CLASS = "bf967a86-0de6-11d0-a285-00aa003049e2"
JOIN_TIME = timedelta(minutes=10)   # a join is done long before


def ensure_join_account(db: SamDB) -> None:
    """With MLAB_JOIN_PASSWORD: an account that may make computer accounts in the PCs' OUs, and nothing more. Without
    it the account, if there is one, is disabled."""
    match = f"(sAMAccountName={JOIN_ACCOUNT})"
    dn = account_dn(db, JOIN_ACCOUNT)
    if not (SECRETS / JOIN_PASSWORD).is_file():
        if dn and not int(db.search(base=dn, scope=ldb.SCOPE_BASE, attrs=["userAccountControl"])[0]
                          ["userAccountControl"][0]) & 2:
            db.disable_account(match)
            log(f"disabled {JOIN_ACCOUNT}")
        return
    ensure_service_account(db, JOIN_ACCOUNT, JOIN_PASSWORD, "Puts PCs on the domain (ADR 0033)")
    db.enable_account(match)
    sid = sid_of(db, JOIN_ACCOUNT)
    for ou in PC_OUS:
        if sid not in acl_of(db, f"{ou},{BASE}"):
            add_ace(f"{ou},{BASE}", f"(OA;;CC;{COMPUTER_CLASS};;{sid})")
            log(f"{JOIN_ACCOUNT} may add PCs to {ou}")


def seal() -> None:
    """Whoever makes a computer account owns it, and could reset its password later: with the join account's password,
    anyone could take a PC's place. So once a join is over, the PC goes to Domain Admins and the join account's
    rights on it go."""
    db = samdb()
    if account_dn(db, JOIN_ACCOUNT) is None:
        return
    joiner = security.dom_sid(sid_of(db, JOIN_ACCOUNT))
    admins = security.dom_sid(f"{db.get_domain_sid()}-{security.DOMAIN_RID_ADMINS}")
    before = (datetime.now(timezone.utc) - JOIN_TIME).strftime("%Y%m%d%H%M%S.0Z")
    for ou in PC_OUS:
        for pc in db.search(base=f"{ou},{BASE}", expression=f"(&(objectClass=computer)(whenCreated<={before}))",
                            attrs=["nTSecurityDescriptor", "sAMAccountName"]):
            sd = ndr_unpack(security.descriptor, pc["nTSecurityDescriptor"][0])
            if sd.owner_sid != joiner and not any(ace.trustee == joiner for ace in sd.dacl.aces):
                continue
            sd.owner_sid = admins
            sd.dacl_del(joiner)
            message = ldb.Message(pc.dn)
            message["nTSecurityDescriptor"] = ldb.MessageElement(ndr_pack(sd), ldb.FLAG_MOD_REPLACE, "nTSecurityDescriptor")
            db.modify(message)
            log(f"{str(pc['sAMAccountName'][0]).rstrip('$')}: no longer {JOIN_ACCOUNT}'s")


# AES128 and AES256 only. Without this the DC encrypts the PC server's tickets with RC4, which the
# PC server's Kerberos library can't decrypt (OpenSSL 3 keeps RC4 in its legacy provider), and the
# keytab export leaves out the SPNs' AES keys.
AES_ONLY = "24"


def ensure_spns(db: SamDB) -> None:
    dn = account_dn(db, "mlab-pcs-svc")
    found = db.search(base=dn, scope=ldb.SCOPE_BASE,
                      attrs=["servicePrincipalName", "msDS-SupportedEncryptionTypes"])
    have = {str(v).lower() for v in found[0].get("servicePrincipalName", [])}
    for spn in (f"HTTP/pcs.{REALM}", f"HTTP/panel.{DOMAIN}"):
        if spn.lower() not in have:
            run("samba-tool", "spn", "add", spn, "mlab-pcs-svc")
            log(f"added the SPN {spn}")
    if str(found[0].get("msDS-SupportedEncryptionTypes", [b""])[0]) != AES_ONLY:
        msg = ldb.Message(ldb.Dn(db, dn))
        msg["msDS-SupportedEncryptionTypes"] = ldb.MessageElement(
            AES_ONLY, ldb.FLAG_MOD_REPLACE, "msDS-SupportedEncryptionTypes")
        db.modify(msg)
        log("mlab-pcs-svc: AES only")


def ensure_dns() -> None:
    """pcs (the PC server and the dashboard) auth (Authelia) and connected apps, on this server; moved when
    MLAB_SERVER_IP changes. The DC's own records (dc1, the domain's name, SRV records) are Samba's:
    samba_dnsupdate keeps them on the address in smb.conf's interfaces."""
    for name in ("pcs", "auth", *APP_NAMES):
        out = run("samba-tool", "dns", "query", "127.0.0.1", REALM, name, "A", "-P", check=False)
        current = re.findall(r"A: (\d+\.\d+\.\d+\.\d+)", out)
        if current == [SERVER_IP]:
            continue
        for old in current:
            run("samba-tool", "dns", "delete", "127.0.0.1", REALM, name, "A", old, "-P")
        run("samba-tool", "dns", "add", "127.0.0.1", REALM, name, "A", SERVER_IP, "-P")
        log(f"DNS: {name}.{REALM} -> {SERVER_IP}")


def ensure_homes_root() -> None:
    """The H: share's root: admins and SYSTEM in full; everyone else may only pass through to their
    own folder, not list the others (spikes/samba-ad-trial, homes.sh)."""
    run("samba-tool", "ntacl", "set", "O:BAG:DUD:P(A;OICI;FA;;;BA)(A;OICI;FA;;;SY)(A;;0x1000a0;;;DU)", HOMES)


# --- GPOs --------------------------------------------------------------------------------------

def render(text: str) -> str:
    return text.replace("@REALM@", REALM).replace("@DOMAIN@", DOMAIN).replace("@SERVER_IP@", SERVER_IP)


def gpos_by_name() -> dict[str, str]:
    result, guid = {}, None
    for line in run("samba-tool", "gpo", "listall", admin=True).splitlines():
        key, _, value = line.partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "gpo":
            guid = value.upper()
        elif key == "display name" and guid:
            result[value] = guid
    return result


def ensure_gpo(name: str, gpos: dict[str, str]) -> str:
    if name in gpos:
        return gpos[name]
    out = run("samba-tool", "gpo", "create", name, admin=True)
    match = re.search(r"\{[0-9A-Fa-f-]{36}\}", out)
    if not match:
        sys.exit(f"samba-tool gpo create {name!r}: no GUID in {out!r}")
    log(f"made the GPO {name}")
    gpos[name] = match.group(0).upper()
    return gpos[name]


def entry_key(entry: dict) -> tuple:
    return entry["class"], entry["keyname"].lower(), entry["valuename"].lower()


def load_registry_values(name: str, guid: str, entries: list[dict]) -> None:
    """Loads the values; values that were in the last load and aren't any more are removed."""
    text = json.dumps(entries, sort_keys=True)
    if remembered(f"gpo-{guid}", text):
        return
    last = STATE / f"gpo-{guid}.json"
    if last.is_file():
        keep = {entry_key(e) for e in entries}
        gone = [e for e in json.loads(last.read_text()) if entry_key(e) not in keep]
        if gone:
            run("samba-tool", "gpo", "remove", guid, admin=True, stdin=json.dumps(gone))
    run("samba-tool", "gpo", "load", guid, admin=True, stdin=json.dumps(entries))
    STATE.mkdir(mode=0o700, exist_ok=True)
    last.write_text(text)
    remember(f"gpo-{guid}", text)
    log(f"loaded {name}")


def gpo_folder(guid: str) -> Path:
    return Path(f"/var/lib/samba/sysvol/{REALM}/Policies/{guid}")


def load_folder_redirection(db: SamDB, name: str, guid: str, ini: str) -> None:
    """There's no samba-tool command for folder redirection: the file goes into SYSVOL as UTF-16,
    as Windows' own editor writes it, the GPO gets the extension's GUIDs, and its user version is
    raised so PCs fetch it again (spikes/samba-ad-trial, 2026-12-13)."""
    if remembered(f"gpo-{guid}", ini):
        return
    folder = gpo_folder(guid)
    target = folder / "User" / "Documents & Settings" / "fdeploy1.ini"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"\xff\xfe" + ini.replace("\n", "\r\n").encode("utf-16-le"))
    dn = f"CN={guid},CN=Policies,CN=System,{BASE}"
    found = db.search(base=dn, scope=ldb.SCOPE_BASE, attrs=["versionNumber", "gPCUserExtensionNames"])
    version = int(found[0].get("versionNumber", [0])[0]) + USER_VERSION
    message = ldb.Message(ldb.Dn(db, dn))
    message["versionNumber"] = ldb.MessageElement(str(version), ldb.FLAG_MOD_REPLACE, "versionNumber")
    message["gPCUserExtensionNames"] = ldb.MessageElement(FOLDER_REDIRECTION, ldb.FLAG_MOD_REPLACE,
                                                         "gPCUserExtensionNames")
    db.modify(message)
    gpt = folder / "GPT.INI"
    text = gpt.read_text() if gpt.is_file() else "[General]\r\nVersion=0\r\n"
    gpt.write_text(re.sub(r"(?im)^Version=\d+", f"Version={version}", text) if re.search(r"(?im)^Version=", text)
                   else text.rstrip() + f"\r\nVersion={version}\r\n")
    run("samba-tool", "ntacl", "sysvolreset")
    remember(f"gpo-{guid}", ini)
    log(f"loaded {name}")


def ca_entries(pem: str) -> list[dict]:
    """The internal CA in every PC's trusted root store, as Group Policy keeps certificates: the
    key is named by the certificate's SHA-1 thumbprint, and its Blob holds one store element, the
    DER certificate (property 0x20). Windows computes the rest (tested on the trial, 2026-12-20)."""
    body = re.search(r"-----BEGIN CERTIFICATE-----(.+?)-----END CERTIFICATE-----", pem, re.S)
    if not body:
        sys.exit("ca.crt holds no certificate")
    der = base64.b64decode("".join(body.group(1).split()))
    blob = struct.pack("<III", 0x20, 1, len(der)) + der
    return [{"keyname": f"{ROOT_STORE}\\{hashlib.sha1(der).hexdigest().upper()}", "valuename": "Blob",
             "class": "MACHINE", "type": "REG_BINARY", "data": list(blob)}]


def ensure_link(guid: str, container: str) -> None:
    dn = f"{container},{BASE}" if container else BASE
    if guid.lower() not in run("samba-tool", "gpo", "getlink", dn, admin=True).lower():
        run("samba-tool", "gpo", "setlink", dn, guid, admin=True)
        log(f"linked {guid} to {container or 'the domain'}")


def deny_admins(db: SamDB, guid: str) -> None:
    """Domain Admins lose "Apply Group Policy" on this GPO: an admin signing in to a lab PC doesn't
    get its user settings (loopback), and machine settings still apply."""
    dn = f"CN={guid},CN=Policies,CN=System,{BASE}"
    if APPLY_GROUP_POLICY not in acl_of(db, dn).lower():
        add_ace(dn, f"(OD;;CR;{APPLY_GROUP_POLICY};;DA)")
        log(f"denied Domain Admins {guid}")


def ensure_gpos(db: SamDB) -> None:
    gpos = gpos_by_name()
    for name, file, containers, deny in GPOS:
        guid = ensure_gpo(name, gpos)
        text = render((GPO_DIR / file).read_text())
        if file.endswith(".ini"):
            load_folder_redirection(db, name, guid, text)
        else:
            load_registry_values(name, guid, json.loads(text))
        for container in containers:
            ensure_link(guid, container)
        if deny:
            deny_admins(db, guid)
    guid = ensure_gpo(CA_GPO, gpos)
    load_registry_values(CA_GPO, guid, ca_entries((SECRETS / "ca.crt").read_text()))
    ensure_link(guid, "")


# --- Commands ----------------------------------------------------------------------------------

def ensure() -> None:
    db = samdb()
    ensure_ous(db)
    ensure_password_rules()
    ensure_groups(db)
    ensure_service_account(db, "mlab-registry-svc", "registry-svc.pw", "MLab registry (ADR 0004)")
    ensure_registry_rights(db)
    ensure_service_account(db, "mlab-pcs-svc", "pcs-svc.pw", "MLab PC server (ADR 0006)")
    ensure_spns(db)
    ensure_service_account(db, "authelia-svc", "authelia-svc.pw", "Authelia LDAP bind (ADR 0012)")
    ensure_join_account(db)
    ensure_dns()
    ensure_homes_root()
    ensure_gpos(db)


def keytab() -> None:
    """The PC server's service principals and its own account (for LDAPS), in one keytab."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "pcs.keytab"
        for principal in (f"HTTP/pcs.{REALM}", f"HTTP/panel.{DOMAIN}", f"mlab-pcs-svc@{REALM.upper()}"):
            run("samba-tool", "domain", "exportkeytab", str(path), f"--principal={principal}")
        sys.stdout.buffer.write(without_timestamps(path.read_bytes()))


def without_timestamps(data: bytes) -> bytes:
    """The keytab with each entry's timestamp (when it was written, unused by Kerberos) zeroed, so
    the same keys give the same bytes and bootstrap.sh restarts the PC server only when they change.
    Keytab format v2 (0x0502), big-endian: entries of [size][principal][timestamp][kvno][key]."""
    out = bytearray(data)
    if out[:2] != b"\x05\x02":
        sys.exit("unexpected keytab format")
    pos = 2
    while pos + 4 <= len(out):
        size = struct.unpack_from(">i", out, pos)[0]
        start = pos + 4
        if size > 0:  # a negative size is a hole left by a removed entry
            p = start
            components = struct.unpack_from(">H", out, p)[0]
            p += 2
            for _ in range(components + 1):  # the realm, then each component
                p += 2 + struct.unpack_from(">H", out, p)[0]
            p += 4  # name type
            struct.pack_into(">I", out, p, 0)
        pos = start + abs(size)
    return bytes(out)


# What samba-tool domain backup marks a database with; its own restore removes them, and Samba
# refuses to start ("Database is a backup") while they're there.
BACKUP_MARKERS = ("backupDate", "sidForRestore", "backupRename", "backupType")


def unmark() -> None:
    """After bootstrap.sh restore unpacked a backup in place (under the DC's old name, ADR 0011):
    removes the backup's markers, as samba-tool domain backup restore does. Nothing otherwise."""
    db = samdb()
    found = db.search(base="@SAMBA_DSDB", scope=ldb.SCOPE_BASE, attrs=list(BACKUP_MARKERS))
    present = [m for m in BACKUP_MARKERS if found and m in found[0]]
    if not present:
        return
    msg = ldb.Message(ldb.Dn(db, "@SAMBA_DSDB"))
    for marker in present:
        msg[marker] = ldb.MessageElement([], ldb.FLAG_MOD_DELETE, marker)
    db.modify(msg)
    log(f"the database came from a backup taken {found[0].get('backupDate', ['?'])[0]}: cleared its markers")


def main() -> None:
    if not (REALM and DOMAIN and SERVER_IP):
        sys.exit("MLAB_REALM, MLAB_DOMAIN and MLAB_SERVER_IP must be set")
    commands = {"ensure": ensure, "keytab": keytab, "unmark": unmark, "seal": seal}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        sys.exit(f"usage: mlab-domain {'|'.join(commands)}")
    commands[sys.argv[1]]()


if __name__ == "__main__":
    main()
