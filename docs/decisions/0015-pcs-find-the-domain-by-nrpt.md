# 0015: PCs find the domain through a Name Resolution Policy rule, not DHCP

- Status: Accepted (2026-12-20). Replaces ADR 0011's requirement that the school's DHCP hand out
  the DC as the DNS server.
- Date: 2026-12-20

## Context

- Domain members find their DC through DNS: the realm's SRV and A records, which only the DC
  serves (ADR 0011). ADR 0011 asked the school's DHCP to hand out the DC as the only DNS server,
  with a per-PC rule (NRPT, as on the trial laptop) as the fallback.
- We don't run the school network. Changing its DHCP means asking the network manager, and on a
  network shared with phones and guests it would send their DNS to the DC too, where the firewall
  refuses them unless their subnet is allowed.
- With the DC as the only DNS server, a DC outage also stops every PC resolving internet names,
  not just signing in.
- The school's PCs and the server have static addresses on one Wi-Fi VLAN, and the PCs can reach
  each other.

## Decision

- **Each PC keeps the school's own DNS server** and gets a Name Resolution Policy Table rule that
  sends `ad.<domain>` and its subdomains to the server.
- **`deploy/pc/join-pc.ps1`** sets the rule, checks that the DC answers, installs the agent and
  joins the domain into `OU=LabPCs` or `OU=TeacherPCs`, run once on each PC as an administrator.
- **The "MLab domain DNS" GPO** (`deploy/gpo/domain-dns.json`, linked to `OU=MLab`) carries the
  same rule, so it stays in place after the join and follows the server's address in `.env`.
- DHCP handing out the DC as DNS still works and needs nothing from us, if a school prefers it.

## Consequences

- No DHCP change on the school network. The network manager is still asked for the server's
  static address and the school's subnets (ADR 0011).
- While the DC is down, PCs still browse; only domain sign-ins wait (the offline unlock, ADR 0005,
  covers lessons).
- **If the server's address changes,** PCs can't reach the DC to get the GPO's new address: run
  `join-pc.ps1` on each PC again. A restore normally keeps the address.
- The rule applies to Windows only. Teachers' own devices don't resolve `ad.<domain>` names, which
  is why ADR 0012 gives them public names.
- PCs still register their own names in the domain's zone: Windows looks up the zone's
  authoritative server, which the rule sends to the DC.

## To test

- On a fresh Windows 11 VM with the libvirt network's own DNS: `join-pc.ps1` joins it, and after
  the restart the GPO's rule is there and the internet still resolves through the original DNS.
- A student signs in, `H:` maps, and the agent checks in once the CA arrives by GPO.
