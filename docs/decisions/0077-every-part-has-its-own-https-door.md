# 0077: Every part has its own HTTPS door; the webhook comes in through the gateway's own Caddy

Status: accepted (2026-12-12)

## Context
Production runs every part (web, gateway, agent, admin) on its own server. Web and admin already had their own Caddy
(ADR 0050 follow-ups). Meta's webhook, the door every customer message comes through, reached the gateway's `receive`
only through the **web** site's Caddy (`/webhooks/*` → `WEBHOOK_UPSTREAM`). So a web deploy, a frontend build or a web
crash cut off incoming WhatsApp messages, and the gateway could not run on a server of its own. That breaks NFR-1 (the
webhook answers fast and independently) and the separation the parts exist for.

## Options
1. **A separate Caddy in each part** (web, gateway, admin), each with its own domain and certificate.
2. **One common proxy** (one Caddy or a cloud load balancer) in front of every part, routing by domain/path.
3. Keep the webhook on the web site.

| | 1 separate | 2 common | 3 as was |
|---|---|---|---|
| A web deploy/crash stops customer messages | no | no (but the proxy is a shared single point of failure) | **yes** |
| Fits one server per part | yes | needs an extra proxy server or load balancer + private links | no |
| Extra hop | none | one | one (through web) |
| Extra running cost | none | ~₹1,500–2,000/month (server or load balancer) | none |
| Public machines | each part's server, ports 80/443 only, to its own Caddy | only the proxy | web + gateway |

## Decision
Option 1. `chatdeal-gateway` gets a `proxy` service (`caddy:2-alpine`, `deploy/gateway/Caddyfile`):
- `WEBHOOK_DOMAIN` set → Caddy gets and renews a certificate; empty → plain http on :80 (local).
- It serves `/webhooks/whatsapp` (to `receive:8000`) and `/healthz`; everything else is 404; request bodies over 2 MB are refused.
- Ports `WEBHOOK_BIND` (default 127.0.0.1), `WEBHOOK_PORT` 8090, `WEBHOOK_TLS_PORT` 8445; on the gateway's server: 0.0.0.0, 80, 443.
- Meta's callback becomes `https://<WEBHOOK_DOMAIN>/webhooks/whatsapp`.

The web site no longer proxies `/webhooks` (`INGRESS_UPSTREAM` / `WEBHOOK_UPSTREAM` removed). `receive` stays published on
127.0.0.1:8001 for this machine only (the simulator and local tests post there).

## Consequences
- Customer messages no longer depend on the web part at all.
- Three small Caddys (web, gateway, admin), one per server, each with its own certificate volume.
- An image rebuild of the web site is needed for the Caddyfile change; the gateway only pulls `caddy:2-alpine`.
- Tests: `test_deploy_files.py` checks the gateway door serves only the webhook and health, and that web has no webhook route.

## How to revisit
If many servers make a single public entry worth it, put a cloud load balancer in front of these Caddys (option 2) without
changing them; move the certificates to the load balancer then.
