# Identity server trial: Kanidm vs Zitadel

Throwaway spike that feeds ADR 0002. Both servers run locally in Docker with each container
capped at 1 CPU core, to mimic the 1-vCPU VPS. Test data is `fixtures/students.csv`: 30
synthetic students in classes 9-A, 9-B and 10-A. It deliberately includes `İ/ı/ğ/ş/ç/ö/ü`,
double first names, and two different students both named "Mehmet Yılmaz".

## Kanidm 1.12.3 (tested 2026-12-11)

How it was run: `kanidm/server:1.12.3` via `docker run` with `kanidm/server.toml`, managed with
the `kanidm/tools:1.12.3` CLI in a second container.

| Check | Result |
| --- | --- |
| RAM, idle, 30 users | **32 MiB** |
| Student number as username (`1409`) | **Rejected** (`InvalidAttributeSyntax`). Needs a prefix, e.g. `s1409`. |
| Turkish characters in display name | OK |
| Bulk create, 29 users via CLI | 3.9 s, no failures |
| Class as group (`class-9-a`) | OK |
| Setup code validity (`create-reset-token --ttl`) | **Capped at 24 h without any error.** A request for 7 days got 24 h. |
| Force password change at first login | Not available as an account-policy option |
| Admin sets a password directly | The direct admin API returned 401 (privileged-session rules). Working route: issue a reset token, then use it right away (see follow-up below). |
| OIDC login with class info in the token | Not tested yet |

Password policy: at least 10 characters plus a zxcvbn strength check. Results from
`kanidm/password_check.py`, which checks quality without saving anything:

| Candidate | Example | Result |
| --- | --- | --- |
| 8 random chars | `Kx7mP2qa` | Rejected: too short |
| 10 random chars | `k7m2p9x4w3` | Rejected: weak (zxcvbn) |
| 12 random chars, grouped | `h7k2-m9p4-x3w8` | Accepted |
| 2 words + 2 digits | `kalem-deniz-47` | Accepted |
| 3 words + 2 digits | `kalem-deniz-bulut-47` | Accepted |
| 4 words | `kirmizi-kalem-mavi-deniz` | Accepted |
| Typical kid pick | `Fenerbahce1907` | Rejected: similar to a common password |
| Name + birth year | `ayse2010` | Rejected: too short |

What this means for the slip design: initial passwords made of Turkish words plus digits
(`kalem-deniz-47`) are readable for students and pass a strict checker. They're a good default
whichever server we choose.

Side finding: Python's `csv` module writes CRLF line endings by default, and that silently broke
the class matching. Real e-Okul exports will likely have CRLF too, so the importer must
normalise line endings and whitespace.

### Kanidm follow-up

- **MFA is required by default.** Saving a password-only credential fails with
  `CU0004SessionInconsistent`; the server log says `MfaRequired`. Fix for password-only students:
  `kanidm group account-policy credential-type-minimum idm_all_persons any`.
- **Setting slip passwords automatically works:** issue a reset token, then immediately use it
  through the API (`kanidm/burst.py`). This avoids the 24 h limit, but the password is then
  permanent; there's no forced change.
- Two random words plus digits sometimes fail zxcvbn (1 of 30 did). Three words plus digits
  passed for all 30.
- Password hash: Argon2id, auto-tuned at startup (8–64 MiB memory, t = 2–16, p = 1).
- Classroom burst (30 simultaneous logins, 1 CPU): **slowest 0.39 s, all 30 done in 0.4 s.**
  30 slip passwords set in 1.0 s. RAM after: 39 MiB.
- The web UI is English only (`lang="en"`, no locale files in the repo).

## Zitadel v4.22.0 (tested 2026-12-11)

How it was run: `zitadel/docker-compose.yml`, trimmed from upstream (Traefik + API + login UI +
PostgreSQL), with API and login capped at 1 CPU each.
`cd zitadel && cp .env.example .env && docker compose up -d --wait`.
Scripts: `trial.py` (policies, import, burst) and `oidc_check.py` (end-to-end app login).

| Check | Result |
| --- | --- |
| RAM, idle | **~245 MiB** in total (API 78, login UI 73, Postgres 72, Traefik 21) |
| RAM after import + burst | ~340 MiB in total |
| Student number as username (`1409`) | OK |
| User without email | **Rejected:** `Email: value is required`. Needs a placeholder like `s1409@students.invalid` (marked verified). |
| Initial password + forced change at first login | Built in: `password.changeRequired: true` |
| Class / student number on the account | User metadata; set at creation |
| Default password complexity | min 8 + upper + lower + digit + symbol. `kalem-deniz-47` rejected for lacking an uppercase letter. Configurable; set to min 10 + lowercase + digit for the trial. |
| Default lockout policy | **Off** (no max attempts). Must be configured. |
| Login UI in Turkish | Yes (served for `Accept-Language: tr`) |
| App login via OIDC (code + PKCE) | **Works.** The app received `name "Ayşe Nur Yılmaz"`, `preferred_username "1409"`, metadata `class "9-A"`, `student_number "1409"`. Metadata values arrive as **unpadded base64url**, so apps need a decode helper or a custom claim. |

Password hashing cost decides the classroom experience (30 simultaneous logins, 1 CPU core,
fresh DB each run):

| bcrypt cost | Import 30 users | Slowest login in burst |
| --- | --- | --- |
| 14 (upstream default) | 22.6 s | **21.4 s** |
| 12 | 6.6 s | 5.2 s |
| 10 | 2.6 s | 1.9 s |

Set it with `ZITADEL_SYSTEMDEFAULTS_PASSWORDHASHER_HASHER_COST`. Existing hashes are re-hashed
automatically at the next login.

Note: the Session API accepted a login for a user with `changeRequired: true`. The forced change
is enforced by the login UI, so any custom login flow we build must honour the flag itself.

## Caveat on the numbers

One core of the dev machine is likely faster than a Vultr vCPU, so expect somewhat slower results
on the VPS. Re-measure on the real host before fixing the bcrypt cost.

## Comparison

| | Zitadel | Kanidm |
| --- | --- | --- |
| RAM | ~250–350 MiB (4 containers) | ~40 MiB (1 container) |
| 30 logins at once, 1 core | 1.9 s (cost 10) / 5.2 s (cost 12) | 0.4 s |
| Slip flow | Native: initial password + forced change | Permanent slip password, or 24 h setup codes |
| Student-facing UI | Turkish | English only |
| Username = bare student number | Yes | No (needs prefix) |
| Email | Required (placeholder) | Not required |
| Secure out of the box | Needs config (lockout off, cost too high for 1 vCPU) | Strong (MFA, zxcvbn, Argon2id); must be relaxed for kids |
| Admin | Web console + documented REST API | CLI-centric; API needed source reading |
| Lab PCs / Wi-Fi (LDAP, RADIUS) | No | Yes |
