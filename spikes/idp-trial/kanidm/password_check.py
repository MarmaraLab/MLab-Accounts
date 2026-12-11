"""Ask a local trial Kanidm which candidate student passwords pass its quality policy.

Usage: python3 password_check.py <reset-token>
Uses the credential-update API's PasswordQualityCheck, so nothing is saved.
Trial only: TLS verification is off for the self-signed localhost certificate.
"""
import json
import ssl
import sys
import urllib.error
import urllib.request

BASE = "https://localhost:8443"
CTX = ssl._create_unverified_context()

CANDIDATES = [
    ("8 random chars", "Kx7mP2qa"),
    ("10 random chars", "k7m2p9x4w3"),
    ("12 random, grouped", "h7k2-m9p4-x3w8"),
    ("2 words + 2 digits", "kalem-deniz-47"),
    ("3 words + 2 digits", "kalem-deniz-bulut-47"),
    ("4 words", "kirmizi-kalem-mavi-deniz"),
    ("typical kid pick", "Fenerbahce1907"),
    ("name + birth year", "ayse2010"),
]


def post(path, body):
    req = urllib.request.Request(
        BASE + path, data=json.dumps(body).encode(), method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, context=CTX) as r:
            return r.status, json.loads(r.read() or "null")
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, raw


def main():
    status, body = post("/v1/credential/_exchange_intent", sys.argv[1])
    if status != 200:
        sys.exit(f"exchange failed: {status} {body}")
    session = body[0] if isinstance(body, list) else body
    for label, pw in CANDIDATES:
        status, res = post("/v1/credential/_update", [{"passwordqualitycheck": pw}, session])
        verdict = "ACCEPTED" if status == 200 else f"REJECTED {res}"
        print(f"{label:22} {pw:28} {verdict}")
    post("/v1/credential/_cancel", session)


if __name__ == "__main__":
    main()
