# Lab PC dashboard

The web dashboard for teachers and admins (ADR 0009): PCs and who's signed in, the app catalog
(ADR 0007), rooms and their teachers, the activity log and its switch (ADR 0008), and the record
of changes. It's a Next.js app (App Router, TypeScript) with Tailwind, shadcn/ui and SWR.

It's built to plain files with `output: "export"`, and the PC server (`mlab-pcs`) serves them:
Node.js is needed to build, not to run. All data comes from the server's JSON API,
`/api/manage/...`, on the same address. Sign-in is the browser's Windows sign-in (Kerberos).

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
| `src/app/` | One thin page per route: `/`, `/apps/`, `/activity/`, `/rooms/`, `/changes/` |
| `src/features/<area>/` | Each page's components: `pcs`, `apps`, `activity`, `rooms`, `changes` |
| `src/components/` | The app shell, sign-in gate, and small shared pieces |
| `src/components/ui/` | shadcn/ui components, added with `npx shadcn add` |
| `src/lib/api.ts` | The API's types and fetch wrapper |

The interface is in English for now; it must be in Turkish before teachers use it.
