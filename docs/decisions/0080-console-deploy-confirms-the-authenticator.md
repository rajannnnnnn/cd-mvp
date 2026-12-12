# 0080: The console's deployment is done only when the authenticator is confirmed on a phone

Status: accepted (2026-12-12). Builds on ADR 0056 (founder sign-in) and ADR 0071 (a deployment is done only when verified).

## Context
The founder console signs in with an authenticator code (TOTP) from `FOUNDER_TOTP_SECRET`. The secret had to be made by hand
(`admin-enroll --new-secret`) and the console was not started while it was empty. A console that is up while nobody's phone holds the secret
cannot be signed in to: the founder asked that the deployment itself show the QR code, and not count as done without it.

## Decision
- `scripts/stack.ps1 admin` and `scripts/stack.sh admin` (also run by the one command) make `FOUNDER_TOTP_SECRET` in `deploy/.env` when it is
  empty (160 random bits, base32). The console then starts and passes its own checks.
- They then show the QR code and the key from the running console (`python -m salesai admin-enroll --show`: reads only its own settings, no
  database, ends no session) and ask for the 6-digit code the app shows (`--check CODE`). Three tries. A right code writes
  `deploy/.admin-mfa-done` (a SHA-256 of the secret, git-ignored); otherwise the console part reports DEPLOYMENT NOT DONE.
- Later runs with the same secret on the same machine skip the QR. A new secret asks again.
- The one command no longer needs the secret to start the console: only `FOUNDER_PHONE`, `FOUNDER_EMAIL`, `ADMIN_EMAIL_FROM`.

## Consequences
- The QR (and key) appear in the deploying terminal once per secret: deploy from a trusted terminal. The key never goes into a log file.
- An unattended run (no keyboard) cannot finish the console's deployment until someone types the code.

## How to revisit
To move the secret into the database (per-founder secrets, several operators), keep the same deploy gate: show, then confirm.
