# 0026: One's own account: photo, password, and a second factor by choice

- Status: Proposed
- Date: 2026-12-25

## Context

- Staff can change only their password themselves (ADR 0024). They want one page for that, a profile photo and
  their second factor.
- Until now admins had to have a second factor (ADR 0012), and everyone outside the school did (ADR 0022). Adding one took a
  one-time code that Authelia writes to a file on the server, because accounts have no e-mail address: someone with a
  shell there had to read it out.
- The user wants the second factor to be optional for everyone, admins included.

## Decision

- **A page "Hesabım"**, opened from the user menu, for everyone who can sign in to the dashboard. Names, usernames
  and roles stay with the account admins.
- **The second factor is optional**, inside and outside the school. This replaces "a second factor for admins" in ADR 0012
  and "a second factor for everyone" in ADR 0022; the rest of both stays.
- **Optional to turn on, not to skip.** Whoever turned it on is asked at every password sign-in:
  - Authelia lets a right password through for everyone, so its rules aren't what enforces it.
  - The PC server keeps who has one, and refuses a sign-in of theirs whose ID token doesn't say a code was used.
    Going around our sign-in page gets nobody further.
  - `bootstrap.sh` marks the accounts that have one in Authelia, so those from before stay protected.
- **It's turned on in the dashboard** with the current password: scan a QR code, type the first code. The PC
  server does the steps of Authelia's own settings page for the user, and reads the one-time code from Authelia's
  file. The password takes the place of the e-mail. Authelia still makes the secret, keeps it and checks the codes.
- **Turning it off takes the password and a code.** For a lost phone: `mlab second-factor off <username>` on the server.
- **Wrong tries** count with those at changing the password: 5 in 2 minutes block the account there for 10.
- **Turning it on, and changing the password, end the account's other dashboard sessions.**
- **The photo is optional**, for staff only, seen by those who can sign in to the dashboard. The browser cuts a square of
  256 x 256 and the server keeps only the picture: no place, camera or time. It's in the PC server's database, so in the
  backup, and is deleted when the person no longer works at the school.
- `MLAB_PCS_OIDC_MFA=admins` or `everyone` still makes the PC server insist, for a school that wants that.

## Consequences

- **An admin without one is protected by a password alone, on the internet too** (ADR 0022). Whoever guesses or phishes
  it can reset students' passwords and install programs on every PC. What's left against guessing is Authelia's
  block after 5 wrong passwords and the limit per address; against phishing, nothing. Admins should turn it on.
- Someone who has a password can turn on a second factor of their own and lock the owner out, until an admin resets the
  password and the server's command takes it off.
- The PC server uses more of Authelia's internal API (`/api/user/session/elevation`, `/api/secondfactor/totp`,
  `/api/secondfactor/totp/register`) and the layout of its notice. With every update of Authelia, turn a second
  factor on and off once on a test server.
- The PC server can read Authelia's one-time codes. They're useless without a session at Authelia, which takes the password.
- School PCs' Windows sign-in asks for no code, as before.
- Security keys can still be used but not added in the dashboard.

## Tested

On a test server, in a real browser, inside and through the outside addresses (2026-12-25), but not through Cloudflare:

- After the upgrade an admin who had a second factor before was refused with the password alone, sent straight to
  Authelia's API. Authelia didn't take the second factor off for them either.
- A teacher signed in without a code, turned it on, and was asked for it from then on. Their other session ended.
  After turning it off, the password was enough again.
- `mlab second-factor off` let an admin back in with the password alone.
- A photo with a place in it came out without. A file that isn't a picture was refused.
- 12 set-ups in a row went through. Authelia's own limit, 3 in 5 minutes per address, had stopped them at first: all of
  them come from the server's address, so `deploy/` raises it.
