# 0036: Windows sign-in from the dashboard's public address

- Status: Proposed
- Date: 2026-12-28
- Adds to ADR 0022, and changes one point of it: the inside address is no longer kept private.

## Context

- Staff signed in to a school PC get into the dashboard without typing anything, but only at its inside address
  (`pcs.ad.<domain>:8443`, ADR 0009). The address people remember is the public one, which asks for a password (ADR 0022).
- Options:
  - **Windows sign-in at the public address.** Tickets would pass through the tunnel's operator, and a session made with one
    skips the second factor. ADR 0022 refused it.
  - **The agent asks the server for a sign-in link.** It can only prove which PC it is, so a PC's administrator could name
    any teacher.
  - **The inside address hands a one-time code to the public one.** One more thing to steal, for a page that's already open
    inside.
  - **A button that opens the inside address.** Chosen: no new credential, and nothing changes in who may come in.

## Decision

- **The public address's first page has "Windows hesabımla gir"**, second to the password. It opens the same page at the
  inside address (`MLAB_PCS_DASHBOARD_URL`), which signs in as before.
- **It says it's for school PCs only.** The page doesn't try to find out where the visitor is: browsers ask people before a
  public page may look into a local network.
- **The server names the address** in its answer to a visitor without a session, at the public address only. The page adds
  just its own path, so a link can't send anyone to another site.
- **Not for connected apps** (ADR 0028): they ask for a password inside the school too. So the password page at
  `auth.<domain>`, which they share, doesn't have the button.

## Consequences

- **Anyone can read the inside address's name.** It has no public DNS record, and the server's IP address isn't shown. The
  names follow a pattern this public repository already describes, so little is given away.
- Outside the school, and on devices that don't use the school's DNS, the button leads to the browser's "can't be reached" page.
- A session made this way isn't one with a second factor, as with any Windows sign-in: no remote commands (ADR 0032).
- Students are refused there as before.
