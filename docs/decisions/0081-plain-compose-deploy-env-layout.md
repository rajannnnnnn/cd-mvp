# 0081: Plain docker compose from each folder; deploy/.env in the template's layout without notes

Status: accepted (2026-12-12). Supersedes the `deploy/.env.compose` copy of ADR 0078.

## Context
- The founder deploys with plain docker compose from each part's folder, not with the scripts, and brings a ready `deploy/.env`.
- Tested with compose v5.6.1: `KEY=      # a note` is read as the value `# a note`. So any file compose reads must have no note after a value.
- The one command rebuilt `deploy/.env` as a flat list (no groups) and kept only a fixed list of settings: a value in any other
  setting (`ALERT_EMAIL_CC`, `CLIENT_EMAIL_FROM_*`...) was dropped on the next run. Its noteless copy, `deploy/.env.compose`, sat in the project.

## Decision
1. Deploy = from each folder, `docker compose --env-file ../.env ...` (migrate first: it fills in the database logins). Documented in deploy/README.md.
2. `deploy/.env` has the groups and order of `deploy/.env.example`, plain `KEY=value`, no notes. The notes live in the `.env.example` files.
3. The one command writes `deploy/.env` that way (`Write-Settings`, scripts/settings.ps1) and keeps every value a person put in any setting the
   example lists; unknown leftovers are still dropped.
4. The scripts' noteless copy for compose lives in the user's temp folder and is removed when the script ends; `deploy/.env.compose` is deleted.

## Consequences
- An `.env.example` copied straight to `.env` carries notes after empty values: remove them, or compose reads them as values.
- Hand deploys skip what the scripts do on top (making secrets, showing the console's QR): deploy/README.md gives the two commands for the QR.

## How to revisit
If compose ever treats ` #` after an empty value as a comment, notes can come back into deploy/.env.
