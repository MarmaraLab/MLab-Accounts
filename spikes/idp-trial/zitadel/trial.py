"""Zitadel trial: probe account rules, bulk-import students, then a classroom login burst.

Usage: python3 trial.py <admin.pat> <login-client.pat> <slips-out.csv>
Writes generated slip passwords to <slips-out.csv>; keep that outside the repo.
"""
import base64
import csv
import json
import secrets
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE = "http://localhost:8080"
FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "students.csv"
# ASCII-only words, so there are no keyboard-layout problems on shared PCs or phones.
WORDS = ["kalem", "deniz", "bulut", "elma", "kitap", "masa", "kedi", "nehir", "orman", "limon",
         "armut", "sepet", "defter", "balon", "zeytin", "kaplan", "sincap", "karpuz", "bilet",
         "tren", "vapur", "roket", "gezegen", "kale", "kavun", "fener", "harita", "pusula"]


def call(token, method, path, body=None):
    req = urllib.request.Request(
        BASE + path, method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read() or "null")
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw).get("message", raw)
        except json.JSONDecodeError:
            return e.code, raw[:200]


def b64(s):
    return base64.b64encode(s.encode()).decode()


def slip_password():
    return f"{secrets.choice(WORDS)}-{secrets.choice(WORDS)}-{secrets.randbelow(90) + 10}"


def human(username, first, last, password, email=None, cls=None):
    body = {
        "username": username,
        "profile": {"givenName": first, "familyName": last},
        "password": {"password": password, "changeRequired": True},
    }
    if email:
        body["email"] = {"email": email, "isVerified": True}
    if cls:
        body["metadata"] = [{"key": "class", "value": b64(cls)},
                            {"key": "student_number", "value": b64(username)}]
    return body


def main():
    admin, login_client, slips_out = sys.argv[1], sys.argv[2], sys.argv[3]

    print("== Default policies")
    _, cx = call(admin, "GET", "/admin/v1/policies/password/complexity")
    print("complexity:", {k: v for k, v in cx["policy"].items() if k not in ("details", "isDefault")})
    _, lo = call(admin, "GET", "/admin/v1/policies/lockout")
    print("lockout:   ", {k: v for k, v in lo["policy"].items() if k not in ("details", "isDefault")})

    print("\n== Probes")
    s, r = call(admin, "POST", "/v2/users/human", human("probe-noemail", "Test", "Kişi", "Kx7mP2qa-Zz9!"))
    print("user without email:           ", s, "" if s == 200 else r)
    s, r = call(admin, "POST", "/v2/users/human",
                human("probe-weakpw", "Test", "Kişi", "kalem-deniz-47", email="probe@students.invalid"))
    print("'kalem-deniz-47' under default:", s, "" if s == 200 else r)

    print("\n== Relax complexity to the slip format (min 10, lowercase + number)")
    s, r = call(admin, "PUT", "/admin/v1/policies/password/complexity",
                {"minLength": 10, "hasUppercase": False, "hasLowercase": True,
                 "hasNumber": True, "hasSymbol": False})
    print("update policy:", s, "" if s == 200 else r)

    print("\n== Bulk import (username = bare student number, placeholder email, must change pw)")
    rows = list(csv.DictReader(open(FIXTURE, encoding="utf-8")))
    slips, fails, t0 = [], 0, time.monotonic()
    for row in rows:
        pw = slip_password()
        num = row["student_number"]
        s, r = call(admin, "POST", "/v2/users/human",
                    human(num, row["first_name"], row["last_name"], pw,
                          email=f"s{num}@students.invalid", cls=row["class"]))
        if s != 200:
            fails += 1
            print("  fail", num, s, r)
        else:
            slips.append({"username": num, "name": f'{row["first_name"]} {row["last_name"]}',
                          "class": row["class"], "password": pw})
    print(f"created {len(slips)} users in {time.monotonic() - t0:.1f}s, failures={fails}")
    with open(slips_out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["username", "name", "class", "password"])
        w.writeheader()
        w.writerows(slips)

    print("\n== Classroom burst: 30 simultaneous password logins (session API)")

    def login(slip):
        t = time.monotonic()
        s, r = call(login_client, "POST", "/v2/sessions",
                    {"checks": {"user": {"loginName": slip["username"]},
                                "password": {"password": slip["password"]}}})
        return s, time.monotonic() - t, r

    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=30) as pool:
        results = list(pool.map(login, slips))
    total = time.monotonic() - t0
    ok = [d for s, d, _ in results if s in (200, 201)]
    bad = [(s, r) for s, _, r in results if s not in (200, 201)]
    print(f"ok={len(ok)} failed={len(bad)} total={total:.1f}s "
          f"fastest={min(ok, default=0):.2f}s slowest={max(ok, default=0):.2f}s")
    if bad:
        print("first failure:", bad[0])


if __name__ == "__main__":
    main()
