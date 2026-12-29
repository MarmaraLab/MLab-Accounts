"""Password sign-in for the dashboard, through Authelia's OIDC (ADR 0012).

School PCs sign in with Kerberos. Any other device on the network goes to Authelia, which checks the
AD username and password (and a second factor where its policy asks), then sends the browser back
here with a code. This module turns that code into the signed-in username:
- The code is swapped for tokens directly with Authelia, over TLS, with the client's secret and
  the PKCE verifier (RFC 7636): a code copied from the address bar is useless to anyone else.
- The ID token's signature and claims (issuer, audience, expiry, nonce) are checked with joserfc.
- The username comes from the userinfo endpoint, for the same subject.

The caller reads the user's roles from AD itself, as for Kerberos: Authelia's groups claim is not
trusted for roles. This server never sees the password.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlencode

import httpx2 as httpx
from joserfc import jwk, jwt
from joserfc.errors import JoseError

from mlab_pcs.config import Settings

log = logging.getLogger(__name__)

CALLBACK = "/api/manage/oidc/callback"
FLOW_SECONDS = 600          # from the button to coming back, password and second factor included
MAX_FLOWS = 1000            # sign-ins under way at once; the oldest go first
ALGORITHMS = ["RS256", "PS256", "ES256", "EdDSA"]  # asymmetric only: no HMAC with a public key
LEEWAY = 60                 # clock difference allowed, in seconds


class OidcError(Exception):
    """A sign-in that can't finish. The message is for the log, not the user."""


@dataclass
class Flow:
    nonce: str
    verifier: str
    next: str
    expires: float
    keep: bool = False   # stay signed in on this device (ADR 0039)


@dataclass(frozen=True)
class SignedIn:
    username: str
    second_factor: bool   # Authelia says the user gave a second factor ("mfa" in amr)
    passkey: bool = False   # a passkey, instead of the password (ADR 0039)
    verified: bool = False  # which asked for their finger, face or PIN
    at: int = 0             # when they gave Authelia the last of it (auth_time)
    keep: bool = False    # they asked to stay signed in on this device


def safe_next(path: str | None) -> str:
    """A path on this site to return to: never another site (`//host`, `/\\host`, a scheme)."""
    if not path or not path.startswith("/") or path.startswith(("//", "/\\")) or any(c in path for c in "\r\n\\"):
        return "/"
    return path


class Oidc:
    def __init__(self, settings: Settings, transport: Any = None, now: Callable[[], float] = time.time,
                 callback: str = CALLBACK):
        self.settings = settings
        self.transport = transport
        self.now = now
        self.redirect_uri = settings.dashboard_url + callback
        self.flows: dict[str, Flow] = {}
        self._discovery: dict[str, Any] | None = None
        self._keys: jwk.KeySet | None = None

    # --- Starting -------------------------------------------------------------------------

    async def start(self, next_path: str | None, keep: bool = False) -> tuple[str, str]:
        """The address to send the browser to, and the state to bind to it with a cookie."""
        about = await self._about()
        moment = self.now()
        for state in [s for s, f in self.flows.items() if f.expires < moment]:
            del self.flows[state]
        while len(self.flows) >= MAX_FLOWS:
            del self.flows[next(iter(self.flows))]
        state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
        self.flows[state] = Flow(nonce, verifier, safe_next(next_path), moment + FLOW_SECONDS, keep)
        # RFC 7636 4.2: the S256 challenge is base64url(SHA-256(verifier)), without padding.
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        query = urlencode({
            "response_type": "code", "client_id": self.settings.oidc_client_id, "redirect_uri": self.redirect_uri,
            "scope": "openid profile", "state": state, "nonce": nonce,
            "code_challenge": challenge, "code_challenge_method": "S256",
        })
        return f"{about['authorization_endpoint']}?{query}", state

    def keep(self, state: str, keep: bool) -> bool:
        """The sign-in page's choice to stay signed in, for a sign-in under way. False: it isn't one of these."""
        if (flow := self.flows.get(state)) is None:
            return False
        flow.keep = keep
        return True

    # --- Finishing ------------------------------------------------------------------------

    async def finish(self, state: str, bound_state: str | None, code: str) -> tuple[SignedIn, str]:
        """Checks the browser came back from the flow it started, and returns who signed in and
        where they were going."""
        if not bound_state or not hmac.compare_digest(state.encode(), bound_state.encode()):
            raise OidcError("state doesn't match this browser's cookie")
        flow = self.flows.pop(state, None)
        if flow is None or flow.expires < self.now():
            raise OidcError("unknown or expired sign-in")
        about = await self._about()
        tokens = await self._post(about["token_endpoint"], {
            "grant_type": "authorization_code", "code": code, "redirect_uri": self.redirect_uri,
            "code_verifier": flow.verifier,
        })
        id_token, access_token = tokens.get("id_token"), tokens.get("access_token")
        if not isinstance(id_token, str) or not isinstance(access_token, str):
            raise OidcError("token endpoint returned no ID token or access token")
        claims = await self._check(id_token, about, flow.nonce)
        info = await self._get(about["userinfo_endpoint"], access_token)
        if info.get("sub") != claims["sub"]:
            raise OidcError("userinfo is for another subject")
        username = info.get("preferred_username")
        if not isinstance(username, str) or not username:
            raise OidcError("userinfo has no preferred_username")
        # RFC 8176: pop is a key, pin what Authelia writes when the device checked who holds it.
        amr = claims.get("amr") if isinstance(claims.get("amr"), list) else []
        return SignedIn(username, "mfa" in amr, "pop" in amr and "pwd" not in amr, "pin" in amr,
                        int(claims["auth_time"]), flow.keep), flow.next

    async def _check(self, id_token: str, about: dict[str, Any], nonce: str) -> dict[str, Any]:
        registry = jwt.JWTClaimsRegistry(
            now=lambda: int(self.now()), leeway=LEEWAY,
            iss={"essential": True, "value": about["issuer"]},
            aud={"essential": True, "value": self.settings.oidc_client_id},
            sub={"essential": True}, exp={"essential": True}, iat={"essential": True}, auth_time={"essential": True},
            nonce={"essential": True, "value": nonce},
        )
        for fresh in (False, True):  # a key we don't know: Authelia may have rotated them
            try:
                token = jwt.decode(id_token, await self._key_set(about, fresh), algorithms=ALGORITHMS)
                registry.validate(token.claims)
                return dict(token.claims)
            except (JoseError, ValueError) as e:
                if fresh:
                    raise OidcError(f"ID token rejected: {type(e).__name__}: {e}") from None
        raise AssertionError("unreachable")

    # --- Talking to Authelia --------------------------------------------------------------

    def _inside(self, url: str) -> tuple[str, dict[str, str]]:
        """Authelia's public address goes through the internet and back. This server asks the same
        Authelia at its own address, naming the public one as the proxy in front of it does."""
        issuer, via = self.settings.oidc_issuer.rstrip("/"), self.settings.oidc_via.rstrip("/")
        if not via:
            return url, {}
        if not url.startswith(issuer + "/"):
            raise OidcError(f"{url} isn't at {issuer}")
        return via + url[len(issuer):], {"X-Forwarded-Proto": "https", "X-Forwarded-Host": issuer.removeprefix("https://")}

    def _client(self) -> httpx.AsyncClient:
        verify: Any = self.settings.oidc_ca_file or True
        return httpx.AsyncClient(transport=self.transport, verify=verify, timeout=10.0)

    async def _about(self) -> dict[str, Any]:
        if self._discovery is None:
            url = self.settings.oidc_issuer.rstrip("/") + "/.well-known/openid-configuration"
            about = await self._get(url)
            if about.get("issuer") != self.settings.oidc_issuer.rstrip("/"):
                raise OidcError(f"discovery names another issuer: {about.get('issuer')!r}")
            missing = [k for k in ("authorization_endpoint", "token_endpoint", "userinfo_endpoint", "jwks_uri")
                       if not isinstance(about.get(k), str)]
            if missing:
                raise OidcError(f"discovery lacks {', '.join(missing)}")
            self._discovery = about
        return self._discovery

    async def _key_set(self, about: dict[str, Any], fresh: bool) -> jwk.KeySet:
        if self._keys is None or fresh:
            self._keys = jwk.KeySet.import_key_set(await self._get(about["jwks_uri"]))
        return self._keys

    async def _get(self, url: str, bearer: str | None = None) -> dict[str, Any]:
        to, headers = self._inside(url)
        if bearer:
            headers["Authorization"] = f"Bearer {bearer}"
        try:
            async with self._client() as client:
                answer = await client.get(to, headers=headers)
        except httpx.HTTPError as e:
            raise OidcError(f"GET {url}: {type(e).__name__}: {e}") from None
        return self._json(answer, url)

    async def _post(self, url: str, form: dict[str, str]) -> dict[str, Any]:
        auth = (self.settings.oidc_client_id, self.settings.oidc_client_secret)
        to, headers = self._inside(url)
        try:
            async with self._client() as client:
                answer = await client.post(to, data=form, auth=auth, headers=headers)
        except httpx.HTTPError as e:
            raise OidcError(f"POST {url}: {type(e).__name__}: {e}") from None
        return self._json(answer, url)

    @staticmethod
    def _json(answer: Any, url: str) -> dict[str, Any]:
        try:
            body = answer.json()
        except ValueError:
            body = None
        if answer.status_code != 200 or not isinstance(body, dict):
            reason = body.get("error_description") or body.get("error") if isinstance(body, dict) else None
            raise OidcError(f"{url}: HTTP {answer.status_code}{f' ({reason})' if reason else ''}")
        return body
