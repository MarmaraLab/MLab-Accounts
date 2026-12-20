# 0012: Dashboard sign-in with a password, through Authelia

- Status: Accepted (2026-12-20)
- Date: 2026-12-20

## Context

- The dashboard signs in with the Windows sign-in only (Kerberos, ADR 0009). Teachers and admins
  also want to use it from their own laptops and phones on the school network.
- ADR 0009 already said devices outside the domain would sign in once Authelia's OIDC runs.
  ADR 0002 (accepted) chose Authelia for web sign-in. The Samba trial validated it against our
  AD: OIDC with PKCE, 28 sign-ins in under a second, 50–80 MB of RAM.
- The PC server handles no passwords today, and it is the most sensitive service: it can install
  software on every PC (ADR 0007) and reset students' passwords (ADR 0010).
- CLAUDE.md: OIDC and token checks use proven products and libraries, never our own code.
- Even off the school PCs, Kerberos isn't dependable: Chrome on the Linux development machine
  refused it outright (`ERR_UNSUPPORTED_AUTH_SCHEME`), whatever its settings.

## Decision

**Two ways in, the same roles:**
- **School PCs** keep the Windows sign-in. It is automatic, so nobody types a password in front
  of a class.
- **Any other device** on the school network gets a "Şifreyle giriş" button when the Windows
  sign-in fails. Where it signs in an account that may not use the dashboard (a student at a lab
  PC), the button is "Başka hesapla giriş". It goes to Authelia, which checks the AD username
  and password, then comes back.
- **Either way the PC server reads the user's groups from AD itself.** Authelia's groups claim is
  not used for roles.

**The PC server is an OIDC client** (`apps/lab-pcs/server/src/mlab_pcs/oidc.py`):
- **The flow:** authorization code with PKCE (S256), a nonce, and a client secret; Authelia's
  config holds only the secret's hash.
- **Bound to one browser:** the flow's state is tied to the browser that started it by a 10-minute
  cookie (`SameSite=Lax`, because the browser comes back from Authelia's address).
- **Checking the result:**
  - The code is swapped for tokens directly with Authelia.
  - The ID token's signature and claims (issuer, audience, expiry, nonce) are checked with
    joserfc, and only asymmetric algorithms are accepted.
  - The username comes from the userinfo endpoint, for the same subject.
- **The PC server never sees a password.**
- **Refused after Authelia signed them in** (a student, say): the browser goes through Authelia's
  sign-out on its way back, so the next try can name another account.
- **Then a normal session:** the same as after a Windows sign-in (1 hour, `HttpOnly`, `Secure`,
  `SameSite=Strict`), which also records that it came from a password.
- **Where the browser returns:**
  - only to a path on this site;
  - a sign-in that doesn't finish comes back as `?giris=<reason>`, never with a name in the
    address.

**A second factor for admins:**
- **Authelia asks for it.** Its policy for the dashboard client asks PC admins and account admins
  for a second factor: an authenticator app (TOTP), or a WebAuthn key, which Authelia also
  offers. Its group lookups follow nested groups.
- **The PC server checks it again.** An admin's ID token must say a second factor was used (`mfa`
  in `amr`), or the sign-in is refused. That's set by `MLAB_PCS_OIDC_MFA`: `admins` (the
  default), `everyone` or `off`.
- **Teachers** need only their password, by default.

**Borrowed devices:**
- Authelia's "remember me" is off, so its session ends with the browser, and after 5 minutes idle
  at the latest.
- Wrong passwords: 5 within 2 minutes block that user for 10 minutes. AD's own lockout policy
  applies too.
- **Signing out of a password session also ends Authelia's.** Authelia has no OIDC logout, so the
  dashboard goes through Authelia's own sign-out page, which comes back to the dashboard.

**Inside the school network only, for now.** The public relay is paused (ADR 0003). Until it
exists, password sign-in can be reached only on the LAN.

**In production** (ADR 0011 is updated to match):
- **Authelia is a fourth container.**
- **Names:** personal devices may not ask the DC for names, and they don't trust our own CA.
  - The dashboard and Authelia get names outside the AD zone, such as `panel.<domain>` and
    `auth.<domain>`, on the same ports as the trial (8443 and 9091).
  - Public DNS records point those names at the server's private address. The AD zone still has
    no public records.
  - `mlab-pcs-svc` gets the SPN `HTTP/panel.<domain>` too, so the new name also signs in with
    Windows on school PCs.
- **Certificates:** Let's Encrypt, through DNS-01, for the two new names.
  - The ACME client is lego, which works with most DNS providers. It runs from a daily timer.
  - The PC server gives each of its names its own certificate (SNI). `pcs.ad.<domain>` keeps the
    internal CA's, so agents never depend on Let's Encrypt or the internet; only personal devices
    would notice a failed renewal. Not built yet: the trial uses one name.
- **Firewall:** a second list, `MLAB_WEB_SUBNETS` (a staff or guest Wi-Fi), reaches only HTTPS.
  The DC's ports stay limited to `MLAB_LAN_SUBNETS`.
- **Enrolling a second factor:** Authelia first sends a one-time code to confirm it's really the
  user. That needs either
  - email (SMTP), if staff have addresses in AD (ADR 0010 stores none today), or
  - Authelia's file notifier, where IT reads the code on the server and passes it on.

  To be settled with the school.
- **A lost phone:** IT removes that user's second factor with
  `authelia storage user totp delete <user>`, and they enrol again.

**Not built yet: a "change your password" page.** Authelia can't sign in an account that must
still change its slip password. Until the page exists, new staff without a domain PC change their
password at a school PC first. Students' web apps will need the same page.

## Consequences

- **A teacher's password now works from any device on the network,** and a password is easier to
  phish than a Windows session is to steal. Limiting it to the LAN, a second factor for admins
  and Authelia's rate limits narrow that risk.
- **The server holds a DNS API token.** A token limited to one zone can still change every record
  in it, so it stays in `secrets/`. Moving the ACME challenge to a separate zone could narrow it
  later.
- **Authelia adds:**
  - 50–80 MB of RAM;
  - a service to keep updated;
  - a database to back up (its SQLite holds the second-factor secrets, encrypted with its storage
    key).
- The PC server's session table gains a column (schema 7). Open sessions carry on.
- Later web apps, such as the personal-files app (ADR 0003), can use the same Authelia sign-in.

## Trial (2026-12-20)

- **Setup:**
  - Authelia 4.39.28 from `spikes/samba-ad-trial/` answers at `auth.ad.mlab.test:9091`, with a DNS
    record in the trial zone and a certificate from the trial CA. LDAPS is now verified against
    the trial CA (`skip_verify` is gone).
  - The dashboard's client is `mlab-dashboard`.
- **The test browser:** headless Chrome on the development machine, with no Kerberos ticket,
  standing in for a personal device.

| Check | Result |
| --- | --- |
| Opening the dashboard | "Giriş yapın" with "Şifreyle giriş" and "Tekrar dene" |
| Authelia's sign-in page | In Turkish on its own, from the browser's language |
| `ogretmen1` with a password | Back on the page they started from, as a teacher. Server log: "password" |
| Signing out | Went through Authelia's sign-out page; the next sign-in asked for the password again |
| `bt-yonetici` with a password only | Authelia asked for a second factor: "Cihaz kaydedin" |
| Registering an authenticator | Authelia first wanted a one-time code by email. `bt-yonetici` has no email in AD, so on the trial it went to Authelia's notification file. Then the QR code, then a code from the app |
| `bt-yonetici` with a code from the app | Back on the page as admin and account admin. Server log: "password and second factor" |
| A student (`26-385`) with a password | "Bu hesapla girilemez"; "Başka hesapla giriş" then showed Authelia's form again, not the same account |
| Many tries in a row | Authelia stopped issuing one-time codes for about 8 minutes |
| Unit tests (`test_oidc.py`) | Refused: a forged or expired ID token, a wrong nonce or audience, a callback from another browser, a reused code, an admin without a second factor, and returning to another site |
