# 0039: One sign-in for everything, staying signed in, and passkeys

- Status: Accepted
- Date: 2026-12-29
- Builds on ADRs 0009, 0012, 0026, 0028, 0032, 0037 and 0038, and replaces:
  - ADRs 0009 and 0012: the session of one hour, and its `SameSite=Strict` cookie;
  - ADR 0026: "is asked at every password sign-in", and that a code is the only second factor;
  - ADR 0028: an app's session of one hour, that each app goes through Authelia for itself, and that apps ask for the password on
    school PCs;
  - ADRs 0032 and 0034: that a session with a code is enough for remote commands and PC administrators, however old the code is.

## Context

- Everyone was asked for the password and the code again every hour. Every app had its own hour.
- On school PCs the Windows sign-in opened the dashboard, but no app.
- The users want to stay signed in on their own devices, and to sign in without a password.
- Authelia knows a browser for up to an hour. Its idle limit doesn't count for sign-ins to other programs, and it can't be told to
  forget one browser of an account.
- Options for one sign-in:
  - **Authelia's "remember me".** Then Authelia decides who stays signed in. It knows nothing of our devices, can't end one, and
    doesn't help after a Windows sign-in.
  - **One cookie for the whole domain.** It would reach every app and everything else under the domain, and ADR 0028 forbids it.
  - **The sites hand a sign-in on to each other.** Chosen.

## Decision

### One sign-in

- **A site that doesn't know a browser asks the dashboard** (outside the school the start page first), and whoever is signed in there
  goes straight in, also after a Windows sign-in. Only if nobody knows them does the password page come.
  Inside, where students have no start page, the apps open to them ask each other.
- **The dashboard's cookie still opens no app.** What's passed on is a ticket: for one use, one minute, one browser, one app and one
  side. The browser is only ever sent to addresses the server knows.
- **The rules didn't move.** `mlab_pcs/admission.py` decides who may use an app, and that whoever has a second factor used it, for a
  ticket as for a password.
- **Staff who start at an app sign in at the dashboard** on the way, so that everything is open afterwards.
- **What someone gives Authelia counts for one sign-in** (its `auth_time`). The next time, Authelia is signed out and asks again. Else a
  removed device would come back in by itself.

### Staying signed in

- **"Bu cihazda oturumum açık kalsın"** on the sign-in page. Ticked: 30 days from the last use, without a password or a code on that
  device (`MLAB_PCS_KEEP_DAYS`, 0 to 90; 0 takes the box away). Not ticked: 12 hours at most, and gone when the browser closes.
- **A sign-in is a device** (`device` table), and the cookies of the dashboard, the start page and the apps hang on it. It keeps the
  browser's and system's names, when it was used and until when it lasts. No address, no place.
- **AD is asked about once an hour, in the background**: role, still active, and whether the password is the same one. Changes made in
  the dashboard count at once. If AD doesn't answer, nobody is signed out for 24 hours.
- **What ends it:** disabling, deleting or renaming the account, a changed or reset password, a second factor turned on or off or
  taken off, "Oturumları kapat", and signing out. Signing out also ends the account's other sign-ins, but not those on devices that
  were to stay signed in.
- **"Cihazlar" in Hesabım** lists them, with a button for each and one for all the others.
- **For students too**, in the apps that let them in. They have no "Hesabım": they sign out in the app, or get a new password.

### A recent code

- Remote commands and SSH, giving PC administrators, and taking off someone's second factor take **a code from the last 12 hours**. The
  page asks for it in place, with the password. A passkey does as well.

### Passkeys

- **"Geçiş anahtarıyla gir"** on the sign-in page, through Authelia's own passkey sign-in. Authelia has the keys and checks them; there's
  no cryptography of ours.
- **One stands for both factors**, if the device asked for a finger, a face or a PIN (`pop` and `pin` in the ID token). One that didn't is
  refused. Authelia's own setting for counting a passkey as two factors is experimental, so it stays off.
- **They're added in Hesabım**, with the password, and the code for whoever has one. The browser then goes to the sign-in page's
  address, because a passkey belongs to the address it's made at. They're removed there too, with the password.
- **Which ones count is in the PC server's list** (`passkey` table), as Authelia can't remove one without its owner's password.
  Those from before a new password don't count, nor do those of a renamed account, nor after someone took the second factor off.
  Authelia forgets them when the owner adds a new one.
- For staff only. Students sign in with their password.

## Consequences

- **A device someone can unlock is signed in for a month.** Whoever takes it has what its owner could do in the dashboard, but not what
  needs a recent code. The owner removes it in Hesabım, or an admin ends the sessions. Nobody should tick the box on a shared
  computer.
- **A second factor protects less than before** on such a device: the code isn't asked for there for a month. Without the box, it's
  asked for each time, as before.
- **A change made outside the dashboard** (in AD itself, or with `samba-tool`) counts within the hour, as before. While AD is down it can take
  up to 24 hours. Then nobody can sign in anew either.
- **A new password ends one's passkeys** as well. They have to be added again.
- **Two passkeys, inside and outside**: the sign-in page has two addresses, and browsers keep them apart.
- **Inside, passkeys need a device that trusts the school's CA.** Browsers refuse them on a page with a certificate warning. School PCs
  trust it; other devices don't by themselves.
- On a school PC, an app opens by itself only after the dashboard was opened in that browser. An app opened first still leads to the
  password page, as an app can't tell a school PC from someone's own device.
- After the update to this version, everyone signs in once more.
- The PC server uses more of Authelia's internal API. With every update of Authelia, add a passkey, sign in with it and remove it on
  a test server first.

## Tested

In a VM, in a real browser, inside and through the stand-in for the tunnel (2026-12-29). Not through Cloudflare, not on a real phone or
with a real fingerprint reader. The stored times were moved, instead of waiting for days.

- A teacher signed in, left the browser alone for 5.5 minutes and opened two apps: no password, with Authelia's cookie gone. So did one
  who had signed in with Kerberos (its cookie was put into the browser), and a student going on from one app to another.
- A ticked browser was closed and opened again, and used after 30 hours, 4 days and 10 days: still in, no code. One without the tick asked again after
  closing, and after its 12 hours.
- A removed device was asked for the password at the dashboard and at an app. At first it wasn't: Authelia let it back in, which is why
  what someone gives it counts once.
- A changed password ended the other device and the passkeys. One reset in AD itself did so at the next look.
- With a code 13 hours old, giving PC administrators was refused and the page asked for it in place; a passkey did as well.
- With Chrome's virtual authenticator: passkeys added, used for the dashboard and straight for an app, refused without a finger or PIN
  and after being taken off on the server, and removed, on both sides, for a teacher and an admin with a code.
- A student's account was disabled, renamed, reset and deleted: each ended its sign-ins.
- The clubs app still worked for staff and students.
