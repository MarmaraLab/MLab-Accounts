"""One sign-in for the dashboard, the start page and the connected apps (ADR 0039), against fake Authelias. Synthetic accounts."""

import dataclasses
from urllib.parse import parse_qs, urlencode, urlparse

import pytest
from starlette.testclient import TestClient

from mlab_pcs import connected, handover
from mlab_pcs.handover import FLOW_SECONDS, TICKET_SECONDS, Handovers, Site

from browser import journey
from test_connected import DASHBOARD, at
from test_launcher import HOME, START
from test_manage import clock, sign_in, world  # noqa: F401 (fixtures)
from test_oidc import ISSUER, authelia, directory, password_settings  # noqa: F401
from test_public import AUTH, PANEL
from test_students import CLUBS, LAB, PRINT, app, logins, make, settings_  # noqa: F401

SIGN_IN = "/api/manage/oidc/start?next=%2F"
CODE = ("pwd", "otp", "mfa")


def check(browser: TestClient, address: str) -> int:
    return browser.get(f"{address}/_mlab/check").status_code


def asked(answer) -> bool:
    return "/api/oidc/authorization" in answer.headers["location"]


@pytest.mark.parametrize("first", [HOME, PANEL, PRINT.public_url, CLUBS.public_url])
def test_outside_one_sign_in_opens_everything(app, first) -> None:  # noqa: F811
    browser = at(app, first)
    start = "/_mlab/start" if "print" in first or "clubs" in first else SIGN_IN
    assert journey(browser, start, "ogretmen1").headers["location"] == "/"
    for address in (HOME, PANEL):
        assert journey(browser, address + SIGN_IN).headers["location"] == "/", address
        assert browser.get(f"{address}/api/manage/me").json()["account"] == "ogretmen1"
    for a in (PRINT, CLUBS, LAB):
        assert journey(browser, f"{a.public_url}/_mlab/start?next=/x%3Fy=1").headers["location"] == "/x?y=1"
        assert check(browser, a.public_url) == 204
    # The other side is another sign-in: its cookies are for other addresses.
    assert asked(journey(browser, f"{PRINT.url}/_mlab/start"))


def test_inside_a_windows_sign_in_opens_the_apps(app, world) -> None:  # noqa: F811
    world.set_second_factor("ogretmen1", True)    # which Windows doesn't ask for (ADR 0012)
    browser = at(app, DASHBOARD)
    sign_in(browser, "ogretmen1")
    for a in (PRINT, CLUBS):
        assert journey(browser, f"{a.url}/_mlab/start?next=/jobs").headers["location"] == "/jobs"
        assert check(browser, a.url) == 204
    assert "signout" not in browser.post("/api/manage/logout").json()
    assert (check(browser, PRINT.url), check(browser, CLUBS.url)) == (401, 401)


def test_a_student_goes_on_from_the_start_page(app) -> None:  # noqa: F811
    browser = at(app, HOME)
    journey(browser, SIGN_IN, "1409")
    assert journey(browser, f"{CLUBS.public_url}/_mlab/start").headers["location"] == "/" and check(browser, CLUBS.public_url) == 204
    for a in (LAB, PRINT):      # not open to them from outside
        refused = journey(browser, f"{a.public_url}/_mlab/start")
        assert refused.headers["location"] == "/?giris=app" and str(refused.url).startswith(HOME)
        assert check(browser, a.public_url) == 401
    assert asked(journey(browser, PANEL + SIGN_IN))      # the dashboard isn't theirs either
    assert browser.get(f"{PANEL}/api/manage/me").status_code == 401


def test_inside_a_student_goes_on_from_app_to_app(app) -> None:  # noqa: F811
    browser = at(app, CLUBS.url)
    assert journey(browser, "/_mlab/start", "1409", keep=True).headers["location"] == "/"
    seen: list[str] = []
    assert journey(browser, f"{LAB.url}/_mlab/start?next=/x", seen=seen).headers["location"] == "/x" and check(browser, LAB.url) == 204
    assert [urlparse(u).path for u in seen] == [handover.GIVE, connected.GIVE_APP, connected.ARRIVE, "/x"]
    assert asked(journey(browser, f"{PRINT.url}/_mlab/start"))     # not theirs, and their apps aren't asked
    # Only on the way that was started there, and only for a page being opened.
    state = parse_qs(urlparse(seen[1]).query)["state"][0]
    assert browser.get(f"{CLUBS.url}{connected.GIVE_APP}?state={state}").status_code == 404
    assert browser.get(f"{PRINT.url}{connected.GIVE_APP}?state=x").status_code == 404
    begun = browser.get(f"{LAB.url}/_mlab/start")
    state = parse_qs(urlparse(begun.headers["location"]).query)["state"][0]
    assert browser.get(f"{CLUBS.url}{connected.GIVE_APP}?state={state}", headers={"Sec-Fetch-Dest": "image"}).status_code == 403
    assert browser.get(f"{PRINT.url}{connected.GIVE_APP}?state={state}").status_code == 404
    # Another browser's flow gets a ticket that only works with that browser's cookie.
    other = at(app, LAB.url)
    ticket = browser.get(f"{CLUBS.url}{connected.GIVE_APP}?state={state}").headers["location"]
    assert "ticket=" in ticket and "giris=failed" in other.get(ticket).headers["location"]
    # Signing out of one ends the other.
    assert browser.get(f"{LAB.url}/_mlab/signout").status_code == 303
    assert (check(browser, CLUBS.url), check(browser, LAB.url)) == (401, 401)


def test_inside_a_student_signs_in_at_the_app(app) -> None:  # noqa: F811
    browser = at(app, CLUBS.url)
    first = journey(browser, "/_mlab/start")
    assert urlencode({"redirect_uri": CLUBS.url + connected.CALLBACK}) in first.headers["location"]
    assert journey(browser, "/_mlab/start", "1409").headers["location"] == "/" and check(browser, CLUBS.url) == 204
    # Staff who came that way are signed in at the dashboard, so the next app is open.
    teacher = at(app, CLUBS.url)
    assert journey(teacher, "/_mlab/start", "ogretmen1").headers["location"] == "/"
    assert check(teacher, CLUBS.url) == 204 and asked(journey(teacher, f"{PRINT.url}/_mlab/start")) is False


def test_the_rules_are_asked_again_on_the_way(app, make, settings_, world) -> None:  # noqa: F811
    account_admin = at(app, PANEL)
    journey(account_admin, SIGN_IN, "hesap-yonetici")
    assert journey(account_admin, f"{PRINT.public_url}/_mlab/start").headers["location"] == "/?giris=app"
    assert check(account_admin, PRINT.public_url) == 401
    # A sign-in here that must add a code first goes nowhere until then.
    app = make(dataclasses.replace(settings_, oidc_mfa="everyone"), second_factor=object())
    browser = at(app, PANEL)
    journey(browser, SIGN_IN, "ogretmen1")
    for where in (f"{PRINT.public_url}/_mlab/start", HOME + SIGN_IN):
        answer = journey(browser, where)
        assert answer.headers["location"] == "/account/" and str(answer.url).startswith(PANEL)
    assert check(browser, PRINT.public_url) == 401 and browser.get(HOME + START).status_code == 401


def test_a_quiet_look_comes_back_without_a_sign_in(app) -> None:  # noqa: F811
    browser = at(app, HOME)
    assert browser.get("/api/manage/login").json()["elsewhere"] is True
    assert browser.get(f"{DASHBOARD}/api/manage/login").json().get("elsewhere") is None
    looked = journey(browser, "/api/manage/oidc/start?" + urlencode({"next": "/?a=1", "quiet": "1"}))
    assert looked.headers["location"] == "/?a=1&giris=none"
    journey(browser, PANEL + SIGN_IN, "ogretmen1")
    assert journey(browser, "/api/manage/oidc/start?" + urlencode({"next": "/?a=1", "quiet": "1"})).headers["location"] == "/?a=1"
    assert browser.get("/api/manage/me").status_code == 200


# --- What a hand-over isn't good for ----------------------------------------------------------

def hand(browser: TestClient, start: str) -> str:
    """The address, ticket included, that a site which knows this browser sends it to."""
    go = browser.get(start).headers["location"]
    for _ in range(3):
        go = browser.get(go).headers["location"]
        if "ticket=" in go:
            return go
    raise AssertionError(go)


def test_a_ticket_works_once_in_the_browser_that_asked(app) -> None:  # noqa: F811
    browser, thief = at(app, PANEL), at(app, PANEL)
    journey(browser, SIGN_IN, "ogretmen1")
    stolen = hand(browser, f"{PRINT.public_url}/_mlab/start")
    assert "giris=failed" in thief.get(stolen).headers["location"] and check(thief, PRINT.public_url) == 401
    # The try used it up, and the browser it was for is asked to sign in, where it's known.
    assert "ticket" not in browser.get(stolen).headers["location"] and check(browser, PRINT.public_url) == 401
    mine = hand(browser, f"{PRINT.public_url}/_mlab/start")
    assert browser.get(mine).headers["location"] == "/" and check(browser, PRINT.public_url) == 204
    browser.cookies.clear()
    assert "giris=failed" in browser.get(mine).headers["location"]


def test_someone_elses_flow_gives_them_nothing(app) -> None:  # noqa: F811
    """A link made in the attacker's browser, opened in the victim's: the ticket stays in the victim's, which refuses it."""
    victim, attacker = at(app, PANEL), at(app, PANEL)
    journey(victim, SIGN_IN, "ogretmen1")
    link = attacker.get(f"{PRINT.public_url}/_mlab/start").headers["location"]
    assert "giris=failed" in journey(victim, link).headers["location"]
    state = parse_qs(urlparse(link).query)["state"][0]
    assert asked(journey(attacker, f"{PRINT.public_url}{connected.ARRIVE}?state={state}"))
    assert check(attacker, PRINT.public_url) == check(victim, PRINT.public_url) == 401


def test_a_ticket_is_for_one_app_and_side(app) -> None:  # noqa: F811
    browser = at(app, PANEL)
    journey(browser, SIGN_IN, "ogretmen1")
    for other in (CLUBS.public_url, PRINT.url):
        ticket = hand(browser, f"{PRINT.public_url}/_mlab/start")
        browser.get(ticket.replace(PRINT.public_url, other))
        assert check(browser, other) == 401
    inside = at(app, DASHBOARD)     # the inside dashboard isn't asked by a public app
    sign_in(inside, "ogretmen1")
    asked_at = inside.get(f"{PRINT.public_url}/_mlab/start").headers["location"].replace(HOME, DASHBOARD)
    assert inside.get(asked_at).headers["location"] == "/?giris=failed"


def test_it_leads_only_back_to_the_site_that_asked(app) -> None:  # noqa: F811
    browser = at(app, PANEL)
    journey(browser, SIGN_IN, "ogretmen1")
    for query in ("", "?state=x", "?state=x&next=https://evil.example/", "?next=//evil.example"):
        assert browser.get(handover.GIVE + query).headers["location"] == "/?giris=failed"
    for evil in ("https://evil.example/", "//evil.example", "/\\evil.example"):
        for start in (f"{PRINT.public_url}/_mlab/start?", f"{HOME}/api/manage/oidc/start?", "/api/manage/oidc/start?"):
            assert journey(browser, start + urlencode({"next": evil})).headers["location"] == "/", (start, evil)


def test_only_a_page_being_opened_is_handed_on(app) -> None:  # noqa: F811
    browser = at(app, PANEL)
    journey(browser, SIGN_IN, "ogretmen1")
    ask = browser.get(f"{CLUBS.public_url}/_mlab/start").headers["location"].replace(HOME, PANEL)
    for dest in ("iframe", "empty", "image"):
        assert browser.get(ask, headers={"Sec-Fetch-Dest": dest}).status_code == 403
    assert "ticket=" in browser.get(ask, headers={"Sec-Fetch-Dest": "document"}).headers["location"]


def test_signing_out_anywhere_is_everywhere_in_that_browser(app) -> None:  # noqa: F811
    for leave in (f"{HOME}/api/manage/logout", f"{PANEL}/api/manage/logout", f"{PRINT.public_url}/_mlab/signout"):
        browser = at(app, HOME)
        journey(browser, SIGN_IN, "ogretmen1")
        for go in (PANEL + SIGN_IN, f"{PRINT.public_url}/_mlab/start", f"{CLUBS.public_url}/_mlab/start"):
            journey(browser, go)
        assert (browser.get(leave) if "_mlab" in leave else browser.post(leave)).status_code in (200, 303)
        assert {check(browser, PRINT.public_url), check(browser, CLUBS.public_url), browser.get(HOME + START).status_code,
                browser.get(f"{PANEL}/api/manage/me").status_code} == {401}, leave


def test_with_a_code_the_way_back_goes_on(app, world) -> None:  # noqa: F811
    world.set_second_factor("ogretmen1", True)
    browser = at(app, PRINT.public_url)
    sent = journey(browser, "/_mlab/start?next=/jobs", "ogretmen1").headers["location"]
    assert sent.startswith(f"{AUTH}/?kod=1")
    back = parse_qs(urlparse(sent).query)["next"][0]
    done = journey(browser, f"{PANEL}/api/manage/oidc/start?" + urlencode({"next": back}), "ogretmen1", CODE)
    assert done.headers["location"] == "/jobs" and check(browser, PRINT.public_url) == 204
    assert browser.get(HOME + START).status_code == 200     # signed in at both on the way


# --- The parts --------------------------------------------------------------------------------

def test_flows_and_tickets_run_out() -> None:
    t = [0.0]
    h, app_, panel = Handovers(clock=lambda: t[0]), Site("print", True), Site("", True)
    state = h.begin(app_, "/", [panel])
    assert h.finish(state, None, app_) is None and h.finish(state, "x", app_) is None and h.finish(state, state, panel) is None
    ticket = h.give(state, app_, "d1")
    t[0] = TICKET_SECONDS
    assert h.take(ticket, state, app_) is None
    ticket = h.give(state, app_, "d1")
    assert h.take(ticket, "other", app_) is None and h.take(ticket, state, app_) is None    # one try
    t[0] = FLOW_SECONDS
    assert h.flow(state) is None and h.finish(state, state, app_) is None


def test_the_promise_to_stay_signed_in_counts_once() -> None:
    h = Handovers(clock=lambda: 0.0)
    word = h.promise(True)
    assert h.promise(False) == "" and h.promised(word) and not h.promised(word) and not h.promised("x") and not h.promised(None)
