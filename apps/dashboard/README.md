# MLab dashboard

The web dashboard for teachers and admins. Two sections:
- **Lab PCs** (ADR 0009): PCs and who's signed in, the app catalog (ADR 0007), rooms and their
  teachers, each room's offline code and its QR code (ADR 0005), the activity log and its switch
  (ADR 0008), and the record of changes.
- **Accounts** (ADR 0010): everyone signed in can find a student and reset their password;
  account admins also import the school's student list, edit students (one at a time or many
  ticked at once), settle the import's decisions, manage staff accounts and read the history.
- **Takip** (ADR 0027): what teachers and admins flagged about students, kept until it's cleared.
- **Sunucu işlemleri** (ADR 0026): those who are both a PC admin and an account admin take a lost phone's second factor
  off, end someone's sessions and repair home folders.

Next to them, the **start page** (ADR 0037): the apps an account may open, with the pinned ones on top. With
`MLAB_PCS_HOME_URL` set it's at that address, and inside the school at `/ana/`.

It's a Next.js app (App Router, TypeScript) with Tailwind, shadcn/ui and SWR.

It's built to plain files with `output: "export"`, and the PC server (`mlab-pcs`) serves them:
Node.js is needed to build, not to run. All data comes from the server's JSON API on the same
address: `/api/manage/...` for lab PCs, and `/api/accounts/...`, which the PC server passes on to
the registry's service (`mlab-registry serve`). Sign-in is the browser's Windows sign-in (Kerberos).
Where that fails and the server offers it, a button signs in with a password through Authelia
(ADR 0012); the server then sends the browser back with `?giris=<reason>` if it didn't work.
At the public address, "Windows hesabımla gir" opens the same page at the inside address, for school PCs (ADR 0036).
"Ekranlar" (ADR 0013) shows a room's screens, a live view and the screen lock, when the server has
Veyon's WebAPI set up. Its bar (ADR 0016) acts on the whole room or the ticked PCs: locks, a
message, a website, a program from the admins' list ("Programlar"), sign out, restart and shut
down; the live view has the same for its one PC. Inside the teacher program (ADR 0014), the live
view also has "Veyon'da kontrol et", and the page "Veyon Master" where Master is installed
(`src/lib/teacher-app.ts`); in a browser they don't. In a browser on Windows, the
account menu offers the program's download when the server has it ("Programı indir").
"Duvar kağıtları" (ADR 0035): admins add pictures and choose which PCs, rooms or kinds of PC get them.

"Dosyalar" (ADR 0025) shares files: admins upload them, in pieces, and choose who may have them.

```sh
npm ci
npm run lint
npm run build      # -> out/, which MLAB_PCS_DASHBOARD points at
```

`npm run dev` shows the pages, but without the server behind them every request fails: build,
and open the server's address instead.

## Layout

Kept movable into the later lab app, so it uses no Next.js server features.

| Path | What |
| --- | --- |
| `src/app/(signin)/giris/` | The password sign-in page. Not a dashboard page: `deploy/web/nginx.conf` serves it at Authelia's address (ADR 0024) |
| `src/app/(start)/ana/` | The start page, without the dashboard's menu |
| `src/app/(panel)/` | One thin page per route: `/`, `/apps/`, `/screens/`, `/programs/`, `/wallpapers/`, `/activity/`, `/flags/`, `/rooms/`, `/files/`, `/changes/`, `/account/`, `/master/`, and `/accounts/` with `import/` (and its Decisions tab), `staff/`, `history/` |
| `src/features/<area>/` | Each page's components: `pcs`, `apps`, `screens`, `programs`, `wallpapers`, `activity`, `flags`, `rooms`, `files`, `changes`, `accounts`, `account`, `master`; `start` is the start page, with the icons apps can have in `icons.ts` |
| `src/components/` | The app shell (its navigation shows each user only what they may use), sign-in gate, and small shared pieces |
| `src/components/ui/` | shadcn/ui components, added with `npx shadcn add` |
| `src/lib/api.ts` | The API's types and fetch wrapper |

The interface is in Turkish only; code, comments and docs stay in English. Server messages the dashboard shows are
Turkish too, and so are change-log details; action names are stored in English and labelled in `src/lib/labels.ts`.
Keep on-screen text short: labels and real warnings, not explanations.
