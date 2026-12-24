# 0024: Our own sign-in page in front of Authelia

- Status: Accepted
- Date: 2026-12-24

## Context

- Password sign-in (ADR 0012) shows Authelia's page. Its logo, texts and light or dark theme can be changed,
  the rest can't, so it doesn't look like the dashboard.
- Accounts start with a temporary password from a slip, and AD doesn't let anyone sign in with one over
  LDAP, which is how Authelia checks. Until now it could only be changed at a school PC. Someone who only uses the
  dashboard, from home or their own laptop, couldn't get in at all.
- Nobody could change their own password in the dashboard either.
- Options: a theme inside Authelia (there's none beyond the above), a fork of its web code (ours to update with
  every release), another sign-in server (heavier, and Authelia works), or our own page that uses Authelia's API.

## Decision

- **Our page answers at Authelia's address, Authelia does the work.** The page asks for the username, the
  password and the 6-digit code, and hands them to Authelia's own API from the browser. Authelia still
  checks them, bans after 5 wrong passwords, keeps the session and does OIDC. The page is part of the dashboard's
  project and build (`/giris/`), served by the PC server.
- **A small nginx (`signin`) takes over port 9091** and does TLS there. Authelia moves to the loopback
  (`127.0.0.1:9092`). nginx sends `/` and the page's files to the PC server and everything else to Authelia.
  Addresses, certificates, cookies and the site for outside (ADR 0022) stay as they are.
- **Authelia's page stays as the way back.** nginx shows it when the PC server doesn't answer, and at any
  time with `/?authelia=1`. Adding a second factor, and signing in with a security key, still happen on Authelia's
  own pages.
- **A temporary password is changed on the sign-in page.** Any other password is changed from the dashboard's user
  menu. The PC server does it over Kerberos' password-change service with the user's current password, through MIT
  krb5: AD still accepts a temporary one there. It uses no rights of its own, so it can't set a password
  without knowing the current one.
- **It isn't an easier door to guess at than Authelia:**
  - 5 tries in 2 minutes block the account there for 10, counted before the password is checked.
  - nginx lets one address send 30 passwords or codes a minute.
  - An unknown account and a wrong password get the same answer after the same time.
  - The sign-in page's request only replaces temporary passwords, and gives no session: signing in, with a code where
    one is needed, comes after it. From outside the school it works for staff only, as sign-in does.
- **Neither password is logged or stored.** "Own password changed" and the account are recorded in Değişiklikler.

## Consequences

- One more container, about 4 MB of RAM. The PC server's image builds a few minutes longer the first time (MIT krb5's
  Python library has no ready-made Linux build).
- Tested on the test server (2026-12-24), inside and through the outside addresses.
- nginx is now in the way of every password sign-in. It has no state and one short file, and Compose restarts it.
- The page uses Authelia's internal API (`/api/state`, `/api/firstfactor`, `/api/secondfactor/totp`, `/api/user/info`,
  `/api/logout`), which isn't promised to stay the same. Authelia's version is pinned: with every update, sign in
  once with a code before it goes to the school. If the page breaks, `/?authelia=1` still works.
- The two limits are separate, so someone guessing gets 5 tries at each. The page also asks both about a
  wrong password, so 5 wrong ones there block both.
- nginx replaces the visitor's address and host name that a request claims, except from this machine. Before, a
  PC on the LAN could claim any address towards Authelia.
- The temporary password is accepted until it's changed, now from outside the school too, for staff. A slip in the
  wrong hands was already enough at a school PC. A second factor, needed outside, still has to be added first.
