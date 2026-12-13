# 0071 — One settings file, five asked keys, build only for new code, containers that check themselves

Status: accepted (2026-12-11, founder: "all should come from that common env, never example", "the containers starting itself
should do those jobs", "only for a git pull rebuild")

## Context
Deployments on a second computer failed in ways nobody could predict:
- settings lived in `deploy\all.env` and in five `deploy\<part>\.env` files, and a part's file won, so a value put in the common
  file was silently ignored (this computer had two different database addresses and two AI keys);
- part files were first copied from `.env.example`, carrying `APP_ENV=production` into a local install;
- the script, not the containers, checked the database, model and Meta, so a container could start half-working;
- every update decided per part what to rebuild, and builds were repeated.

## Decision
- **One settings file**, `deploy\all.env`, read by every part. An `.env.example` is documentation only and is never read or copied.
  Old per-part files are merged in once (their value was the one running) and moved to `deploy\.old-settings\`.
- **The keys only a person has are asked for together, before anything happens**: the LLM API key, the database URL, the S3 bucket
  name, the S3 access key and the S3 secret key. No region (found from the bucket with the keys). SES, Meta and vision keys join
  this list later, one line each. Everything else (secrets, ports, model settings, simulator wiring) is made by the script.
- **One database URL.** The script makes the parts' limited logins on that same database from it (again only when the URL changes).
  The URL itself never reaches a running part: each compose file passes only the login its part needs. Giving every part the main
  login would bypass the row rules (tenant isolation) and the separation check, so that option was rejected.
- **Build only for new code.** Always on `chatdeal-mvp-launch-ready`, always pulled. A build (old containers and images removed, a
  clean `--no-cache` build, once) happens only when the code that goes into an image changed since the last successful build, an
  image is missing, or the last build crashed. A documents- or tests-only pull builds nothing. Otherwise the containers are
  recreated from the existing images with the current settings: seconds.
- **Containers check themselves before they serve.** On start, each process runs the deployment checks for its role (database with
  each login, migrations, tables; S3 write/read/delete; the model with a real call; Meta or the simulator reachable; alert route).
  A failure prints what to fix and exits; Docker restarts it, so it comes up by itself once the setting is fixed. The script only
  waits for healthy containers and, if one is not, shows that container's own report.
- **S3 is mandatory** for every deployment (pictures are fetched by WhatsApp from a link); pictures kept in the database remain for
  the tests only.
- The local Postgres container is no longer made or started by the command: the database is the URL given.
- The simulator stays a separate plugin with its own settings and data volume; the command starts it and checks that a message from
  a pretend phone reaches the product.

## Consequences
- An update with no new code takes seconds; a bad setting is reported by the container that needs it.
- Every start of the agent makes one small real model call per stage (the price of never running half-working).
- `scripts\fresh-start.ps1` (local Postgres container) is no longer part of the one command.

## How to revisit
Real Meta keys: add them to the asked list and drop the simulator wiring for that installation. A hosted deployment with a secrets
manager: replace `deploy\all.env` with the manager; the containers' own checks stay the same.
