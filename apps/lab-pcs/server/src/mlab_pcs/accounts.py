"""The dashboard's Accounts section (ADR 0010): passed on to the registry's web service.

The PC server signs the user in; the registry, which holds the rights to change AD, decides what they
may do there from what this server says they are: `accounts` for account admins, `reset` for anyone
signed in (teachers, lab PC admins and account admins may reset a student's password). A shared token
proves the request came from here. The registry listens on this machine only.
"""

from __future__ import annotations

import logging
import re

import httpx2 as httpx
from starlette.requests import Request
from starlette.responses import Response

from mlab_pcs.config import Settings
from mlab_pcs.db import WebSession

log = logging.getLogger(__name__)
# httpx2 logs each request's URL at INFO: searches would put student names in the log.
logging.getLogger("httpx2").setLevel(logging.WARNING)

MAX_BODY = 10 * 1024 * 1024 + 64 * 1024  # an import file of up to 10 MB; the registry checks it too
TIMEOUT = 600.0                           # a whole school's import, each account made in AD
_PATH = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]*(/[A-Za-z0-9_-][A-Za-z0-9._-]*)*")
_PASSED_BACK = ("content-type",)


def rights(session: WebSession) -> list[str]:
    can = ["reset"] if session.role or session.accounts else []
    return [*can, "accounts"] if session.accounts else can


class Proxy:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None):
        self.settings = settings
        self.transport = transport

    async def __call__(self, request: Request, session: WebSession) -> Response:
        from mlab_pcs.manage import error

        if not self.settings.accounts_on:
            return error("the Accounts section isn't set up: name MLAB_PCS_REGISTRY_URL", 503)
        path = request.path_params["path"]
        if not _PATH.fullmatch(path) or "/../" in f"/{path}/":
            return error("no such page", 404)
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_BODY:
                return error("the file is over 10 MB", 413)
        url = f"{self.settings.registry_url}/api/accounts/{path}"
        headers = {
            "Authorization": f"Bearer {self.settings.registry_token}",
            "X-MLab-User": session.account,
            "X-MLab-Can": ",".join(rights(session)),
        }
        if content_type := request.headers.get("content-type"):
            headers["Content-Type"] = content_type
        try:
            async with httpx.AsyncClient(transport=self.transport, timeout=TIMEOUT) as client:
                answer = await client.request(request.method, url, params=request.url.query or None,
                                              content=bytes(body), headers=headers)
        except httpx.TimeoutException:
            log.error("Registry service: no answer to %s %s in %.0f s", request.method, path, TIMEOUT)
            return error("the registry service didn't answer in time; check the change history before trying again",
                         504)
        except httpx.HTTPError as e:
            log.error("Registry service unreachable: %s", e)
            return error("the registry service isn't running (mlab-registry serve)", 502)
        if answer.status_code == 401:  # the tokens differ: a setup fault, not the user's
            log.error("The registry service refused this server: MLAB_PCS_REGISTRY_TOKEN and "
                      "MLAB_REGISTRY_TOKEN differ")
            return error("the registry service refused this server (its token is wrong)", 502)
        return Response(answer.content, status_code=answer.status_code,
                        headers={k: v for k, v in answer.headers.items() if k.lower() in _PASSED_BACK})
