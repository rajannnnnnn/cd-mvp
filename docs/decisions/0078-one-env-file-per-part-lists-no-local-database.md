# 0078: deploy/.env is the one settings file; each part's folder lists its own lines; no local database container

Status: accepted (2026-12-12). Supersedes the file name in ADR 0071 (`deploy/all.env`).

## Context
- The one settings file was `deploy/all.env`; the founder wants the standard names: `deploy/.env` and `deploy/.env.example`.
- Each part's `deploy/<part>/.env.example` was a leftover from before ADR 0071, not in step with the common template.
- Notes belong on the same line as the setting, and an empty setting stays empty (`KEY=`), never a placeholder and never commented out.
  Tested with docker compose v5.6.1: `KEY=      # note` is read as the value `# note` (by `--env-file` and by `env_file:`).
- Several scripts still made or started a local Postgres container (`chatdeal-pg`), and `deploy/docker-compose.yml` was the old
  all-in-one demo with its own Postgres. The database is always external (ADR 0072). That demo compose would also now pick up
  `deploy/.env` on its own (compose reads `.env` next to the compose file).

## Decision
1. `deploy/all.env` → `deploy/.env`, `deploy/all.env.example` → `deploy/.env.example`. The one command and the start scripts move an
   existing `deploy/all.env` to `deploy/.env` once, on their own.
2. `deploy/.env.example` holds every setting any part uses, in groups, each group naming the parts that use it. Each
   `deploy/<part>/.env.example` has the same groups, order and notes, with exactly that part's lines. A test checks each part's file
   against its compose file both ways, and that no line in the common template is unused.
3. Notes on the same line, empty settings as `KEY=`. Every start script (`update.ps1`, `stack.ps1`, `start-all.ps1`, `stack.sh`) gives
   compose a cleaned copy, `deploy/.env.compose` (git-ignored; `scripts/settings.ps1`), and every compose file reads
   `env_file: ${CHATDEAL_SETTINGS:-../.env}`. Every reader of the file (the scripts, `dbsetup.read_settings`) drops a note after a value.
4. Removed: `deploy/docker-compose.yml`, `scripts/up.sh`, `up.ps1`, `demo.ps1`, `server-setup.sh`, `fresh-start.ps1`, `setup-db.ps1`,
   and the `chatdeal-pg` lines in `start-all.ps1`, `info.ps1`, `logs.ps1`. CI checks each part's compose file and builds the images; the
   browser suite no longer runs in CI (it ran against the demo stack).

## Consequences
- One file to fill in, with the standard name; each part's list is visible in its own folder.
- Running `docker compose --env-file deploy/.env` by hand on a file that still has notes after empty values would pass the notes as
  values: use the start scripts, or keep the real file free of notes (the one command writes it without notes).
- Open (not changed here): `env_file:` still hands every part every line of the file, so each part receives other parts' secrets (INV-11).
  Fix proposed: drop `env_file:` so a part gets only what its compose file names.
- The browser suite needs a new CI job against the parts and a CI database.

## How to revisit
If a secrets manager replaces the file, the part lists in `deploy/<part>/.env.example` are the per-part secret lists to load.
