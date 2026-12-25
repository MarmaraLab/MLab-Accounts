# 0025: Shared files in the dashboard

- Status: Proposed
- Date: 2026-12-25

## Context

- While PCs are being set up, files have to reach them and the people testing: the join folder, installers, guides.
  USB sticks and chat apps do that now. Some of these PCs aren't in the domain yet, and some people are outside the school.
- The server has the disk space, the dashboard has staff sign-in, and the tunnel already hands every name under the
  domain to nginx (ADR 0022).
- Options: a file-sharing product such as Nextcloud (hundreds of MB of memory, its own accounts), a plain folder in nginx (no
  choice of who, no expiry), or a page in the dashboard.
- This isn't students' personal storage (their `H:` drive).

## Decision

- **A page in the dashboard, "Dosyalar".** Admins upload; for each file they choose who may have it and for how long
  (1, 7 or 30 days, or until it's deleted; 7 to start with):
  - **anyone with the link**: no sign-in. The link holds 192 random bits, and there's no public list;
  - **staff** (the start value): everyone who can sign in to the dashboard;
  - **admins**.
- **Public files have an address of their own**, `files.<domain>`, which serves nothing but `/f/<id>/<name>`. The other
  files' links open the dashboard, which asks for a sign-in; on `files.<domain>` they don't exist.
- **Each file also has a link for inside the school**, at the dashboard's internal address, which doesn't use the internet.
- **Files are only ever saved, never shown.** An uploaded web page that opened in the browser would run on an address next to
  the dashboard's and could send it requests as the signed-in admin. So: always a download, no content type but
  "binary", no guessing by the browser, and a policy that allows it nothing.
- **Nothing on the way keeps a copy** (`no-store`): Cloudflare otherwise caches `.zip` and `.exe` files, which would outlive
  their deletion.
- **Uploads go in pieces of 8 MB**, because Cloudflare refuses requests over 100 MB. A piece that fails is sent again.
- **A limit of 20 GB for all files, and 5 GB of the disk always stays free**: the domain is on the same volume.
- **They aren't in the backup.**
- Adding, changing and deleting are recorded in "Değişiklikler". Downloads are only counted: no names or addresses.

## Consequences

- **A public link can be passed on**, and what's behind it is on the internet under the school's name. A harmful file
  could get the whole domain blocked by browsers and mail filters. That's why only admins share, and files end by themselves.
- Passwords and people's data don't belong here. Nothing checks that.
- Downloads from outside use the school's upload speed.
- Students can't sign in to the dashboard, so for them there's only "anyone with the link".
- A PC outside the domain can't use the link for inside the school: it doesn't know the name or the server's certificate.
- A session ends after an hour. On a school PC the upload goes on; after a password sign-in it stops there, so
  files that take longer should be uploaded inside the school.

## Tested

On a test server, in a real browser (2026-12-25), with a stand-in for Cloudflare:

- A 24 MB file uploaded from outside in three pieces; someone without an account downloaded it by its link, identical.
- An uploaded web page was saved, not opened. `files.<domain>` answered 404 for everything but public files.
- A staff file's link asked for a sign-in and then offered the file. A teacher saw no admin buttons.
- The server was killed during a 400 MB upload: the upload went on when it was back, and the file was identical. The PC server
  then used 58 MB of memory.
- Stopping an upload and deleting a file left nothing on the disk; the backup held none of the files.

Not tested: through Cloudflare itself.
