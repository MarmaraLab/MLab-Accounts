"""Kanidm trial: set slip passwords through reset tokens, then a classroom login burst.

Usage: python3 burst.py <tokens.csv>   (rows: username,reset_token; made with the CLI)
Shows that an automated tool can issue a token and immediately use it to set the slip password,
which avoids the 24 h token limit. Trial only: TLS verification is off for localhost.
"""
import csv
import http.cookiejar
import json
import secrets
import ssl
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

BASE = "https://localhost:8443"
CTX = ssl._create_unverified_context()
WORDS = ["kalem", "deniz", "bulut", "elma", "kitap", "masa", "kedi", "nehir", "orman", "limon",
         "armut", "sepet", "defter", "balon", "zeytin", "kaplan", "sincap", "karpuz", "bilet",
         "tren", "vapur", "roket", "gezegen", "kale", "kavun", "fener", "harita", "pusula"]


def post(path, body, opener=None, headers=None):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **(headers or {})})
    op = opener or urllib.request.build_opener(urllib.request.HTTPSHandler(context=CTX))
    try:
        with op.open(req) as r:
            return r.status, dict(r.headers), json.loads(r.read() or "null")
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read().decode()[:200]


def set_password(username, token):
    pw = f"{secrets.choice(WORDS)}-{secrets.choice(WORDS)}-{secrets.choice(WORDS)}-{secrets.randbelow(90) + 10}"
    s, _, body = post("/v1/credential/_exchange_intent", token)
    if s != 200:
        return None, f"exchange {s} {body}"
    session = body[0]
    s, _, st = post("/v1/credential/_update", [{"password": pw}, session])
    if s != 200:
        post("/v1/credential/_cancel", session)
        return None, f"set {s} {st}"
    s, _, body = post("/v1/credential/_commit", session)
    return (pw, None) if s == 200 else (None, f"commit {s} {body}")


def login(username, pw):
    op = urllib.request.build_opener(urllib.request.HTTPSHandler(context=CTX),
                                     urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    t = time.monotonic()
    s, h, r = post("/v1/auth", {"step": {"init2": {"username": username, "issue": "token",
                                                   "privileged": False}}}, op)
    sid = {"X-KANIDM-AUTH-SESSION-ID": h.get("X-KANIDM-AUTH-SESSION-ID", h.get("x-kanidm-auth-session-id", ""))}
    s, _, r = post("/v1/auth", {"step": {"begin": "password"}}, op, sid)
    s, _, r = post("/v1/auth", {"step": {"cred": {"password": pw}}}, op, sid)
    ok = s == 200 and isinstance(r, dict) and "success" in r.get("state", {})
    return ok, time.monotonic() - t, r


def main():
    rows = list(csv.reader(open(sys.argv[1])))
    creds, t0 = [], time.monotonic()
    for username, token in rows:
        pw, err = set_password(username, token)
        if err:
            print("  set failed", username, err)
        else:
            creds.append((username, pw))
    print(f"set {len(creds)}/{len(rows)} slip passwords in {time.monotonic() - t0:.1f}s")

    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=30) as pool:
        results = list(pool.map(lambda c: login(*c), creds))
    total = time.monotonic() - t0
    ok = [d for good, d, _ in results if good]
    bad = [r for good, _, r in results if not good]
    print(f"ok={len(ok)} failed={len(bad)} total={total:.1f}s "
          f"fastest={min(ok, default=0):.2f}s slowest={max(ok, default=0):.2f}s")
    if bad:
        print("first failure:", bad[0])


if __name__ == "__main__":
    main()
