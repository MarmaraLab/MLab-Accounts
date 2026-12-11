"""Samba AD + Authelia trial, run inside the `tester` container (host networking).

  provision <admin_pw> <out.csv>      act as the registry: OUs, class groups, 30 students via LDAPS
  unlock <admin_pw> <slips.csv> <keep> clear "must change" on everyone except <keep> (simulates
                                        students who already changed their password), for the burst
  oidc <user> <password>              sign in through Authelia like a web app would, print claims
  burst <slips.csv> <skip>            30 simultaneous Authelia logins
"""
import base64
import csv
import hashlib
import http.cookiejar
import json
import secrets
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from ldap3 import MODIFY_ADD, MODIFY_REPLACE, NTLM, SIMPLE, Connection, Server, Tls

BASE_DN = "DC=ad,DC=mlab,DC=test"
OU = f"OU=MLab,{BASE_DN}"
STUDENTS = f"OU=Students,{OU}"
GROUPS = f"OU=Classes,{OU}"
REALM = "ad.mlab.test"
AUTH = "https://auth.mlab.test:9091"
REDIRECT = "http://127.0.0.1:9999/cb"
CTX = ssl._create_unverified_context()  # trial CA
WORDS = ["kalem", "deniz", "bulut", "elma", "kitap", "masa", "kedi", "nehir", "orman", "limon",
         "armut", "sepet", "defter", "balon", "zeytin", "kaplan", "sincap", "karpuz", "bilet",
         "tren", "vapur", "roket", "gezegen", "kale", "kavun", "fener", "harita", "pusula"]
GLOBAL_SECURITY_GROUP = -2147483646


def ldap(admin_pw):
    server = Server("dc1.ad.mlab.test", port=636, use_ssl=True, tls=Tls(validate=ssl.CERT_NONE))
    return Connection(server, user=f"Administrator@{REALM}", password=admin_pw,
                      authentication=SIMPLE, auto_bind=True, raise_exceptions=False)


def ad_password(pw):
    return f'"{pw}"'.encode("utf-16-le")


def slip_password():
    return f"{secrets.choice(WORDS)}-{secrets.choice(WORDS)}-{secrets.randbelow(90) + 10}"


def provision(admin_pw, out_path):
    c = ldap(admin_pw)
    for dn in (OU, STUDENTS, GROUPS):
        c.add(dn, "organizationalUnit")
    rows = list(csv.DictReader(open("/fixtures/students.csv", encoding="utf-8")))
    for cls in sorted({r["class"] for r in rows}):
        c.add(f"CN=class-{cls},{GROUPS}", "group",
              {"sAMAccountName": f"class-{cls}", "groupType": GLOBAL_SECURITY_GROUP})

    slips, fails, t0 = [], 0, time.monotonic()
    for r in rows:
        num, pw = r["student_number"], slip_password()
        dn = f"CN={num},{STUDENTS}"
        ok = c.add(dn, ["top", "person", "organizationalPerson", "user"], {
            "sAMAccountName": num,
            "userPrincipalName": f"{num}@{REALM}",
            "givenName": r["first_name"],
            "sn": r["last_name"],
            "displayName": f'{r["first_name"]} {r["last_name"]}',
            "employeeID": num,
            "department": r["class"],
            "homeDirectory": f"\\\\dc1.{REALM}\\users\\{num}",
            "homeDrive": "H:",
            "unicodePwd": ad_password(pw),
            "userAccountControl": 512,  # normal, enabled account
            "pwdLastSet": 0,             # must change password at next logon
        })
        if ok:
            c.modify(f"CN=class-{r['class']},{GROUPS}", {"member": [(MODIFY_ADD, [dn])]})
            slips.append({"username": num, "name": f'{r["first_name"]} {r["last_name"]}',
                          "class": r["class"], "password": pw})
        else:
            fails += 1
            print("  fail", num, c.result["description"], c.result["message"][:120])
    print(f"created {len(slips)} students in {time.monotonic() - t0:.1f}s, failures={fails}")
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["username", "name", "class", "password"], lineterminator="\n")
        w.writeheader()
        w.writerows(slips)

    c.search(f"CN=1409,{STUDENTS}", "(objectClass=user)",
             attributes=["displayName", "department", "employeeID", "memberOf", "homeDirectory"])
    e = c.entries[0]
    print("readback 1409:", e.displayName.value, "|", e.department.value, "|", e.employeeID.value,
          "|", e.homeDirectory.value, "|", [g.split(",")[0] for g in e.memberOf.values])


def unlock(admin_pw, slips_path, keep):
    c = ldap(admin_pw)
    n = 0
    for s in csv.DictReader(open(slips_path, encoding="utf-8")):
        if s["username"] in keep.split(","):
            continue
        c.modify(f"CN={s['username']},{STUDENTS}", {"pwdLastSet": [(MODIFY_REPLACE, [-1])]})
        n += c.result["result"] == 0
    print(f"cleared must-change on {n} students (kept: {keep})")


def call(opener, method, url, body=None, form=None, headers=None):
    h = dict(headers or {})
    data = None
    if form is not None:
        data, h["Content-Type"] = urllib.parse.urlencode(form).encode(), "application/x-www-form-urlencoded"
    elif body is not None:
        data, h["Content-Type"] = json.dumps(body).encode(), "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=h)
    try:
        with opener.open(req) as r:
            return r.status, r.headers, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers, e.read()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def opener():
    return urllib.request.build_opener(urllib.request.HTTPSHandler(context=CTX), NoRedirect,
                                       urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))


def first_factor(op, user, pw):
    s, _, body = call(op, "POST", f"{AUTH}/api/firstfactor",
                      {"username": user, "password": pw, "keepMeLoggedIn": False})
    return s == 200, body


def oidc(user, pw):
    op = opener()
    ok, body = first_factor(op, user, pw)
    if not ok:
        sys.exit(f"first factor failed: {body[:200]}")
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    q = urllib.parse.urlencode({
        "client_id": "trial-app", "redirect_uri": REDIRECT, "response_type": "code",
        "scope": "openid profile groups school", "state": secrets.token_hex(8),
        "code_challenge": challenge, "code_challenge_method": "S256"})
    s, h, body = call(op, "GET", f"{AUTH}/api/oidc/authorization?{q}")
    loc = h.get("Location", "")
    code = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query).get("code", [None])[0]
    if not code:
        sys.exit(f"no code: {s} {loc} {body[:200]}")
    s, _, body = call(op, "POST", f"{AUTH}/api/oidc/token", form={
        "grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT,
        "client_id": "trial-app", "code_verifier": verifier})
    tok = json.loads(body)
    if s != 200:
        sys.exit(f"token failed: {s} {tok}")
    s, _, body = call(op, "GET", f"{AUTH}/api/oidc/userinfo",
                      headers={"Authorization": f"Bearer {tok['access_token']}"})
    info = json.loads(body)
    keep = ("sub", "name", "preferred_username", "groups", "student_number", "class")
    print("app received:", json.dumps({k: info.get(k) for k in keep}, ensure_ascii=False))


def burst(slips_path, skip):
    creds = [s for s in csv.DictReader(open(slips_path, encoding="utf-8"))
             if s["username"] not in skip.split(",")]

    def one(s):
        t = time.monotonic()
        ok, body = first_factor(opener(), s["username"], s["password"])
        return ok, time.monotonic() - t, body

    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=len(creds)) as pool:
        res = list(pool.map(one, creds))
    ok = [d for good, d, _ in res if good]
    bad = [b for good, _, b in res if not good]
    print(f"{len(creds)} simultaneous logins: ok={len(ok)} failed={len(bad)} "
          f"total={time.monotonic() - t0:.2f}s slowest={max(ok, default=0):.2f}s")
    if bad:
        print("first failure:", bad[0][:200])


if __name__ == "__main__":
    cmd, args = sys.argv[1], sys.argv[2:]
    {"provision": provision, "unlock": unlock, "oidc": oidc, "burst": burst}[cmd](*args)
