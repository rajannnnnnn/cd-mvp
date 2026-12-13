# 0085: Exactly one or two console admins, each four settings in the environment, and every console action under a username

Status: accepted (2026-12-13). Supersedes the single-founder parts of ADR 0047 and ADR 0056 (one `FOUNDER_*` identity).
Founder: "two mobiles, emails and authenticator, and a username also; all in env like admin_1, admin_2; strictly restrict more than 2;
who did what becomes another security audit."

## Context
- The console had one identity: `FOUNDER_PHONE`, `FOUNDER_EMAIL`, `FOUNDER_TOTP_SECRET`. A second person had to share the founder's
  authenticator, which hides who did what and makes one leaked phone the whole platform.
- Platform actions were recorded as `operator`, so the trail said that something happened but not who did it.
- The database allowed any number of operator accounts; only the code kept it to one.

## Options
1. **Admins as rows managed from the console** (invite, remove). Flexible, but an attacker with one session could add a third admin,
   and it adds an admin-management screen nobody asked for.
2. **A numbered list in the environment** (`ADMIN_<n>_*`, any n). Same shape as the chosen option but no fixed ceiling.
3. **Exactly `ADMIN_1_*` (required) and `ADMIN_2_*` (optional), enforced in settings and in the database.** Chosen.

## Decision
1. **Settings.** `ADMIN_1_USERNAME`, `ADMIN_1_PHONE`, `ADMIN_1_EMAIL`, `ADMIN_1_TOTP_SECRET` are required for the admin part.
   `ADMIN_2_*` is all four or none.
   - Usernames are lower-case `[a-z0-9._-]{3,32}`; phones, emails and base32 secrets are checked.
   - The two admins must differ in all four values.
   - Any `ADMIN_<n>_*` with n other than 1 or 2 (given directly or in the process environment) stops start-up, naming the setting.
   - The public parts need no admin.
2. **Database ceiling (migration 0057).**
   - `admin_credentials` gains `slot` (1 or 2, unique) and `username` (checked, unique). Two state rows at most follows.
   - A trigger refuses a third account with `platform_role='operator'`.
   - The migration demotes operators that had no state row and keeps only the newest state row.
   - `ensure_admins` (on start and `admin-enroll`) makes the configured admins the only operators. It demotes anyone else, removes
     their state, and takes an advisory lock so two starting containers do not race.
3. **Sign-in.**
   - **Credentials.** Sign-in is a username and an authenticator code. An unknown username still runs a code check and gets the same
     answer as a wrong code. It is audited with `username_tried` and locks nobody.
   - **Separate per admin.** Lock, sessions, trusted browsers and step-up codes are separate for each admin. Step-up codes go to
     that admin's own WhatsApp and email.
   - **Tokens and fingerprint.** The token carries the username (`usr`). The identity fingerprint covers slot, username, phone, email
     and secret, so changing any of an admin's four settings ends only that admin's sessions.
4. **Who did what.**
   - Every console write to `platform_audit_log` is recorded as `admin:<username>`. This covers onboarding, numbers, changes,
     impersonation, break-glass, export, deletion, alerts, replays, marking invoices paid and support answers.
   - `GET /admin/v1/auth/activity` lists console actions with the business name.
   - `GET /admin/v1/auth/events` shows who signed in.
   - `GET /admin/v1/auth/sessions` lists your sessions and the other admin's live ones. The other admin's sessions are read-only:
     only the owner can end a session.
5. **Enrolment and deploy.**
   - `python -m salesai admin-enroll --admin 1|2` (with `--show`, `--check CODE`, `--new-secret`).
   - The deploy scripts make `ADMIN_1_TOTP_SECRET`, and make `ADMIN_2_TOTP_SECRET` only when admin 2's username, phone or email is
     set. They ask each admin to confirm their authenticator once.
   - `update.ps1` renames old `FOUNDER_*` keys to `ADMIN_1_*` (username `founder`).
   - The doctor checks that both admin emails can be sent to.

## Consequences
- A third admin needs a code change and a new ADR, not a setting.
- Existing console sessions end once on deploy, because the fingerprint format changed.
- The seed no longer creates an operator account; the configured admins are the only operators.
- Old `FOUNDER_*` settings are ignored by the backend. The update script carries them over.

## Built
`config.py` (identity fields), `modules/auth/admin.py`, `modules/auth/service.py` (`Principal.username`, `actor`),
`api/routes/admin_auth.py`, `api/routes/operator.py`, `api/routes/support.py`, `modules/tenants/access.py`, `__main__.py`,
`doctor.py`, `seed.py`, migration 0057, deploy files and scripts, console sign-in, header and Security page.
Tests: `tests/test_two_admins.py` and the existing admin tests moved to `ADMIN_1_*`.

## Not done
- No console screen to add or remove an admin, by design.
- A `.env` file that pydantic reads directly is not scanned for `ADMIN_3_*`. The process environment and the deploy scripts are
  scanned, and Compose passes only the listed keys.

## How to revisit
If a third person must sign in, raise the ceiling in one place each: the settings validator, the `slot` check and the trigger in a
new migration, and the deploy scripts. Write the ADR that explains why two was no longer enough.
