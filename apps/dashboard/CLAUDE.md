# MLab dashboard

@AGENTS.md

- **Static export only** (`output: "export"`): `mlab-pcs` serves `out/` as plain files. No route
  handlers, server actions, middleware, `cookies()`/`headers()`, or dynamic routes. Pages are
  client components that fetch from `/api/manage/...` or `/api/accounts/...`; a detail view is a
  sheet or a query string, not a `[param]` route.
- All requests go through `src/lib/api.ts`. It adds the `X-MLab-Dashboard` header that the
  server requires on writes, and signs in again on a 401.
- shadcn/ui here is the `base-nova` style, on Base UI: components take a `render` prop, not
  `asChild`. Add components with `npx shadcn add <name>`; don't edit `src/components/ui/` by hand
  unless the change is needed.
- What a teacher may see is decided by the server, never only by hiding things here.
- Student usernames and names are personal data: don't log them to the console or put them in
  URLs that leave the server. Keep searches in component state, not in the page's address.
- New passwords are shown once and never kept: not in SWR, local storage or the address.
