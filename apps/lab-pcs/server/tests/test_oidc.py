"""Password sign-in through Authelia's OIDC (ADR 0012), against a fake Authelia. Synthetic accounts."""

import base64
import dataclasses
import hashlib
import itertools
import secrets
import time
from urllib.parse import parse_qs, urlencode, urlparse

import httpx2 as httpx
import pytest
from joserfc import jwk, jwt
from starlette.testclient import TestClient

from mlab_pcs.app import create_app
from mlab_pcs.config import Settings
from mlab_pcs.oidc import Oidc, safe_next
from mlab_pcs.staff import Person

from browser import journey
from test_manage import FakeDirectory, client, clock, world  # noqa: F401 (fixtures)

ISSUER = "https://auth.example.test:9091"
SECRET = "s" * 40


TIMES = itertools.count(int(time.time()))  # no two sign-ins in the same second


class FakeAuthelia:
    """Discovery, keys, a token endpoint that checks the secret and PKCE verifier, and userinfo."""

    def __init__(self) -> None:
        self.key = jwk.RSAKey.generate_key(2048, parameters={"kid": "k1"})
        self.codes: dict[str, dict] = {}
        self.tokens: dict[str, str] = {}
        self.tamper: dict = {}         # claims to change in the next ID token
        self.signer = self.key
        self.asks, self.at = True, 0

    def authorize(self, url: str, username: str, amr: list[str]) -> str:
        """What Authelia does after the password (and second factor): a code for the redirect."""
        q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
        assert q["response_type"] == "code" and q["code_challenge_method"] == "S256"
        code = secrets.token_urlsafe(16)
        if self.asks:    # else Authelia still knows them, and lets them through
            self.at = next(TIMES)
        self.codes[code] = {**q, "username": username, "amr": amr, "at": self.at}
        return code

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/.well-known/openid-configuration":
            return httpx.Response(200, json={
                "issuer": ISSUER, "authorization_endpoint": f"{ISSUER}/api/oidc/authorization",
                "token_endpoint": f"{ISSUER}/api/oidc/token", "userinfo_endpoint": f"{ISSUER}/api/oidc/userinfo",
                "jwks_uri": f"{ISSUER}/jwks.json"})
        if path == "/jwks.json":
            return httpx.Response(200, json={"keys": [self.key.as_dict(private=False)]})
        if path == "/api/oidc/token":
            basic = base64.b64encode(f"mlab-dashboard:{SECRET}".encode()).decode()
            if request.headers.get("authorization") != f"Basic {basic}":
                return httpx.Response(401, json={"error": "invalid_client"})
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            grant = self.codes.pop(form.get("code", ""), None)
            if grant is None:
                return httpx.Response(400, json={"error": "invalid_grant"})
            challenge = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest())
            if challenge.rstrip(b"=").decode() != grant["code_challenge"] or form["redirect_uri"] != grant["redirect_uri"]:
                return httpx.Response(400, json={"error": "invalid_grant"})
            access = secrets.token_urlsafe(16)
            self.tokens[access] = grant["username"]
            now = int(time.time())
            claims = {"iss": ISSUER, "aud": ["mlab-dashboard"], "sub": f"sub-{grant['username']}", "iat": now,
                      "exp": now + 300, "nonce": grant["nonce"], "auth_time": grant["at"], "amr": grant["amr"], **self.tamper}
            id_token = jwt.encode({"alg": "RS256", "kid": "k1"}, claims, self.signer)
            return httpx.Response(200, json={"access_token": access, "id_token": id_token, "token_type": "bearer"})
        if path == "/api/oidc/userinfo":
            username = self.tokens.get(request.headers.get("authorization", "").removeprefix("Bearer "))
            if username is None:
                return httpx.Response(401, json={"error": "invalid_token"})
            return httpx.Response(200, json={"sub": f"sub-{username}", "preferred_username": username})
        return httpx.Response(404)


@pytest.fixture
def authelia() -> FakeAuthelia:
    return FakeAuthelia()


@pytest.fixture
def password_settings(settings: Settings) -> Settings:
    return dataclasses.replace(settings, oidc_issuer=ISSUER, oidc_client_secret=SECRET,
                               dashboard_url="https://pcs.example.test:8443", admin_groups=("MLab PC Admins",),
                               ldap_url="ldaps://dc1.example.test")


@pytest.fixture
def directory() -> FakeDirectory:
    d = FakeDirectory()
    d.people["hesap-yonetici"] = Person("hesap-yonetici", "Deneme Hesap", None, accounts=True)
    return d


@pytest.fixture
def web(password_settings: Settings, world, auth, directory: FakeDirectory, clock, authelia: FakeAuthelia) -> TestClient:
    oidc = Oidc(password_settings, transport=httpx.MockTransport(authelia.handle))
    app = create_app(password_settings, world, auth, now=clock, directory=directory, oidc=oidc)
    return TestClient(app, base_url="https://pcs.example.test:8443", follow_redirects=False)


def test_the_teacher_program_may_open_authelia(web: TestClient) -> None:
    assert web.get("/api/manage/app").json() == {"origins": [ISSUER]}  # no session needed


def password_sign_in(web: TestClient, authelia: FakeAuthelia, username: str, amr=("pwd",), next_path="/accounts/", keep=None):
    return journey(web, "/api/manage/oidc/start?" + urlencode({"next": next_path, "direct": "1"}), username, amr, authelia, keep)


def asked_for_a_code(path: str = "/accounts/") -> str:
    return f"{ISSUER}/?" + urlencode({"kod": "1", "next": path})


def signed_out(problem: str) -> str:
    return f"{ISSUER}/logout?" + urlencode({"rd": f"https://pcs.example.test:8443/?giris={problem}"})


def test_a_teacher_signs_in_with_a_password_and_lands_where_they_were(web: TestClient, authelia: FakeAuthelia) -> None:
    assert web.get("/api/manage/login").json()["password"] is True  # no Windows sign-in: offer the button

    start = web.get("/api/manage/oidc/start", params={"next": "/rooms/"})
    location = urlparse(start.headers["location"])
    q = parse_qs(location.query)
    assert f"{location.scheme}://{location.netloc}{location.path}" == f"{ISSUER}/api/oidc/authorization"
    assert q["redirect_uri"] == ["https://pcs.example.test:8443/api/manage/oidc/callback"]
    assert q["client_id"] == ["mlab-dashboard"] and q["code_challenge_method"] == ["S256"]
    flow = start.headers["set-cookie"]
    assert "mlab_pcs_signin=" in flow and "SameSite=lax" in flow and "HttpOnly" in flow and "Secure" in flow

    code = authelia.authorize(start.headers["location"], "ogretmen1", ["pwd"])
    done = web.get("/api/manage/oidc/callback", params={"code": code, "state": q["state"][0]})
    assert done.status_code == 303 and done.headers["location"] == "/rooms/"
    assert "SameSite=lax" in done.headers["set-cookie"]
    me = web.get("/api/manage/me").json()
    assert (me["account"], me["role"]) == ("ogretmen1", "teacher")

    # The code was used: the same callback again gets nothing.
    again = web.get("/api/manage/oidc/callback", params={"code": code, "state": q["state"][0]})
    assert again.headers["location"] == "/?giris=failed"


def test_signing_out_of_a_password_session_ends_authelias_too(web: TestClient, authelia: FakeAuthelia) -> None:
    password_sign_in(web, authelia, "ogretmen1")
    out = web.post("/api/manage/logout").json()
    assert out["signout"] == f"{ISSUER}/logout?rd=https%3A%2F%2Fpcs.example.test%3A8443%2F"
    assert web.get("/api/manage/me").status_code == 401
    # A Windows sign-in has no Authelia session to end.
    web.get("/api/manage/login", headers={"Authorization": "Negotiate ogretmen1@AD.MLAB.TEST"})
    assert "signout" not in web.post("/api/manage/logout").json()


def test_whoever_turned_a_second_factor_on_needs_it(web: TestClient, authelia: FakeAuthelia, world) -> None:
    # Nobody has to have one (ADR 0026), admins included.
    assert password_sign_in(web, authelia, "bt-yonetici", amr=["pwd"]).headers["location"] == "/accounts/"
    web.cookies.clear()
    # A code used once marks the account, however the second factor was added; case doesn't matter.
    assert password_sign_in(web, authelia, "bt-yonetici", amr=["pwd", "otp", "mfa"]).headers["location"] == "/accounts/"
    assert world.second_factor("BT-Yonetici")
    web.cookies.clear()
    # Sent back for the code, which goes on to the same page; never to another site.
    assert password_sign_in(web, authelia, "bt-yonetici", amr=["pwd"]).headers["location"] == asked_for_a_code()
    assert web.get("/api/manage/me").status_code == 401
    assert password_sign_in(web, authelia, "bt-yonetici", amr=["pwd"], next_path="https://evil.example/").headers[
        "location"] == asked_for_a_code("/")
    assert web.get("/api/manage/me").status_code == 401
    # An admin took it off (a lost phone): Authelia still has it, and using it once more doesn't bring it back.
    world.set_second_factor("bt-yonetici", False)
    assert password_sign_in(web, authelia, "bt-yonetici", amr=["pwd", "otp", "mfa"]).headers["location"] == "/accounts/"
    assert not world.second_factor("bt-yonetici")
    web.cookies.clear()
    assert password_sign_in(web, authelia, "ogretmen1", amr=["pwd"]).headers["location"] == "/accounts/"


@pytest.fixture
def strict(password_settings: Settings, world, auth, directory: FakeDirectory, clock, authelia: FakeAuthelia) -> TestClient:
    s = dataclasses.replace(password_settings, oidc_mfa="admins")
    app = create_app(s, world, auth, now=clock, directory=directory,
                     oidc=Oidc(s, transport=httpx.MockTransport(authelia.handle)))
    return TestClient(app, base_url="https://pcs.example.test:8443", follow_redirects=False)


def test_a_server_can_still_ask_admins_for_one(strict: TestClient, authelia: FakeAuthelia) -> None:
    web = strict
    for account in ("bt-yonetici", "hesap-yonetici"):
        web.cookies.clear()
        refused = password_sign_in(web, authelia, account, amr=["pwd"])
        assert refused.headers["location"] == signed_out("mfa")
        assert web.get("/api/manage/me").status_code == 401
        signed = password_sign_in(web, authelia, account, amr=["pwd", "otp", "mfa"])
        assert signed.headers["location"] == "/accounts/"
        assert web.get("/api/manage/me").json()["account"] == account


def test_the_second_factor_setting(password_settings: Settings) -> None:
    for mfa, admin, teacher in (("admins", True, False), ("everyone", True, True), ("off", False, False)):
        s = dataclasses.replace(password_settings, oidc_mfa=mfa)
        assert (s.needs_second_factor(True), s.needs_second_factor(False)) == (admin, teacher)


def test_students_and_cancelled_sign_ins_get_no_session(web: TestClient, authelia: FakeAuthelia) -> None:
    # Refused after Authelia signed them in: its session ends too, so the next try can be someone else.
    assert password_sign_in(web, authelia, "25-1409").headers["location"] == signed_out("denied")
    assert password_sign_in(web, authelia, "nobody").headers["location"] == signed_out("denied")
    back = web.get("/api/manage/oidc/callback", params={"error": "access_denied", "state": "x"})
    assert back.headers["location"] == "/?giris=cancelled"
    assert web.get("/api/manage/me").status_code == 401


def test_a_callback_from_another_browser_or_a_forged_token_fails(web: TestClient, authelia: FakeAuthelia) -> None:
    # Another browser: the right state and code, but not the cookie that started it.
    start = web.get("/api/manage/oidc/start")
    code = authelia.authorize(start.headers["location"], "ogretmen1", ["pwd"])
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    web.cookies.clear()
    assert web.get("/api/manage/oidc/callback", params={"code": code, "state": state}).headers["location"] == \
        "/?giris=failed"

    # ID tokens that mustn't pass: another key, another audience, another nonce, expired.
    for bad in ({"signer": jwk.RSAKey.generate_key(2048, parameters={"kid": "k1"})}, {"aud": ["someone-else"]},
                {"nonce": "replayed"}, {"exp": int(time.time()) - 3600, "iat": int(time.time()) - 4000}):
        authelia.signer = bad.pop("signer", authelia.key)
        authelia.tamper = bad
        web.cookies.clear()
        assert password_sign_in(web, authelia, "ogretmen1").headers["location"] == "/?giris=failed", bad
    assert web.get("/api/manage/me").status_code == 401


def test_only_paths_on_this_site_are_returned_to() -> None:
    for evil in ("//evil.example/x", "https://evil.example", "/\\evil.example", "accounts", "", None, "/a\r\nb"):
        assert safe_next(evil) == "/"
    assert safe_next("/accounts/?tab=staff") == "/accounts/?tab=staff"


def test_without_authelia_there_is_no_password_button(client: TestClient) -> None:
    assert client.get("/api/manage/login").json()["password"] is False
    assert client.get("/api/manage/oidc/start", follow_redirects=False).status_code == 404


def test_settings_are_checked(password_settings: Settings) -> None:
    assert password_settings.dashboard_problems() == []
    bad = dataclasses.replace(password_settings, oidc_issuer="http://auth.example.test", oidc_client_secret="short",
                              oidc_mfa="sometimes", dashboard_url="")
    problems = " ".join(bad.dashboard_problems())
    for name in ("MLAB_PCS_OIDC_ISSUER", "MLAB_PCS_OIDC_CLIENT_SECRET", "MLAB_PCS_OIDC_MFA", "MLAB_PCS_DASHBOARD_URL"):
        assert name in problems
