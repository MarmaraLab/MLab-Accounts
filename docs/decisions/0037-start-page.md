# 0037: A start page with the apps an account may open

- Status: Proposed
- Date: 2026-12-28
- Builds on ADRs 0022 (public address), 0026 (own account), 0028 (connected apps) and 0036 (Windows sign-in).

## Context

- There are several places to go now: the dashboard, shared files and the connected apps, each at an address of its own. The
  domain itself (`<domain>`) shows nothing of ours.
- Wanted: one page at the domain that lists the apps an account may open, with pinned ones as square icons above the list.
- Who may open what is already decided in one place (`mlab_pcs/admission.py`). A second list would drift away from it.
- A cookie set for the domain would be sent to every site under it, ours or not (ADR 0022).
- Another site on the same machine may already answer for the domain.
- Options for where it lives:
  - **A connected app of its own.** One more program and one more login for what's a single page.
  - **A page inside the dashboard.** It would always be at the panel's address, and with its menu.
  - **A page the PC server serves at the domain.** Chosen.

## Decision

- **The PC server serves it**, built with the dashboard. `MLAB_HOME=true` turns it on (off by default, needs
  `MLAB_PUBLIC_WEB`).
- **Two addresses.** Outside: `https://<domain>`. Inside: `/ana/` at the dashboard's inside address, which needs no new DNS
  record, certificate or Kerberos name, and where the Windows sign-in works. The public one has ADR 0036's button to it.
- **The public address answers only what the page needs**, from a fixed list of paths. The rest of the dashboard isn't there.
- **The list comes from the rules that let people in** (`may_use_panel`, `may_use_apps`). An app with no public address isn't
  listed outside.
- **Its session is its own.** The cookie is for that one host. It doesn't open the dashboard, nor the dashboard's the start page.
  Opening an app goes through its own sign-in, which Authelia answers without asking again. Signing out of one ends the other.
- **Authelia gets a client for it, but no cookie domain.** One for `<domain>` would overlap the others. So Authelia's
  sign-out and code pages, which return only to addresses they know, come back through the dashboard's address
  (`/api/manage/start-page/return`), which leads to the start page and nowhere else.
- **Pins are kept on the server** (`pin` table: account, app, position), at most one row for each app. They're renamed and deleted with the
  account, and removed when someone no longer works here.
- **Icons are names from a short list** in the dashboard's code, an optional last field in `MLAB_APPS`. Without one, an app
  gets its title's first letter. No image is loaded from another address.
- **The nginx site is a file of its own**, apart from the dashboard's, so that copying the dashboard's never claims the domain.

## Consequences

- If another site answers for the domain, it has to give the name up first. nginx doesn't refuse two sites with one name: it
  warns and uses the first it read.
- `www.<domain>` isn't part of this.
- Someone signed in to Windows inside still types a password for connected apps, as before (ADR 0028).
- **Students are refused here, as in the dashboard.** Opening it to them needs:
  1. the student data question in ADR 0003 settled, since this is reached through the tunnel;
  2. an app that's meant for them, and a rule for each app in `admission.py` instead of one for all;
  3. Authelia's policy for this client (`dashboard_public`) and the start page's own sign-in letting students through;
  4. for apps that sign people in through Authelia directly, an ID other than the username, which is Authelia's `sub` and may
     later belong to someone else (ADR 0030);
  5. the hourly clean-up of pins, which now keeps only staff's.
