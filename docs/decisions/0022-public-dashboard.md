# 0022: The dashboard from outside the school, through a tunnel and nginx

- Status: Accepted
- Date: 2026-12-24

## Context

- Teachers and admins want to use the dashboard from home. ADR 0003 chose Cloudflare Tunnel for that:
  the server dials out, so nothing is opened at the school.
- The school's server already has a tunnel and nginx, run by someone else. The tunnel hands every name under
  the domain to nginx on the loopback.
- Our sign-in knows one address (ADR 0012): `pcs.ad.<domain>:8443` and `auth.ad.<domain>:9091`. Those names must
  keep working for school PCs, whose agents use them, and they must stay private.
- The dashboard can install software on every PC and reset passwords. At a public address, anyone can try
  passwords.

## Decision

- **Two public names, `panel.<domain>` and `auth.<domain>`**, next to the internal ones. One switch,
  `MLAB_PUBLIC_WEB` in `deploy/.env`, off by default. Off, nothing changes.
- **We write nginx's site file and don't install it.** `bootstrap.sh` puts it in
  `/var/lib/mlab/config/nginx-mlab.conf`; whoever runs nginx links it in. We don't run the tunnel either.
- **The PC server treats the public name as a second side** (by the `Host` header, which nginx sets itself):
  - Password sign-in only: Windows tickets are ignored.
  - **A second factor for everyone**, teachers included. Authelia asks for it and the PC server checks it.
  - The agents' API answers 404, in nginx and again in the server.
- **Its own client in Authelia** (`mlab-dashboard-public`), for the three staff groups only. Students are
  refused there.
- **Narrow cookies.** Authelia's session cookie belongs to `auth.<domain>` alone. On `<domain>`, the browser would
  send it to every other site under the domain.
- **The PC server asks Authelia at its internal address**, naming the public one in `X-Forwarded-Host`, so a
  sign-in doesn't depend on the internet for that part.
- **The visitor's address** comes from `CF-Connecting-IP`. nginx listens on the loopback only and replaces any
  `X-Forwarded-For` the visitor sent.
- **HTTPS only:** Cloudflare also serves plain `http://` unless told otherwise, so nginx sends those visitors to
  `https://`.
- **Against guessing:** Authelia blocks an account for 10 minutes after 5 wrong passwords, and nginx limits one
  address to 30 tries a minute.

## Consequences

- **Cloudflare can read everything that passes, passwords included.** ADR 0003's question is still open: no real
  students' data until the school has settled it. The switch is off until then.
- **Anyone who knows a username can block its password sign-in**, inside the school too, 10 minutes at a time.
  Windows sign-in isn't affected: AD's own lockout is off (Samba's default), so nobody outside can lock a
  student out of the PCs. Authelia's block is then the only one, whatever ADR 0012 says about AD's.
- **A second factor must be set up first**, and Authelia's one-time code for that is still read on the server
  (ADR 0012). Until there's a better way, each teacher needs IT once.
- The site under the public names depends on a tunnel and an nginx that aren't ours. If they stop, only outside
  access stops.
- `MLAB_WEB_SUBNETS` and the planned Let's Encrypt names on the LAN (ADR 0012) use the same two names. If those are
  built, the DC has to answer them with the internal address inside the school.

## Tested

On a test server, with nginx, a stand-in for Cloudflare and a real browser (2026-12-24):

- An admin signed in with a password and a code, used the dashboard, signed out and was asked for the password again.
- A student was refused and could then try another account.
- Other names under the domain still reached the other nginx site.
- The agents' API gave 404, also with `//` and `%61` in the path.
- A made-up `X-Forwarded-For` was ignored; the ban and the limit worked.
- A lab PC's thumbnail and live screen came through without waiting.
- Pages loaded with no errors in the browser's console.

Through Cloudflare, on the real server (2026-12-24): the pages, the refusals, the redirect from `http://` and the
other site under the domain. Not tested there: live screens.
