# Deploying ChatDeal: one machine, many machines, and the secrets you need

## 1. How the parts fit together

Five parts, each its own folder under `deploy/` with its own `.env` and its own docker compose project:

| Part | Services | Needs to be reachable from | Holds (secrets) |
|---|---|---|---|
| **db** | `migrate` (a one-off job) | nobody | the schema-owner login |
| **web** | `api`, `scheduler`, `site` | the internet (`:8080`, behind TLS) | `JWT_SECRET`, `OTP_SECRET`, SMTP password |
| **gateway** | `receive`, `inbound`, `send`, `scheduler` | **only `receive`** from the internet (`:8001`), for Meta's webhooks | Meta app secret and verify token, `MASTER_KEY`, the platform's WhatsApp token |
| **agent** | `agent`, `scheduler` | nobody | the model key, the floor-reading database login |
| **admin** | `api`, `site` | you only (`:8082`, behind TLS, ideally an IP allow-list) | `ADMIN_JWT_SECRET`, `MASTER_KEY`, the console's database login |

**The parts never call each other.** They meet in the database (and in Redis if you choose it). So there are no "service addresses" to wire between them. What each part needs is:

- **The database address**, the same server in every part (`DATABASE_URL`, `SYSTEM_DATABASE_URL`, `MIGRATION_DATABASE_URL`; plus `PRICING_DATABASE_URL` only in the agent and `CONSOLE_DATABASE_URL` only in the console).
- **Its own public address**, set where the part needs to know it:
  - web: `ALLOWED_ORIGINS=https://app.yourdomain` (the address people open).
  - admin: `ADMIN_ALLOWED_ORIGINS=https://admin.yourdomain`.
  - gateway: nothing in the file; the address goes into Meta's dashboard as the webhook callback URL (`https://hooks.yourdomain/webhooks/whatsapp`).
- **Inside a part**, services find each other by name (the web site proxies `/api` to its own `api` service). There is no cross-part link: every part has its own Caddy and its own domain (ADR 0077). Meta's webhook comes in through the gateway's own door (`WEBHOOK_DOMAIN`), never through the web site.
- The same `QUEUE_BACKEND` everywhere (`postgres` by default; `redis` + `REDIS_URL` if you add Redis).

## 2. Settings and the database

**The database** is always an existing Postgres server (a cloud database, or one you run yourself); no script starts one. Put its main
login in `MIGRATION_DATABASE_URL`; the `migrate` part makes sure of the database, the five limited logins and the tables, and writes the
other four URLs into `deploy/.env` (ADR 0072). The login must be able to create roles with `BYPASSRLS`.

**One settings file: `deploy/.env`** (copy `deploy/.env.example`). Every part reads it. Each group in it says which parts use it, and
`deploy/<part>/.env.example` lists exactly the lines that part uses, with the same groups and notes. Notes sit on the same line as the
setting; the start scripts hand docker compose a copy without the notes (`deploy/.env.compose`, git-ignored), because compose would read a
note after an empty value as the value. The file is git-ignored; never commit or paste it.

```powershell
powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 migrate   # first, and after every release
powershell -ExecutionPolicy Bypass -File scripts\stack.ps1 all       # or one part: web | gateway | agent | admin
```

**If Docker on Windows says "error getting credentials ... logon session does not exist"**, run any command through `scripts\nocreds.ps1`,
which hides Docker's saved-login helper for that one run. The lasting fix is to sign out of Windows and back in.

**Who can reach each port.** Every port is this machine only (`127.0.0.1`) until its `*_BIND` setting says otherwise. Each part brings its own
Caddy, which gets and renews its certificate when its domain is set: `SITE_DOMAIN` (web), `WEBHOOK_DOMAIN` (gateway; Meta's callback is
`https://<WEBHOOK_DOMAIN>/webhooks/whatsapp`), `ADMIN_DOMAIN` (console). On each part's server set its `*_BIND=0.0.0.0` and its ports to
80/443. Before go-live set `ADMIN_ALLOWED_IPS` so only your own address can open the console. The agent publishes no port.

**Everything on one server (ADR 0092).** Ports 80/443 can belong to only one program, so set `ONE_SERVER=true`, the three domains (all with DNS
pointing at this server) and leave every `*_PORT` / `*_TLS_PORT` at its default. `scripts/stack.sh all` then starts the edge part last: it alone
listens on 80/443, gets the three certificates, and passes each address to its part on 127.0.0.1. Linux servers only.

### After `git pull`

```powershell
git pull
```

- **Part by part (a real server, or when you only changed one part):** migrations first, then each part with `-Build` so it runs the new code. Check what you filled in with `doctor`.

```powershell
scripts\stack.ps1 db -Build        # applies new migrations (always first)
scripts\stack.ps1 gateway -Build
scripts\stack.ps1 agent -Build
scripts\stack.ps1 web -Build
scripts\stack.ps1 admin -Build     # only if you run the founder console
```

  On Linux or macOS use `scripts/stack.sh <part> --build` the same way. Migrations are append-only and checked: never edit one that has been applied.
- **What to look at in a release:** `git log` and `docs/PROGRESS.md` say what changed; a **new or changed setting** is added to the matching `deploy/<part>/.env.example` (and to `deploy/.env.example`), so compare your file with the example. The release that added the founder login needs `ADMIN_1_PHONE`, `ADMIN_1_EMAIL`, `ADMIN_1_TOTP_SECRET` and `ADMIN_EMAIL_FROM` for the admin part, and the SES settings for sending mail.
- **Roll back:** `git checkout <the previous commit>`, then rebuild the same way. A database migration is not undone by this: restore a backup if one must be reversed.

## 3. Many machines, and copies

Nothing in the code is tied to one machine, because the parts only share the database. A typical layout:

```
 machine A   Postgres (+ Redis, optional)        private network only
 machine B   web      (site + api)   [x2 behind a load balancer if you want]    public app.
 machine C   gateway  (receive public; inbound + send)                          public hooks.
 machine D   agent    (the AI)       [x N, add machines to add capacity]        no public port
 machine E   admin    (console)                                                  admin. (your IP only)
```

For each machine:
1. Install Docker, clone the repository (or build the backend image once and push it to a registry; set `BACKEND_IMAGE` to it in each `.env`).
2. Copy **only that part's** `deploy/<part>/.env.example` to `.env` and fill it in. Put only that part's secrets there (that is what the separation is for).
3. Replace `host.docker.internal` in the database URLs with the database machine's private address. Let that address through the database firewall from the part machines only, allow their logins in `pg_hba.conf`, and add `?sslmode=require` to the URLs if the traffic leaves a trusted network.
4. `scripts/stack.sh <part>`.

**Only some services of a part:** `.\scripts\stack.ps1 gateway -Only receive,inbound` starts just those (also `-Action logs` and `-Action down`). Services: web `api, scheduler, site`; gateway `receive, inbound, send, scheduler`; agent `agent, scheduler`; admin `api, site`.

**Copies (scaling):**
- **agent:** `scripts/stack.sh agent --scale agent=3` on one machine, and/or start the part on more machines. Each copy runs `AGENT_CONCURRENCY` jobs at once. The queue hands a conversation to one worker at a time, so copies never double-reply.
- **gateway:** scale `send` and `inbound` the same way (`--scale send=2`); run several `receive` behind a load balancer (the webhook is stateless).
- **web:** `api` is stateless (signed sessions), so any number of copies behind a load balancer works. Each machine's `site` proxies to its own `api`.
- **schedulers:** run one on every copy of a part if you like. Each part holds a leader lock, so one works and the others stand by.
- **admin:** one is plenty.
- With `QUEUE_BACKEND=postgres` (default) the queue works across machines as is. Redis is optional and must be configured identically everywhere.

**Releases:** run `db` first (changes stay backward compatible for one release), then restart parts in any order, one machine at a time.

## 4. The secrets, and how to get them

**You generate these (nothing to sign up for):**

| Secret | Where | How |
|---|---|---|
| Database passwords (5 roles: `app_owner`, `app_user`, `app_pricing`, `app_system`, `app_console`) | `bootstrap_roles.sql` and each part's database URLs | any strong random string each, e.g. `openssl rand -base64 24` |
| `JWT_SECRET`, `OTP_SECRET` | web (and the same two in admin) | `openssl rand -base64 48` each |
| `ADMIN_JWT_SECRET` | admin only; **must differ** from `JWT_SECRET` | `openssl rand -base64 48` |
| `MASTER_KEY` | gateway **and** admin, the same value | `openssl rand -base64 32`. **Back it up (a password manager plus one offline copy): if it is lost, every shop must reconnect its WhatsApp.** |
| `META_VERIFY_TOKEN` | gateway | make up 32+ random characters; paste the same value into Meta's webhook form |
| Your authenticator secret for the console | `ADMIN_1_TOTP_SECRET` in `deploy/.env`, and the same key in your phone | Made by the console's deployment when empty; the deployment shows its QR and is done only after you type the app's code (ADR 0080). Keep a copy in a password manager. Your number and email are `ADMIN_1_PHONE` and `ADMIN_1_EMAIL` |

**You obtain these from other services:**

- **Meta values** (`META_APP_ID`, `META_APP_SECRET`, `META_CONFIG_ID`). In developers.facebook.com create an app with the WhatsApp use case: App ID and App secret are under App settings > Basic. `META_CONFIG_ID` comes from Facebook Login for Business > Configurations, a configuration with the "WhatsApp Embedded Signup" variation. Set `META_GRAPH_VERSION` to the version your app shows. This needs a verified Meta business; `docs/WHATSAPP_GO_LIVE.md` has the full path, including the Tech Provider review that gates self-serve signup.
- **The platform's own WhatsApp number** (`PLATFORM_SENDER_PHONE_NUMBER_ID`, `PLATFORM_WA_ACCESS_TOKEN`), used for sign-in codes and alerts. Register a number on your own WhatsApp Business account (WhatsApp Manager > Phone numbers; the number id is shown beside it). For the token, in Business settings > Users > **System users**, add a system user, assign it your WhatsApp account as an asset with full control, and **Generate token** with the permissions `whatsapp_business_messaging` and `whatsapp_business_management` and no expiry. Keep it only in the gateway's `.env`. Sign-in codes and alerts use approved templates, so submit `otp_login`, `handoff_alert`, `deal_alert`, `disconnect_alert` and `usage_warning` (texts in `backend/src/salesai/templates.py`) in WhatsApp Manager > Message templates.
- **SMTP for alert email** (`SMTP_HOST`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `ALERT_EMAIL_FROM`, `ALERT_EMAIL_TO`; optional `ALERT_EMAIL_CC`, `ALERT_EMAIL_BCC`, each a comma-separated list). Use any provider: Amazon SES (verify your domain, then create SMTP credentials), Zoho Mail or Brevo (SMTP settings page). Use port 587 with `SMTP_SECURITY=starttls`. The from-address must be one the provider has verified. A personal Gmail is a poor choice (Google blocks automated sending).
- **Domains and TLS:** three hostnames (app, hooks, admin) pointing at your servers, each with a valid certificate (Caddy gets them automatically; Cloudflare tunnels also work). Meta refuses self-signed certificates for the webhook.
- **Optional:** `ALERT_WEBHOOK_URL` (a Slack incoming-webhook URL: Slack > Apps > Incoming Webhooks), `ALERT_WHATSAPP_NUMBERS` (your own number, for Critical only), `REDIS_URL` (a managed Redis, if you use it).
- **Business details for invoices:** `INVOICE_SELLER_NAME`, `INVOICE_SELLER_ADDRESS`, `INVOICE_SELLER_GSTIN`, `PAYMENT_INSTRUCTIONS` (your UPI id or bank details). They come from your registration and GST certificate.

## 4b. Trying everything before you have Meta credentials

`tools/meta-sim` is a separate stand-in for Meta and for phones (Phone view with sign-in codes, shop numbers, chats; an audit per phone; Meta's sign-up popup). The product is not changed or bound to it:
you point the product's own Meta settings at it (`META_GRAPH_BASE`, `META_APP_ID`, `META_APP_SECRET`, `META_VERIFY_TOKEN`, `META_SDK_URL`, `META_SIGNUP_ORIGINS`, the platform sender id and token, `OTP_CHANNEL=whatsapp_cloud`),
and its webhook address is your gateway's `receive`. When you have real credentials, put the real values back; no code changes. Steps and the exact variables: `tools/meta-sim/README.md`. It proves the journey
(sign-in code on a phone, sign-up, connect a number, customer chat, reply) but not Meta's real behaviour (verification, template approval, rate limits).

## 5. Checking it

Run `python -m salesai doctor` with each part's settings loaded (inside a container: `docker compose -f deploy/<part>/docker-compose.yml --env-file deploy/<part>/.env run --rm <service> doctor <role>`, where the role is the service's command: `agent` -> `worker`, `api` -> `api`, `receive` -> `ingress`, admin `api` -> `admin`; this form is untested until your first run). It checks database logins, migrations, the login separation, the model, mail and the Meta token, and names the setting to fix. Each service also answers `/healthz`. If a part cannot start it prints, in plain words, every mandatory setting that is missing (and exits), never a stack trace; `scripts/stack.ps1 <part>` also prints a warning about empty mandatory settings before it starts anything.

Order for a first go-live: database and roles, `.env` files, `db`, `gateway` (then register the webhook in Meta), `web`, `agent`, `admin` (with your three founder settings in its `.env`), `doctor` on each, register your first pilot shop from the console, send a test WhatsApp message. The full checklist is `docs/GO_LIVE_CHECKLIST.md`.
