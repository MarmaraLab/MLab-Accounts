"""A browser for the sign-in tests: one cookie jar for every address, and Authelia's part played by the fakes."""

from urllib.parse import parse_qs, urljoin, urlparse

# What isn't a page: the browser goes on by itself.
_ON = ("/_mlab/start", "/_mlab/handover", "/_mlab/arrive", "/_mlab/callback", "/api/manage/handover", "/api/manage/oidc/", "/api/manage/connected/",
       "/api/manage/start-page/return")


def journey(browser, path, username=None, amr=("pwd",), fake=None, keep=None, headers=None, seen=None):
    """Opens `path` and follows it until a page: the answer that leads there. At Authelia they sign in as `username`, or
    stop there if it's None. The fakes are found by client in app.state.fakes, else it's `fake`."""
    fakes = getattr(browser.app.state, "fakes", {})
    url = urljoin(str(browser.base_url), path)
    for _ in range(20):
        answer = browser.get(url, headers=headers)
        headers = None
        if answer.status_code != 303:
            return answer
        to = urljoin(url, answer.headers["location"])
        if seen is not None:
            seen.append(to)
        parts = urlparse(to)
        if parts.path == "/api/oidc/authorization":
            if username is None:
                return answer
            q = {k: v[0] for k, v in parse_qs(parts.query).items()}
            if keep is not None:
                told = browser.post(f"{parts.scheme}://{parts.netloc}/api/signin/keep", json={"state": q["state"], "keep": keep},
                                    headers={"X-MLab-Dashboard": "1"})
                assert told.json() == {"ok": True}, told.text
            code = fakes.get(q["client_id"], fake).authorize(to, username, list(amr))
            url = f"{q['redirect_uri']}?code={code}&state={q['state']}"
        elif parts.path.startswith(_ON):
            url = to
        else:
            return answer
    raise AssertionError(f"it never ends: {to}")
