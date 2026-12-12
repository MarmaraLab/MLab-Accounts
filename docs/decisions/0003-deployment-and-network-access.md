# 0003: Deployment and network access

- Status: Accepted (2026-12-11). The items under "Still open" and the school's approval of
  Cloudflare are still open.
- Date: 2026-12-11

## Context

- The server is on-site at the school: about 6 GB RAM, shared with other services.
- **Lab PCs are Windows 11 Pro on the school Wi-Fi**, not wired, and the school enforces MAC
  whitelisting.
- Students use the web apps **inside and outside the school**. We don't administer the school
  network, so **inbound port forwarding is not available.**
- The deployment owns a domain with DNS on Cloudflare, written `<domain>` below. The real value
  lives in config, never in git.

## Decision (proposed)

- **AD realm `ad.<domain>`** (NetBIOS `MLAB`), internal only. No public DNS records under it
  except ACME TXT records. It must be fixed before the real domain is provisioned, because
  renaming an AD domain is impractical.
- **Public entry through Cloudflare Tunnel (`cloudflared`).** The server dials out, so no ports
  are opened at the school. Cloudflare provides the public HTTPS certificates and DDoS / rate
  limiting in front of the login.
- **Only web traffic goes through the tunnel:** Authelia, the web file app and dashboards.
  Windows logon, SMB (`H:`), LDAP and Kerberos stay on the school network and never cross the
  tunnel.
- **Personal files from outside the school** go through a web file app that serves the same home
  folders, behind the tunnel, with login through Authelia.
  - Candidate: **SFTPGo** Community edition. It's AGPL-3.0, actively maintained, and has OIDC
    login, an AD/LDAP auth plugin, a browser client and WebDAV. To be trialled.
  - SMB is never exposed to the internet. Many ISPs block port 445, and it's a common attack
    target.
  - Tunnelling SMB through Cloudflare WARP was rejected: it needs Cloudflare's client on every
    home PC, and the free Zero Trust plan is capped at 50 users.
  - WebDAV can map the files as a drive letter at home, but only as an extra. Windows' WebDAV
    client is deprecated, slow, and limited to 50 MB per file by default.
- **Home folders live on their own filesystem** (XFS, or ext4 with the `project` feature), never
  on the one holding Samba's database:
  - Each student folder is a quota project. The project ID is the user's RID, and the limit is
    set by the registry (a default per role, overridable per user).
  - Project quotas count by folder, not file owner, so files saved through the web app count
    too.
  - The kernel reports a project's limit as the disk size, so Windows shows `H:` as, say,
    "600 MB free of 1 GB", not the server's whole disk. When the limit is reached, saving fails
    with "not enough space".
  - A student filling their quota can't fill the server, and a full home volume can't stop the
    DC.
  - Validated with XFS in `spikes/samba-ad-trial/` (see its README). Windows 11 showed a 100 MB
    quota as a 100 MB drive and stopped writes with "There is not enough space on the disk".
- Behind the tunnel every request comes from `cloudflared`. Authelia must take the real client
  IP from Cloudflare's headers (trusted-proxy config), or its brute-force banning breaks.

## Consequences and conditions

- **Cloudflare decrypts the traffic at its edge.** That includes passwords typed into the web
  login and files opened via the web app. Under KVKK this is a cross-border transfer of minors'
  data, and **the school, as data controller, must approve Cloudflare as a processor.**
  Fallback if it doesn't: a small VPS relay doing TLS passthrough, reached through a WireGuard
  tunnel that the school server dials out. That keeps TLS end-to-end, still needs no port
  forwarding, and costs about $5 a month.
- `cloudflared` dials out on **port 7844** (TCP/UDP), not 443. **Test it from the school
  network** before relying on it: `nc -vz region1.v2.argotunnel.com 7844`.
- The Cloudflare free plan caps a request body at 100 MB, which limits web uploads of large files.
- Inside the school, web apps also loop through Cloudflare, which needs internet. Later we can
  add a split-DNS override on the DC plus a Let's Encrypt cert (DNS-01) to keep that traffic
  local.
- Lab PCs on Wi-Fi:
  - Turn off Windows' random hardware addresses for the school SSID, or the PCs fall off the
    MAC whitelist.
  - Make the Wi-Fi profile machine-wide, so the PC connects at the sign-in screen.
  - Every logon depends on the Wi-Fi, so the **offline classroom unlock is a priority**.

## Still open

- Samba AD installed natively vs in a container.
- Backup target and schedule (`samba-tool domain backup`, home folders, registry DB).
- The DC's LDAPS certificate: internal CA distributed by GPO, or Let's Encrypt via DNS-01.
- The bootstrap script's shape.
