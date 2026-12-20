# Architecture decision records

Each significant design decision gets one short file: `NNNN-kebab-title.md`, numbered in order.
An ADR is never rewritten after it's accepted. To change a decision, write a new ADR and mark
the old one `Superseded by NNNN`.

## Index

| #    | Decision                                                        | Status   |
| ---- | --------------------------------------------------------------- | -------- |
| 0001 | Student identity model: never-reused `{yy}-{number}` usernames   | Accepted |
| 0002 | Auth backend: Samba AD + Authelia + our school registry         | Accepted |
| 0003 | Deployment and network access: on-site server, Cloudflare Tunnel | Accepted |
| 0004 | School registry: Python CLI, SQLite, LDAPS                       | Accepted |
| 0005 | Offline classroom unlock: shared local account, rotating code    | Proposed |
| 0006 | Lab PCs: Veyon for room control, our agent for wipe and Wi-Fi     | Proposed |
| 0007 | Lab PC apps: winget's catalog, installed by our agent             | Proposed |
| 0008 | Lab PC activity log: built, off until the school approves it      | Proposed |
| 0009 | Lab PC dashboard: a Next.js app served by the PC server           | Proposed |
| 0010 | Account management in the dashboard, via a registry service     | Proposed |
| 0011 | Server setup: containers, one bootstrap script, subnet firewall  | Proposed |
| 0012 | Dashboard sign-in with a password, through Authelia             | Proposed |
| 0013 | Screens in the dashboard, through Veyon's WebAPI                | Proposed |
| 0014 | A teacher program on stock Veyon                                | Proposed |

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
