# 0001: Student identity model

- Status: Proposed. The username format was confirmed by the user on 2026-12-11; staff accounts
  and the leaver grace period are still open.
- Date: 2026-12-11

## Context

- The school gives us, per student: **school number, full name, class** (e-Okul export).
- **School numbers are (most probably) reused** after a student leaves.
- **Classes change every year.**
- Most students lose access yearly (graduation, leaving), so accounts churn every year.
- Students are mostly minors and have no school email.
- Accounts are used for Windows logon, `H:` drives and web apps (ADR 0002: Samba AD + Authelia).

Facts that make number reuse dangerous:
- **Authelia keys each user's OIDC `sub` by username.** It's stored in `user_opaque_identifier`
  as (service, sector, username), and the CLI has no delete. A recycled username therefore
  **inherits the previous student's identity in every web app.**
- Home folders are named after usernames, so leftover files would surface to the new owner.
- Logs and monitoring records keyed by username become ambiguous: who was `1409` in March?

The trial (`spikes/samba-ad-trial/`) showed that bare numbers, Turkish display names, slip
passwords, class groups and "must change at next logon" all work. The only open question was
which identifier to use.

## Decision

1. **Usernames are never reused.** Format: `{yy}-{number}`, where `yy` is the two-digit school
   year in which the account was created. Example: `25-1409` for number 1409 created in
   2025–26.
   - The registry assigns `yy`; e-Okul doesn't need to supply it.
   - ASCII only, at most 20 characters (`sAMAccountName` limit).
   - If the same number recurs within one year, the registry appends a letter (`25-1409b`).
   - The plain school number is still stored, in `employeeID`, for display and import matching.
2. **Keys:** the registry keeps an internal UUID per person. AD has its own `objectGUID`/SID.
   Apps key on the OIDC `sub`, which is now unique because usernames never recycle. **No system
   keys on the school number or the name.**
3. **Names** are stored exactly as e-Okul gives them (`givenName`, `sn`, `displayName`, Unicode).
   They're never used in identifiers. Display and search use Turkish-locale casing.
4. **Class** is a per-year enrollment in the registry, which keeps the history. In AD it's
   membership of `class-<class>` plus `department` = current class. The registry rewrites both at
   the yearly rollover.
5. **No email.** Accounts don't need one, and password reset by email stays off. If the school
   later provides Google Workspace or Microsoft 365, the address becomes an optional attribute.
6. **Initial passwords:**
   - The registry generates them as two words from a curated ASCII Turkish word list (at least
     1000 words) plus two digits, e.g. `kalem-deniz-47`.
   - "Must change at next logon" is always set.
   - They're printed on per-class slips handed out by the class teacher, shown once, and never
     stored in plaintext or emailed.
   - A teacher-scoped reset issues a new slip.
   - With account lockout on, roughly 28 bits of initial entropy is ample for a password that
     dies at first use.
7. **Lifecycle:**
   - **Yearly import:** match active students by (school number, name).
     - A new number becomes a new account with the current `yy`.
     - A known number with a different name goes to a manual review queue: it could be a reused
       number or a name change.
   - **Leavers** (missing from the import, or removed mid-year) are **disabled at once**. After a
     grace period, their account, `H:` folder and app data are deleted. The username is never
     reissued.

## Consequences

- Easier:
  - no identity collisions anywhere, so apps can safely key on `sub` or username
  - logs and monitoring stay attributable
  - usernames stay short and free of Turkish-character problems
- Harder:
  - students log in with `25-1409`, not their plain number, so the slip must show it clearly
  - the registry needs the matching logic and a review queue for the yearly import
- Still open:
  - teacher and staff accounts: format and roles
  - the leaver grace period (how long files are kept before deletion)
  - whether student-chosen passwords use AD's built-in complexity rule (3 of 4 character
    classes) or a custom check (Samba supports a `check password script`)
