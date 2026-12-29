"""One sign-in for the dashboard, the start page and the connected apps (ADR 0039).

Each site has a cookie of its own, which opens nothing else. Instead of asking for the password again, a site without
one asks the sites where people sign in (the dashboard, and outside the start page too) whether they know this browser:

1. the site starts a flow: a random `state`, kept here with where the visitor was going, and in a cookie of that site;
2. the browser goes to a site that may know them. It finds the flow by its state, so it can send them nowhere but back
   to the site that started it. If they may come in there (admission.py), they take a ticket along;
3. the first site takes the ticket once, only with the state in its own cookie, and gives them a cookie of its own.

Someone else's ticket or address is no use: the cookie doesn't match, and the ticket is gone after one try or a minute."""

from __future__ import annotations

import hmac
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field

FLOW_SECONDS = 600
TICKET_SECONDS = 60
SIGN_IN_SECONDS = 600     # from the password (or the code, or the passkey) at Authelia to the sign-in here
MOST = 2000              # of each at once; the oldest go first

GIVE = "/api/manage/handover"          # where a site asks: at the dashboard's and the start page's address
ARRIVE = "/api/manage/oidc/arrive"     # where those two get their answer; a connected app's is connected.ARRIVE


def cookie(state: str) -> str:
    """The cookie a flow's state goes in. One for each: several tabs may be on their way at once."""
    return f"__Host-mlab_go_{state[:8]}"


@dataclass(frozen=True)
class Site:
    name: str          # a session's `app`: empty for the dashboard, launcher.SESSION, or a connected app's id
    public: bool


@dataclass
class Flow:
    site: Site
    next: str
    ask: list[Site]    # who hasn't been asked yet
    quiet: bool        # come back without a sign-in if nobody knows them
    keep: bool         # what they chose at a sign-in on the way here
    until: float


@dataclass(frozen=True)
class Ticket:
    state: str
    site: Site
    device: str
    until: float


@dataclass
class Handovers:
    clock: Callable[[], float] = time.monotonic
    wall: Callable[[], float] = time.time       # Authelia's times are by the calendar
    flows: dict[str, Flow] = field(default_factory=dict)
    tickets: dict[str, Ticket] = field(default_factory=dict)
    keeps: dict[str, float] = field(default_factory=dict)
    spent: dict[tuple[str, int], float] = field(default_factory=dict)

    def begin(self, site: Site, path: str, ask: list[Site], quiet: bool = False, keep: bool = False) -> str:
        now = self.clock()
        self.flows = _room({s: f for s, f in self.flows.items() if f.until > now})
        state = secrets.token_urlsafe(32)
        self.flows[state] = Flow(site, path, list(ask), quiet, keep, now + FLOW_SECONDS)
        return state

    def flow(self, state: str) -> Flow | None:
        found = self.flows.get(state)
        return found if found and found.until > self.clock() else None

    def finish(self, state: str, bound: str | None, site: Site) -> Flow | None:
        """The flow, if this browser started it at this site. Once."""
        found = self.flow(state)
        if found is None or found.site != site or not bound or not hmac.compare_digest(state.encode(), bound.encode()):
            return None
        return self.flows.pop(state)

    def give(self, state: str, site: Site, device: str) -> str:
        now = self.clock()
        self.tickets = _room({t: k for t, k in self.tickets.items() if k.until > now})
        ticket = secrets.token_urlsafe(32)
        self.tickets[ticket] = Ticket(state, site, device, now + TICKET_SECONDS)
        return ticket

    def take(self, ticket: str, state: str, site: Site) -> str | None:
        """The device it was given for. The ticket is gone, whatever the answer."""
        found = self.tickets.pop(ticket, None)
        return found.device if found and found.until > self.clock() and found.state == state and found.site == site else None

    # Authelia keeps knowing a browser for up to an hour and can't be told to stop. So what someone gave it counts for one
    # sign-in here: a device that was removed, or whose sessions were ended, doesn't come back in without being asked.

    def fresh(self, account: str, at: int) -> bool:
        return self.wall() - at < SIGN_IN_SECONDS and (account.lower(), at) not in self.spent

    def spend(self, account: str, at: int) -> bool:
        """False: it was used already, by another request at the same time."""
        if not self.fresh(account, at):
            return False
        now = self.wall()
        self.spent = {key: until for key, until in self.spent.items() if until > now}
        self.spent[account.lower(), at] = at + SIGN_IN_SECONDS
        return True

    # A sign-in can take two trips to Authelia (for the code, or through an app). The choice to stay signed in goes along
    # as a random word that only this server can make, so that no link can choose it for someone.

    def promise(self, keep: bool) -> str:
        if not keep:
            return ""
        now = self.clock()
        self.keeps = _room({k: until for k, until in self.keeps.items() if until > now})
        word = secrets.token_urlsafe(16)
        self.keeps[word] = now + FLOW_SECONDS
        return word

    def promised(self, word: str | None) -> bool:
        return self.keeps.pop(word or "", 0.0) > self.clock()


def _room(entries: dict) -> dict:
    while len(entries) >= MOST:
        del entries[next(iter(entries))]
    return entries
