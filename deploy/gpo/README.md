# Group Policy, as code

`bootstrap.sh` loads these into the domain with `samba-tool` (`mlab-domain ensure`, in the DC
image). `@REALM@` becomes the AD realm (`ad.<domain>`), `@DOMAIN@` the domain and `@SERVER_IP@`
the server's address. A changed file
is loaded again at the next run; a value taken out of a file is removed from its GPO.

| GPO | File | Linked to | Domain Admins |
| --- | --- | --- | --- |
| MLab lab PC sign-in | `lab-pc-signin.json` | `OU=LabPCs` and `OU=GeneralPCs` | denied |
| MLab lab PC lockdown | `lab-pc-lockdown.json` | `OU=LabPCs` | denied |
| MLab general PC lockdown | `general-pc-lockdown.json` (the Wi-Fi parts only; ADR 0029) | `OU=GeneralPCs` | denied |
| MLab lab PC Education | `lab-pc-education.json` | `OU=LabPCs` and `OU=GeneralPCs` | denied |
| MLab lab PC folders | `folders.ini` (folder redirection to `H:`) | `OU=LabPCs` and `OU=GeneralPCs` | denied |
| MLab browser sign-in | `browser-sign-in.json` | `OU=MLab` (all PCs) | |
| MLab domain DNS | `domain-dns.json` (a Name Resolution Policy rule: `ad.<domain>` names to the server) | `OU=MLab` | |
| MLab CA | made from the internal CA's certificate | the domain | |

The PC OUs are under `OU=MLab`.

"Denied" means Domain Admins lose the "Apply Group Policy" right on that GPO, so an admin who
signs in on a lab PC doesn't get the lockdown (ADR 0006). Teacher PCs go in `OU=TeacherPCs`,
which gets only the browser sign-in, the domain DNS rule and the CA.

The lockdown also hides Edge's welcome screen: lab profiles are wiped at sign-out, so it would
come up at every sign-in, on top of any site a teacher opens (ADR 0016).

The domain DNS rule keeps in place what `deploy/pc/join-pc.ps1` set before the join: PCs keep the
school's own DNS server and ask the DC only about the domain's names, so the internet still works
on them while the DC is down. If the server's address changes, a PC can't reach the DC to get the
new rule: run `join-pc.ps1` on it again with the new address.
