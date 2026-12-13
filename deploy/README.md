# Deploying one part at a time

The product is four parts and the migration job. Each is its own folder and its own docker compose project, so you can launch,
restart and scale them separately. **Every folder reads the one settings file, `deploy/.env`**, and each part receives only the
settings its compose file names (ADR 0079). They share the database and nothing else: no part calls another (ADR 0025).

| Part | Folder | What it is | Holds | Published |
|---|---|---|---|---|
| **db** | `deploy/migrate` | the database migrations, a one-off job | the schema-owner credential | nothing |
| **web** | `deploy/web` | the site, its REST API, and its own timer (billing, trials, alerts, sign-in data) | `JWT_SECRET`, `OTP_SECRET` | the site, `:8080` |
| **gateway** | `deploy/gateway` | the only part that talks to Meta: `receive`, `inbound`, `send`, its own timer | `META_APP_SECRET`, `META_VERIFY_TOKEN`, `MASTER_KEY`, the platform's WhatsApp token | `receive`, `:8001` |
| **admin** | `deploy/admin` | the founder's console: boards, agent audit, alerts, support, reading a chat as a recorded exception. Its own address and sign-in | `ADMIN_JWT_SECRET`, `MASTER_KEY`, `JWT_SECRET`, `OTP_SECRET` | the console, `:8082` |
| **agent** | `deploy/agent` | the ChatDeal AI: turns, pricing, the writer, owner alerts, follow-ups | the model key | nothing |

Two things to notice. The web part holds no Meta secret and the agent holds no WhatsApp token, so a break-in on either cannot
reach WhatsApp. And the database is **external**: it is never part of a compose file.

## Deploy with docker compose (ADR 0081)

You bring `deploy/.env`, already filled: the template is `deploy/.env.example` (same groups and order, with a note per setting;
`deploy/<part>/.env.example` shows only that part's lines). Write `deploy/.env` as plain `KEY=value`, **with no note after a value**:
docker compose would read a note after an empty value as the value itself. The database logins (`DATABASE_URL`, `SYSTEM_DATABASE_URL`,
`PRICING_DATABASE_URL`, `CONSOLE_DATABASE_URL`, `SCHEMA_OWNER_DATABASE_URL`) can stay empty: the migration makes them from
`MIGRATION_DATABASE_URL` and writes them into `deploy/.env`.

From each folder, pointing at the one file:

```bash
cd deploy/migrate && docker compose --env-file ../.env run --rm --build migrate     # first, and after every release
cd ../web         && docker compose --env-file ../.env up -d --build
cd ../gateway     && docker compose --env-file ../.env up -d --build
cd ../agent       && docker compose --env-file ../.env up -d --build
cd ../admin       && docker compose --env-file ../.env up -d --build
```

Each container checks what it depends on before it serves (the database, the model, S3, Meta); `docker compose --env-file ../.env ps`
shows each one healthy, and `logs` says what is missing when one is not.

**The console's second factor**, once per secret: make `FOUNDER_TOTP_SECRET` before the first start
(`docker run --rm chatdeal-backend:local admin-enroll --new-secret` prints it with its QR code), then, after `up`, from `deploy/admin`:
`docker compose --env-file ../.env exec api python -m salesai admin-enroll --show` (the QR again) and
`... admin-enroll --check <the app's 6-digit code>` (0 = your phone holds the right key).

The scripts (`scripts/stack.ps1 <part>`, the one command) do the same steps and also make the secrets and show the QR themselves.

## Running only some of them

Any subset works. Examples:

- **Try the site without WhatsApp:** `db`, `web`. Sign-in codes and connecting a number wait for the gateway, and tell the owner
  to try again if it is not running.
- **A machine just for Meta traffic:** `db` once from anywhere, then `gateway` on its own box with a public address for `receive`.
- **More AI capacity:** `scripts/stack.sh agent --scale agent=3` on as many machines as you like. Replicas are safe: the queue
  gives each conversation to one worker at a time.
- **More send capacity:** `scripts/stack.sh gateway --scale send=2` (Meta's per-number limits still apply).

Stopping one part does not break the others. Messages from customers keep being stored while the agent is down, and are answered
when it is back (nothing acknowledged is lost, INV-6). Look at a part with `scripts/stack.sh <part> ps` or `logs`.

## What each part needs from you

| To set up | Part | Where it comes from |
|---|---|---|
| Database URLs (four) | all | your Postgres host; roles from `db/bootstrap_roles.sql` |
| `MASTER_KEY` | admin, gateway | `openssl rand -base64 32`. **Back it up: lose it and every business must reconnect WhatsApp** |
| `JWT_SECRET`, `OTP_SECRET` | web | 32+ random characters each |
| `META_APP_ID`, `META_APP_SECRET`, `META_VERIFY_TOKEN`, `META_CONFIG_ID`, `META_GRAPH_VERSION` | gateway (id, config and version also web) | `docs/WHATSAPP_GO_LIVE.md` |
| `PLATFORM_SENDER_PHONE_NUMBER_ID`, `PLATFORM_WA_ACCESS_TOKEN` | gateway | our own WhatsApp number, for sign-in codes |
| The model: `LLM_*`, `OPENAI_COMPAT_*` | agent | `deploy/agent/.env.example`; default is `openai/gpt-oss-20b`. Switching model or host is an edit and a restart |

## Same image, different modes

Every part builds the **same** backend image (`chatdeal-backend:local`) and starts it in a different mode, so all the parts are
always the same version. The first part you start builds it; the others reuse it (`--build` rebuilds). The site is the only
part with its own image, built from `frontend/`.

## Keeping it honest

`backend/tests/test_deploy_files.py` reads these compose files and checks, without needing Docker, that every service starts
under the application's production rules, holds exactly the secrets its part needs and no more, passes only settings the
application knows, and has every variable it uses documented in its `.env.example`. Add a secret to a service and the test
fails until the change is deliberate.
