# Architecture decision records

Each significant design decision gets one short file: `NNNN-kebab-title.md`, numbered in order.
An ADR is never rewritten after it's accepted. To change a decision, write a new ADR and mark
the old one `Superseded by NNNN`.

## Index

| #    | Decision                                                        | Status   |
| ---- | --------------------------------------------------------------- | -------- |
| 0001 | Student identity model (usernames changed by 0030)               | Accepted |
| 0002 | Auth backend: Samba AD + Authelia + our school registry         | Accepted |
| 0003 | Deployment and network access: on-site server, Cloudflare Tunnel | Accepted |
| 0004 | School registry: Python CLI, SQLite, LDAPS                       | Accepted |
| 0005 | Offline classroom unlock: shared local account, rotating code    | Accepted |
| 0006 | Lab PCs: Veyon for room control, our agent for wipe and Wi-Fi     | Accepted |
| 0007 | Lab PC apps: winget's catalog, installed by our agent             | Accepted |
| 0008 | Lab PC activity log: built, off until the school approves it      | Accepted |
| 0009 | Lab PC dashboard: a Next.js app served by the PC server           | Accepted |
| 0010 | Account management in the dashboard, via a registry service     | Accepted |
| 0011 | Server setup: containers, one bootstrap script, subnet firewall  | Accepted |
| 0012 | Dashboard sign-in with a password, through Authelia             | Accepted |
| 0013 | Screens in the dashboard, through Veyon's WebAPI                | Accepted |
| 0014 | A teacher program on stock Veyon                                | Accepted |
| 0015 | PCs find the domain through an NRPT rule, not DHCP              | Accepted |
| 0016 | Room actions in the dashboard, through Veyon's WebAPI           | Accepted |
| 0017 | The lab PC agent updates itself                                 | Accepted |
| 0018 | Windows updates wait for a release                              | Accepted |
| 0019 | Lab PCs get Windows from a USB stick we prepare                 | Accepted |
| 0020 | The USB stick can install a lab PC without anyone at it         | Accepted |
| 0021 | The server's data can live on its own volumes, on a RAID array   | Accepted |
| 0022 | The dashboard from outside the school, through a tunnel and nginx | Accepted |
| 0023 | A lab PC goes on the network only under its registered name and address | Proposed |
| 0024 | Our own sign-in page in front of Authelia                     | Accepted |
| 0025 | Shared files in the dashboard                                 | Accepted |
| 0026 | Own account, second factor by choice, server account commands  | Accepted |
| 0027 | Student records: what staff flag stays until it's cleared      | Accepted |
| 0028 | Other apps behind our sign-in                                   | Accepted |
| 0029 | General PCs for authorized students                             | Accepted |
| 0030 | School numbers as usernames, and deleting accounts               | Accepted |
| 0031 | The USB stick gives out the PCs' names and addresses             | Proposed |
| 0032 | Looking into PCs from afar: drops, commands, temporary SSH      | Accepted |
| 0033 | An account that can only add PCs                                 | Accepted |
| 0034 | Windows administrators of selected PCs, staff-only teacher PCs   | Accepted |
| 0035 | Wallpapers from the dashboard, for PCs, rooms and kinds of PC    | Accepted |
| 0036 | Windows sign-in from the dashboard's public address              | Accepted |
| 0037 | A start page with the apps an account may open                   | Accepted |
| 0038 | Students in connected apps, and a list of people for them        | Accepted |
| 0039 | One sign-in for everything, staying signed in, and passkeys      | Accepted |

## Template

```markdown
# NNNN: Title

- Status: Proposed | Accepted | Superseded by NNNN
- Date: YYYY-MM-DD

## Context
What forces the decision: constraints, facts, options considered.

## Decision
What we chose, stated plainly.

## Consequences
What gets easier, what gets harder, what we must now do.
```
