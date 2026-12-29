"""The start page (ADR 0037): the apps an account may open, at the domain itself, with the ones it pinned on top.

Who may open what is decided in admission.py, by the same functions that let them in, so nobody is shown an app
that would refuse them. At its public address this server answers only what the page needs."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urlencode

from mlab_pcs import admission, connected, handover
from mlab_pcs.config import Settings

PAGE = "/ana/"                      # the page's own path; at its public address it's at /
SESSION = admission.HOME_SITE       # its sessions, among the connected apps'
RETURN = "/api/manage/start-page/return"
PANEL, FILES = "panel", "files"     # no connected app can have these names either (Settings.dashboard_problems)

_PATHS = {"/", PAGE, "/icon.svg", "/api/manage/login", "/api/manage/logout", "/api/manage/me", "/api/manage/oidc/start",
          "/api/manage/oidc/callback", handover.ARRIVE, handover.GIVE, "/api/manage/start-page", "/api/manage/start-page/pins"}
_UNDER = ("/_next/static/", "/api/manage/photos/", "/api/manage/connected/")


def serves(path: str) -> bool:
    """Whether the start page's public address answers this path. Everything else is the dashboard's."""
    return path in _PATHS or (path.startswith(_UNDER) and ".." not in path)


@dataclass(frozen=True)
class App:
    id: str
    title: str
    icon: str    # a Lucide icon's name (apps/dashboard: features/start/icons.ts); empty: the title's first letter
    url: str

    def json(self) -> dict[str, Any]:
        return asdict(self)


def at_panel(settings: Settings, path: str, **more: str) -> str:
    """A page of the dashboard, from the start page's address: through the sign-in, which lets whoever is signed
    in here straight through (ADR 0039)."""
    return f"{settings.public_url}/api/manage/oidc/start?" + urlencode({"next": path} | more)


def apps(settings: Settings, role: str | None, accounts: bool, public: bool, home: bool, files: bool) -> list[App]:
    """What this account may open. `public`: from outside the school; `home`: at the start page's own address, where the
    dashboard is another site; `files`: sharing files is set up."""
    out: list[App] = []
    if admission.may_use_panel(role, accounts):
        def page(path: str) -> str:
            return at_panel(settings, path) if home else path
        out.append(App(PANEL, "Panel", "layout-dashboard", page("/")))
        if files:
            out.append(App(FILES, "Dosyalar", "folder", page("/files/")))
    out += [App(a.id, a.title, a.icon, connected.open_address(settings, a, public))
            for a in settings.connected if (a.public_url or not public) and admission.may_use_app(a, role, public)]
    return out
