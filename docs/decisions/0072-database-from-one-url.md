# 0072 — The database, its logins and its tables from one URL, in the migration job

Status: accepted (2026-12-12, founder: "I will only give the URL", "roles of db is important, you create it", "never dropping any rows")

## Context
A second computer failed with `permission denied for table schema_migrations`: its migration URL was `app_owner`, while the
tables had been made by another login. Logins and passwords were made by a script outside the containers, so they drifted.

## Options
1. Keep a setup script that makes the logins, and give each part its URL by hand.
2. The migration job takes the server's main login and does everything itself, every run.

## Decision
Option 2. `deploy/migrate` (one-off container `migrate`, the only one that ever gets the main login) runs `salesai.dbsetup.ensure`:
make the database if missing (`chatdeal` when the URL names only the server default; an older `salesai` one is kept), make or
update the five logins (passwords already saved are kept), set rights and time limits, hand any object owned by another login to
`app_owner`, apply new migrations as `app_owner`, write the four part URLs into `deploy/all.env`, and check every login. An empty or
`app_` URL is refused with what to put there. A login that cannot create BYPASSRLS roles gets a clear error.

## Consequences
One value to fill in. Every run is safe to repeat and never drops rows. The main login stays inside the migration container (INV-5).

## Revisit
If the database moves to a managed service that forbids creating roles: make the five logins there once and give the job the
`app_owner` URL plus the four others.
