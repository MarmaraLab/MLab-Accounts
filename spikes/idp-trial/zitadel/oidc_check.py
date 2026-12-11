"""Zitadel trial: does an app that signs a student in via OIDC receive their class?

Usage: python3 oidc_check.py <admin.pat> <login-client.pat> <slips.csv>
Registers a throwaway OIDC app (auth code + PKCE). It drives the login headlessly through the
Session and OIDC v2 APIs, standing in for the browser and login UI, then prints what the app sees.
"""
import base64
import csv
import hashlib
import json
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE = "http://localhost:8080"
REDIRECT = "http://localhost:9999/cb"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def call(token, method, path, body=None, form=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    else:
        data = None if body is None else json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read() or "null")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:300]


def main():
    admin, login_client, slips = sys.argv[1], sys.argv[2], sys.argv[3]
    student = next(csv.DictReader(open(slips, encoding="utf-8")))

    _, proj = call(admin, "POST", "/management/v1/projects", {"name": f"trial-app-{secrets.token_hex(3)}"})
    s, app = call(admin, "POST", f"/management/v1/projects/{proj['id']}/apps/oidc", {
        "name": "trial-web", "redirectUris": [REDIRECT],
        "responseTypes": ["OIDC_RESPONSE_TYPE_CODE"], "grantTypes": ["OIDC_GRANT_TYPE_AUTHORIZATION_CODE"],
        "appType": "OIDC_APP_TYPE_USER_AGENT", "authMethodType": "OIDC_AUTH_METHOD_TYPE_NONE",
        "devMode": True,
    })
    if s != 200:
        sys.exit(f"app create failed: {s} {app}")
    client_id = app["clientId"]

    # 1. The app sends the browser to /authorize (PKCE). Zitadel redirects to its login UI.
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    q = urllib.parse.urlencode({
        "client_id": client_id, "redirect_uri": REDIRECT, "response_type": "code",
        "scope": "openid profile urn:zitadel:iam:user:metadata",
        "code_challenge": challenge, "code_challenge_method": "S256", "state": "xyz",
    })
    try:
        urllib.request.build_opener(NoRedirect).open(f"{BASE}/oauth/v2/authorize?{q}")
        sys.exit("expected a redirect to the login UI")
    except urllib.error.HTTPError as e:
        location = e.headers["Location"]
    auth_request = urllib.parse.parse_qs(urllib.parse.urlparse(location).query)["authRequest"][0]

    # 2. What the login UI does: check the password, then finish the auth request with that session.
    s, sess = call(login_client, "POST", "/v2/sessions", {"checks": {
        "user": {"loginName": student["username"]}, "password": {"password": student["password"]}}})
    if s not in (200, 201):
        sys.exit(f"session failed: {s} {sess}")
    s, cb = call(login_client, "POST", f"/v2/oidc/auth_requests/{auth_request}",
                 {"session": {"sessionId": sess["sessionId"], "sessionToken": sess["sessionToken"]}})
    if s != 200:
        sys.exit(f"callback failed: {s} {cb}")
    code = urllib.parse.parse_qs(urllib.parse.urlparse(cb["callbackUrl"]).query)["code"][0]

    # 3. Back in the app: exchange the code, then read who signed in.
    s, tok = call(None, "POST", "/oauth/v2/token", form={
        "grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT,
        "client_id": client_id, "code_verifier": verifier})
    if s != 200:
        sys.exit(f"token exchange failed: {s} {tok}")
    _, info = call(tok["access_token"], "GET", "/oidc/v1/userinfo")
    raw_meta = info.get("urn:zitadel:iam:user:metadata", {})
    print("raw metadata claim:", raw_meta)
    # Values arrive base64url-encoded without padding.
    meta = {k: base64.urlsafe_b64decode(v + "=" * (-len(v) % 4)).decode() for k, v in raw_meta.items()}
    print("app received:", json.dumps({
        "sub": info.get("sub"), "name": info.get("name"),
        "preferred_username": info.get("preferred_username"), "metadata": meta,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
