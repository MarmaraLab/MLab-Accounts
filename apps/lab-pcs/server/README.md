# mlab-pcs

The lab PC management server (ADR 0006). `mlab-agent` on each PC checks in here every 30 s over
HTTPS:
- **Agents authenticate with Kerberos as their computer account.** There's no enrolment, and
  disabling a computer in AD revokes it.
- **Each check-in** stores the PC's status and events, and returns its config and any queued
  commands.

The server also owns the rooms and their offline-unlock secrets (ADR 0005).

## Use

```sh
cp .env.example .env              # then fill it in
uv run mlab-pcs rooms add lab-1                 # a room with a fresh offline secret
uv run mlab-pcs assign lab-1 LAB1-PC01 LAB1-PC02
uv run mlab-pcs enroll lab-1                    # QR code for the room's teachers
uv run mlab-pcs code lab-1                      # the code right now
uv run mlab-pcs serve                           # the HTTPS server
uv run mlab-pcs pcs                             # who's online, signed in, on which network
uv run mlab-pcs events --pc LAB1-PC01
uv run mlab-pcs maintenance LAB1-PC01 --minutes 30   # pause the Wi-Fi watchdog for admin work
uv run mlab-pcs config LAB1-PC01                # what that PC gets, secrets hidden
```

- **PCs in no room** get the Wi-Fi lock and the wipe, but no offline unlock.
- **`rooms rotate`** issues a new secret. PCs pick it up at their next check-in, and teachers must
  scan the new QR code.

## Setting up Kerberos

The server needs a service principal and a keytab. On the DC:

```sh
samba-tool user create mlab-pcs-svc --random-password --description="mlab-pcs Kerberos service"
samba-tool user setexpiry mlab-pcs-svc --noexpiry
samba-tool spn add HTTP/pcs.ad.example.org mlab-pcs-svc
samba-tool domain exportkeytab pcs.keytab --principal=HTTP/pcs.ad.example.org
samba-tool dns add 127.0.0.1 ad.example.org pcs A <server IP> -U Administrator
```

Copy `pcs.keytab` to the server as `MLAB_PCS_KEYTAB`, readable only by the user running
`mlab-pcs`. The TLS certificate must be for `pcs.ad.example.org` and trusted by the PCs, for
example through an internal CA distributed by GPO (ADR 0003, still open).

## Develop

```sh
uv sync
uv run pytest
```

Building `gssapi` needs the MIT Kerberos headers (`krb5` on Arch, `libkrb5-dev` on Debian/Ubuntu).
Tests use synthetic data and a fake authenticator, so they don't need a KDC.
