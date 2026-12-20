# Group Policy, as code

`bootstrap.sh` loads these into the domain with `samba-tool` (`mlab-domain ensure`, in the DC
image). `@REALM@` becomes the AD realm (`ad.<domain>`) and `@DOMAIN@` the domain. A changed file
is loaded again at the next run; a value taken out of a file is removed from its GPO.

| GPO | File | Linked to | Domain Admins |
| --- | --- | --- | --- |
| MLab lab PC sign-in | `lab-pc-signin.json` | `OU=LabPCs,OU=MLab` | denied |
| MLab lab PC lockdown | `lab-pc-lockdown.json` | `OU=LabPCs,OU=MLab` | denied |
| MLab lab PC Education | `lab-pc-education.json` | `OU=LabPCs,OU=MLab` | denied |
| MLab lab PC folders | `folders.ini` (folder redirection to `H:`) | `OU=LabPCs,OU=MLab` | denied |
| MLab browser sign-in | `browser-sign-in.json` | `OU=MLab` (lab and teacher PCs) | |
| MLab CA | made from the internal CA's certificate | the domain | |

"Denied" means Domain Admins lose the "Apply Group Policy" right on that GPO, so an admin who
signs in on a lab PC doesn't get the lockdown (ADR 0006). Teacher PCs go in `OU=TeacherPCs`,
which gets only the browser sign-in and the CA.
