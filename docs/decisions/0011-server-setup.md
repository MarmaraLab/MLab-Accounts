# 0011: Server setup: containers, one bootstrap script, a subnet firewall

- Status: Accepted (2026-12-20). Not built yet: Let's Encrypt for the public names. Not tested yet: a Windows PC joining a domain set up by the script. PCs find the domain by ADR 0015, not DHCP.
- Date: 2026-12-20

## Context

- The hard constraint: a fresh Linux machine goes from nothing to running with one bootstrap
  script and one `.env`, and moving hosts means restoring the backup, copying `.env` and running
  the script again. The stack should stay near 1 GB of RAM.
- Today everything runs as a trial on a development machine:
  - the DC runs in Docker (`spikes/samba-ad-trial/`), privileged for its loop-mounted home image;
  - the registry and the PC server run from `uv run`, and the dashboard is built by hand;
  - the CA, keytab, GPOs, groups and DNS record were made by hand, step by step, from the
    spike's README.
- ADR 0003 left four things open: Samba natively or in a container, backups, the DC's LDAPS
  certificate, and the script's shape. ADRs 0004 and 0006 expect the script to create the
  service accounts, the SPN and the keytab.
- Lab and teacher PCs reach the server over the school LAN, mostly on Wi-Fi with DHCP addresses.
  During the trial the host firewall allowed the test laptop by its address. When DHCP moved the
  laptop, sign-ins failed with "no logon servers available". The server must allow whole
  subnets. The school may also have guest or phone networks, which must not reach the DC.

## Decision

### What runs

Docker Compose, with images built on the server from the repository checkout. The host needs
Docker with the Compose plugin, nftables, xfsprogs and restic.

| Container | Image | Role |
| --- | --- | --- |
| `dc` | `mlab-dc`: Ubuntu LTS with its Samba packages, as in the trial | AD DC: DNS, Kerberos, LDAP, SMB (`H:` and SYSVOL), signed time |
| `registry` | `mlab-dc` plus the registry | `mlab-registry serve` on loopback (ADR 0010) |
| `pcs` | `mlab-pcs`: Python and MIT Kerberos, with the dashboard built in a Node stage | the PC server and the dashboard on port 8443 |
| `authelia` | the upstream `authelia/authelia` image, pinned | password sign-in for the dashboard on port 9091 (ADRs 0002, 0012) |
| `veyon-webapi` | `mlab-veyon`: Ubuntu LTS with Veyon's own package | screens for the dashboard, on loopback only, when they're set up (ADR 0013) |

- **Containers, not distribution packages,** so any Linux with Docker runs the same Samba.
  - RHEL and its rebuilds don't ship the AD DC at all, and other distributions ship different
    Samba versions.
  - The trial already validated the DC in a container: domain join, Group Policy, quotas and
    signed time from a Windows 11 laptop.
  - Removing the stack means removing its containers.
- **Host networking for every container, and no published ports.** Docker sends published ports
  around the host's input rules, so the firewall below would not apply to them.
  - One exception: Veyon's WebAPI can't be told which address to listen on, so it runs on
    Docker's bridge network with its port published on `127.0.0.1` only.
- **Not privileged.** The trial needed that only for its loop-mounted image. Production gets
  `SYS_ADMIN`, which Samba needs to store NT ACLs and which `xfs_quota` needs; testing confirms
  this is enough.
- **The registry shares the DC's image, data and home folders.** Making a home folder runs
  `samba-tool ntacl set` and `xfs_quota` against the DC's own files (ADR 0004). The registry runs
  these commands itself, without Docker's socket: access to the socket would make it root on the
  host.
  - `xfs_quota` reaches a filesystem's quotas through its device node, which a container doesn't
    have. The registry's container makes the node at start, from the major:minor in its own mount
    table, so it follows the disk if the kernel names it differently after a reboot. The kernel
    only looks the node up; Docker's device rules still refuse to open it.
- **Podman was considered.** It has no resident daemon, which would save about 180 MB (dockerd
  and containerd use that much on the development machine). But Compose support and
  host-network behaviour are less proven, and the trial runs on Docker. Revisit Podman if RAM
  runs short.
- **RAM, measured on the trial:** DC 236 MB, registry 41 MB, PC server 77 MB, Docker's daemons
  about 180 MB, Authelia 50–80 MB. That totals about 600 MB. Watching a room's screens adds about
  550 MB while it lasts (ADR 0013).
- **Upgrades:**
  - Check out a newer release and run the script again.
  - Containers don't get the host's unattended upgrades, so a weekly night-time timer rebuilds
    the images with `--pull`. It restarts only the containers whose image changed.

### Files on the server

| Path | Holds |
| --- | --- |
| `/var/lib/mlab/` | All state, in the backup: Samba's `etc` and `lib`, both SQLite databases, the app installers, `secrets/` (mode 0700), and `config/`, the env files written for each service |
| `/srv/mlab/homes` | The home folders, on their own XFS filesystem with project quotas (ADR 0003), mounted by UUID from `/etc/fstab` |
| anywhere, e.g. `/opt/mlab` | The repository checkout the script runs from |

### The bootstrap script

`deploy/bootstrap.sh`, run as root, reads `deploy/.env`. It is idempotent: every step checks
what is already there and does only what's missing. The same command installs, applies a
changed setting and upgrades. In order:

1. **Checks:**
   - The OS: Ubuntu or Debian. On another distribution, install the host packages by hand and
     run with `--no-packages`.
   - The server's address is on its interface. The script never changes the host's network
     settings.
   - The clock is synchronised, the home-folder device exists, and there is enough RAM and disk.
2. **Packages:** from the distribution (`docker.io`, `docker-compose-v2`, nftables, xfsprogs,
   restic), with no extra apt repositories.
3. **Firewall**, below.
4. **Home partition:** added to `fstab` and mounted. The script formats it only when given
   `--format-homes <device>`, and only if the device is blank.
5. **Secrets**, generated once into `secrets/`: the domain Administrator's password, the service
   accounts' passwords, the registry token, the internal CA and its certificates, and Authelia's
   keys and the dashboard's client secret. Let's Encrypt's certificates are to be requested here
   too (ADR 0012); that part isn't built yet.
6. **Domain:**
   - Provisioned only on the first run, when there's no Samba database:
     - realm `ad.<domain>`, NetBIOS `MLAB`;
     - the DC bound to its IPv4 address only, since IPv6 broke the domain join in the trial;
     - its RPC dynamic ports pinned to 49152–49251 for the firewall.
   - Then every run makes sure these exist:
     - the OUs (`MLab`, `Students`, `Staff`, `Classes`, `LabPCs`, `TeacherPCs`, `Groups`) and the
       three staff groups. Teacher PCs go in `TeacherPCs`, out of reach of the lab PCs' lockdown
       GPOs;
     - the `users` share;
     - `mlab-registry-svc`, with rights over `OU=MLab` only, replacing the Administrator
       account that ADR 0004 uses until then;
     - `mlab-pcs-svc`, with the SPNs `HTTP/pcs.ad.<domain>` and `HTTP/panel.<domain>`, and its
       keytab. The account is marked AES-only: otherwise the DC encrypts its tickets with RC4,
       which the PC server's container can't decrypt (OpenSSL 3 keeps RC4 in its legacy provider);
     - `authelia-svc`, which Authelia binds to LDAP with;
     - the `pcs` and `auth` DNS records;
     - the GPOs, kept as code in `deploy/gpo/` (moved from the spike), linked where the trial
       linked them, plus the CA's GPO.
7. **Config:** writes `registry.env`, `pcs.env` and Authelia's configuration into `config/` from
   `.env` and the secrets.
   Derived values (realm, LDAP addresses, CA file, keytab, token) are filled in. `MLAB_PCS_*`
   settings in `.env` (Wi-Fi, wallpaper, language and so on) pass through unchanged.
8. **Start:** `docker compose up -d --build --wait`.
9. **Timers:** the nightly backup, the weekly image refresh and a daily certificate check
   (`bootstrap.sh backup`, `refresh`, `renew`). The script also links `deploy/mlab`, the admin
   command, to `/usr/local/sbin/mlab`.
10. **What's left by hand,** printed at the end:
    - the school's DHCP must give out the DC as the DNS server;
    - joining the PCs and installing the agent;
    - making the first admin (`mlab first-admin`).

`deploy/.env.example` documents the new settings:
- `MLAB_DOMAIN`, `MLAB_SERVER_IP`, `MLAB_SERVER_IFACE`;
- `MLAB_LAN_SUBNETS`, `MLAB_WEB_SUBNETS`, `MLAB_ADMIN_SSH_FROM`, `MLAB_DNS_FORWARDER`;
- `MLAB_ACME_DNS`: the DNS provider and its token, for Let's Encrypt (not built yet);
- `MLAB_HOMES_DEVICE`, `MLAB_QUOTA_DEFAULT`, `MLAB_QUOTA_STAFF`, `MLAB_BACKUP_REPO`,
  `MLAB_BACKUP_PASSWORD`;
- `MLAB_SCREENS`, which starts Veyon's WebAPI (ADR 0013);
- alongside the existing `MLAB_PCS_*`, `MLAB_SCHOOL_NAME` and `MLAB_WEB_URL`.

`.env` is the one file kept away from the server, so it holds the backup password: without
that, a backup can't be read. Every other secret is made on the server and travels in the
backup.

### Firewall

nftables, in one table of our own (`inet mlab`), loaded by its own unit, `mlab-firewall.service`.
Not by `nftables.service`: Ubuntu's `/etc/nftables.conf` starts with `flush ruleset`, which would
also remove Docker's rules. If ufw is active the script turns it off, so only one firewall runs. Incoming traffic is dropped unless a rule
allows it. Outgoing traffic is open: the DC forwards DNS and the PC server downloads app
installers.

Always allowed: loopback, replies to connections already made, ping, and the ICMPv6 that IPv6
needs.

From `MLAB_LAN_SUBNETS` only:

| Port | For |
| --- | --- |
| 53 TCP/UDP | DNS: the AD zone, and forwarding the rest |
| 88 TCP/UDP | Kerberos |
| 123 UDP | signed time |
| 135 TCP, 49152–49251 TCP | RPC: domain join, the PCs' secure channel |
| 389 TCP/UDP | LDAP: Group Policy, finding the DC |
| 445 TCP | SMB: SYSVOL and `H:` |
| 464 TCP/UDP | password changes, as at a student's first sign-in |
| 3268 TCP | global catalog |
| 8443 TCP | the PC server and the dashboard |
| 9091 TCP | Authelia, for password sign-in |

From `MLAB_WEB_SUBNETS` (staff or guest Wi-Fi, for personal devices, ADR 0012): 8443 and 9091
only.

Other rules:
- **SSH:** port 22 only from `MLAB_ADMIN_SSH_FROM` (an admin's address or a VPN).
- **Kept closed:** LDAPS (636, 3269) and the registry (8450), which only services on the server
  use, and NetBIOS (137–139), which Windows 11 doesn't need.
- **Lockout guard:**
  - The script refuses to apply rules that don't allow the SSH connection it runs over.
  - It rolls the rules back after 60 seconds unless that connection confirms it still works,
    as `netplan try` does.
- **Guest and phone networks** are left out of `MLAB_LAN_SUBNETS`. Teachers' own devices there
  reach the dashboard only if that network is in `MLAB_WEB_SUBNETS`.

### Certificates

- **An internal CA**, made once, valid for 10 years, kept in `secrets/`. It issues 2-year
  certificates for:
  - `dc1.ad.<domain>`: LDAPS, for the registry, the PC server and Authelia;
  - `pcs.ad.<domain>`: the PC server and the dashboard;
  - `auth.ad.<domain>`: Authelia, until its public name has a Let's Encrypt certificate.
- **Renewal:** the daily timer renews a certificate with fewer than 60 days left and restarts
  the container that uses it.
- **How PCs come to trust it:**
  - A GPO linked to the domain puts the CA into every PC's trusted root store. The certificate is
    a binary policy value, and `samba-tool gpo load` accepts binary values.
  - The agent's installer carries the CA too, so the first check-in doesn't wait for Group
    Policy.
- **Not Let's Encrypt for these names:**
  - Internal names would come to depend on internet access, a DNS provider's API and renewals
    every 90 days, soon fewer, each restarting the DC.
  - Every name would be published in Certificate Transparency logs.
  - Let's Encrypt is for the names personal devices open, `panel.<domain>` and `auth.<domain>`
    (ADR 0012), whose renewals restart nothing on the DC.
- **Personal devices won't trust the CA,** so they use those names.

### Backups

- **restic:** open source, encrypted and deduplicated. It writes to `MLAB_BACKUP_REPO`, which
  can be a local disk, SFTP or S3-compatible storage. Use a USB disk or another machine the
  school controls. A cloud service needs the school's approval: the data is minors' (KVKK).
- **Nightly:**
  - `samba-tool domain backup offline`, a consistent copy taken under Samba's locks while it
    runs;
  - SQLite backups of the three databases (registry, PC server, Authelia);
  - `secrets/`;
  - the home folders, with owners, POSIX ACLs and NT ACLs, all of which restic keeps as extended
    attributes.
- **Kept:** 7 daily, 4 weekly and 6 monthly snapshots. A deleted student's files leave the
  backups only when the last snapshot holding them expires, after about 6 months. The leaver
  policy, still open, must say so.
- **Restore:** `bootstrap.sh restore [snapshot]` on a fresh machine.
  - It installs the host packages and restores `/var/lib/mlab` and the home folders.
  - It sets the quota projects again: project IDs aren't extended attributes, so restic doesn't
    keep them.
    - `mlab-registry homes --apply` does this, in the registry container once the normal run
      below has started it.
  - Then it continues as a normal run, which finds the domain and doesn't provision it.
  - The DC returns under its old name. `samba-tool domain backup restore` insists on a new name,
    to keep two copies of one DC apart. With a single DC whose old machine is gone, the offline
    backup is unpacked in place instead. Its SYSVOL permissions, which only Samba's own restore
    reads from the archive, are rebuilt from the GPOs with `samba-tool ntacl sysvolreset`.
  - A PC changes its machine account's password every 30 days. One that changed it after the
    last backup no longer matches the restored domain: its sign-ins fail until an admin runs
    `Test-ComputerSecureChannel -Repair` on it (or it joins again). Nightly backups keep this to
    the PCs that changed it that day.
  - The new machine may have another address: change `MLAB_SERVER_IP` first. The DC binds to the
    new address and Samba moves its own DNS records; the script moves `pcs` and `auth`.

## Consequences

- **One server, one DC.** While it's down, nobody signs in to a lab PC: wiped profiles have no
  cached logon. The offline unlock (ADR 0005) covers lessons. A second DC can come later.
- Docker becomes a dependency and takes about a sixth of the RAM budget.
- Building the dashboard needs about 1.5 GB of free memory. The 1 GB test VPS will build slowly
  from swap; the 6 GB server is fine. Images built by CI may come later, but the local build
  stays, so no hosted registry is required.
- On a single flat school network, guests' phones can reach the DC's ports too.
- **Needed from the school before the install:**
  - its subnets, and which of them are guest networks;
  - a static address or DHCP reservation for the server;
  - DHCP handing out the DC as DNS. Otherwise the PC image needs the NRPT rule that the trial
    laptop has.
  - whether Wi-Fi client isolation is on (Veyon, ADR 0006);
  - a second disk or partition for the home folders, and a disk for backups.
- The trial in `spikes/samba-ad-trial/` stays as it is, for experiments.

## To test before accepting

- A fresh VM goes from nothing to running with only the script and `.env`. Then the laptop joins,
  a student signs in and changes the slip password, `H:` shows its quota, the agent checks in and
  the dashboard signs in, with Windows on the laptop and with a password from a phone.
- Everything the PCs do works through the firewall: the join, the first sign-in, a Group Policy
  update, `H:` and the agent. From outside the subnets, only SSH from the admin address
  answers.
- Windows 11 accepts the CA GPO's certificate value.
- `SYS_ADMIN` is enough for NT ACLs and `xfs_quota` on a real partition.
- `mlab-registry-svc`'s delegated rights cover everything the registry does: creating, renaming
  and disabling users, resetting passwords, and managing class and staff group members.
- A restore onto a second fresh VM: a lab PC signs in against the restored DC without joining
  again.
- The whole stack's RAM after a day of use.
