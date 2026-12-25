# 0028: Other apps behind our sign-in

- Status: Proposed
- Date: 2026-12-25

## Context

- Other systems are meant to sign in through this one (CLAUDE.md). The first is a print queue for the lab's 3D printers, in a
  repository of its own. It has no accounts: it believes a header that names the signed-in member of staff.
- Authelia alone can't decide who comes in. It lets a password through, and the PC server asks for the second factor from
  whoever turned one on (ADR 0026). An app that is Authelia's client by itself would skip that, and would have to read
  roles too.
- Options:
  - **each app does OIDC itself**: every app repeats the code, the second-factor rule and the role check;
  - **Authelia's own proxy mode**: the same gap with the second factor, and a cookie for the whole domain, which the browser
    would send to every other site under it (ADR 0022 avoided that);
  - **the PC server as the door**, asked by the nginx that's already in front of Authelia.

## Decision

- **The PC server is the door.** For each request to an app, nginx asks it who this is (`auth_request`), then passes the
  request on with `X-MLab-User`, `X-MLab-Role` and `X-MLab-Name` (percent-encoded). nginx always sets these itself, so a
  visitor can't. The app needs no sign-in code.
- **One line in `deploy/.env` per app**: `MLAB_APPS="name|Title|port|open paths"`. `bootstrap.sh` makes the rest: the name in
  DNS, a certificate, the clients in Authelia, nginx's part and the firewall's port.
- **Each app has a subdomain**: `https://<name>.ad.<domain>:8444` inside the school, and with `MLAB_PUBLIC_WEB`
  `https://<name>.<domain>` outside.
- **The same sign-in as the dashboard's** (ADR 0012), with a client in Authelia for each app and side. Someone already signed
  in there goes straight through. The second factor is asked for by the same rule, and roles come from AD.
- **For teachers and lab admins.** Students and those who only manage accounts are sent away. Students need a decision of
  their own: which apps, and whether from outside.
- **A session is for one app and one address,** lasts an hour like the dashboard's, and then renews itself while Authelia
  still knows the user. The dashboard's cookie doesn't open an app, nor the other way round.
- **An app never gets the cookies that prove who someone is**: nginx takes out Authelia's, which inside the school is sent to
  every name under the realm, and the app's session with the PC server.
- **Signing out of an app signs out everywhere**; signing out of the dashboard ends the apps' sessions too. So do a changed
  password and "end sessions" in Sunucu işlemleri.
- **Open paths** need no sign-in, for programs that can't do one. The app must check those requests itself.
- **The dashboard's menu lists the apps** for whoever may open them.
- **Apps run in containers of their own**, from their own repositories, on a port of the loopback.

## Consequences

- An app believes whoever reaches its port. It must listen on the loopback only, and everyone with a shell on the server can
  pretend to be anyone there.
- While the PC server is down or restarting, the apps are closed as well.
- On school PCs, apps ask for the password: the Windows sign-in works only for the dashboard so far.
- An app on a subdomain counts as the same site as the dashboard for cookies. The dashboard's changes need a header
  another address can't send, so a broken app can't act there as the visitor.
- An app that keeps names or files of students is one more place with personal data, to be backed up and deleted by its own
  rules. Our backup doesn't cover it.
- WebSockets don't pass yet: no app needs them.
- Cloudflare refuses uploads over 100 MB on its free plan, so larger files work only inside the school.

## Tested

In a VM, in a real browser, with the print queue as the app, inside and through the stand-in for the tunnel (2026-12-25). Not through
Cloudflare.

- A teacher opened a page of the app, signed in, and landed on that page. The dashboard then opened without a password, its menu
  led back to the app, and an upload of a print file worked.
- An admin with a second factor was asked for the code, then returned to the page they wanted. A student was refused.
- Without a session: pages go to the sign-in, pictures get a 401, `X-MLab-User` sent by the visitor changes nothing, `..` in an open
  path doesn't lead out of it, and the agents' API isn't there.
- The app received the name and role, and neither of the two cookies.
- Signing out of the app closed the dashboard too.
