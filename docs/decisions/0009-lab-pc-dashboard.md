# 0009: Lab PC dashboard: a Next.js app served by the PC server

- Status: Accepted (2026-12-20)
- Date: 2026-12-15

## Context

Everything about lab PCs is managed through the `mlab-pcs` command line on the server: rooms,
roles, apps, events, the activity log. Teachers can't use that, and admins shouldn't need SSH to
add an app. Veyon Master (ADR 0006) does room control only.

The users are teachers and admins. A larger Next.js app for lab activities is planned for
later. What's built now should move into it without being rewritten.

Options considered:
- **A desktop app (Tauri).** It's small, and native, but its window shows a web page anyway. It
  would add Rust and a per-OS build, and an installer to keep updated on every teacher's PC.
  Kerberos sign-in from its Rust side is harder than from a browser.
- **A Next.js server next to `mlab-pcs`.** It's the usual way to run Next.js, but it's one more
  Node process (100–200 MB) on a machine meant to stay small. It would also need its own Kerberos
  handling, or a proxy in front.
- **A Next.js app built to static files and served by `mlab-pcs` (chosen).** No new service, and
  nothing to install on PCs. It's the same code the later app can use.

## Decision

**The app.** `apps/dashboard/` (moved from `apps/lab-pcs/dashboard/` by ADR 0010) is a Next.js app (App Router, TypeScript) with Tailwind,
shadcn/ui and SWR. It's built with `output: "export"` into plain files that `mlab-pcs` serves:
Node is needed to build it, not to run it.

To keep it movable, it uses no Next.js server features. Data comes from the server's JSON API
(`/api/manage/...`), on the same address. Code is grouped by area (`src/features/pcs`, `apps`,
`activity`, `rooms`, `changes`), with shadcn's components in `src/components/ui` and the API client in
`src/lib/api.ts`.

**Sign-in** is the user's Windows sign-in, through HTTP Negotiate (Kerberos), with the same
`HTTP/` service principal the agents use. There's no password form. School PCs' browsers need the
server in their integrated-sign-in list, set by GPO: `AuthServerAllowlist` for Edge and Chrome,
`network.negotiate-auth.trusted-uris` for Firefox. Devices outside the domain can't sign in until
Authelia's OIDC (ADR 0002) is running. ADR 0012 adds that: a password through Authelia, with the
same roles.

**Roles** come from AD groups:
- `MLAB_PCS_ADMINS` and `MLAB_PCS_TEACHERS` name the groups. Nested groups count.
- The server reads a user's groups over LDAPS as its own account, `mlab-pcs-svc`, with a Kerberos
  ticket from its keytab, so no password is stored.
- Anyone in neither group, students included, is refused.
- The session is a random ID in an HttpOnly, Secure, SameSite=Strict cookie, stored hashed on the
  server. It lasts an hour, then the browser signs in again without asking. A teacher removed
  from the group therefore loses access within the hour.

**What each role can do:**

| | Teacher | Admin |
| --- | --- | --- |
| See PCs: online, who's signed in, Wi-Fi, agent | Their rooms | All |
| See the app catalog and what each PC has | Yes | Yes |
| Add or remove catalog apps (installed as SYSTEM, ADR 0007) | No | Yes |
| Rooms, PC roles, which teachers have which rooms | No | Yes |
| Turn activity log parts on or off (ADR 0008) | No | Yes |
| Read the activity log | Their rooms, today only | All, within the retention period |
| Change history and who read the activity log | No | Yes |

**The activity log's switch moves here** from `MLAB_PCS_ACTIVITY`:
- It's stored in the server's database, off by default.
- `MLAB_PCS_ACTIVITY_ALLOWED` limits which parts it can turn on (default: all three). Setting it
  to `none` locks the log off for good, whatever the dashboard says, for when the school says no.
- `mlab-pcs activity --set` does the same from the command line.

**Every change is recorded,** from the dashboard or the command line: who, what and when, kept a
year. Reads of the activity log were already recorded (ADR 0008).

## Consequences

- Teachers need AD accounts in the teacher group. The registry makes only student accounts so
  far. How staff accounts are made is still open, and in the trial they're made by hand.
- The server needs LDAPS access to a DC, and its keytab must also hold `mlab-pcs-svc`'s own
  principal, so it can get a ticket for LDAP.
- Building the dashboard needs Node. The deploy bootstrap will build it in a container, so the
  server itself stays free of Node.
- School PCs need the sign-in allow-list GPO. Without it, the dashboard says to sign in from a
  school PC.
- The interface is in Turkish, with no language switch. Code and docs stay in English.
- Adding apps stays admin-only (ADR 0007). Teacher requests that an admin approves can come
  later.
- Screen viewing stays in Veyon. A later step could show Veyon's live view through its WebAPI.
- Planned next: the offline unlock code (ADR 0005) for a teacher's room, maintenance mode, and
  wiping a PC.

## Trial (2026-12-15)

Against the Samba trial DC, with made-up staff accounts: a teacher, a teacher through a nested
group, and an admin.
- **Sign-in:** each got a Kerberos ticket and signed in through `curl --negotiate`, with the right
  role and name. Students, computer accounts, other realms and accounts in neither group were
  refused, and a request without a ticket got `401 Negotiate`.
- **Groups:** read over LDAPS as `mlab-pcs-svc` from its keytab, nested group included.
- **Pages:** clicked through in Chrome with that session: PCs and a PC's apps, adding an app from
  winget's catalog, giving a room to a teacher, switching the activity log on and off, and the
  change record. The teacher saw only their room, and no admin controls. A write without the
  dashboard header, or from the teacher, was refused.
- **Not yet tried:** Edge on a domain PC with the allow-list GPO. Chrome on the Linux dev machine
  wouldn't use Negotiate at all (`ERR_UNSUPPORTED_AUTH_SCHEME`), which says nothing about Windows,
  where the browser uses the Windows sign-in.
