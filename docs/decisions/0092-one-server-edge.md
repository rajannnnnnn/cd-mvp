# 0092 — One server: one HTTPS front door for web, webhook and console

Status: accepted (2026-12-16). Extends ADR 0077 (each part its own door); does not replace it.

## Context
The founder will start with the app and the database on ONE server. ADR 0077 gives the web, gateway and admin parts each their own Caddy,
and each needs ports 80/443 for its certificate. One server has one pair of those ports, so only one part could be public.

## Options
1. One IP address per part on the same server: needs paid extra IPs, and fiddly binding.
2. Route the webhook and the console through the web part's Caddy: ties three parts together and breaks the "no cross-part link" rule.
3. A separate edge part (Caddy on the host network) that alone holds 80/443 and the three certificates, and hands each address to its part's
   own Caddy on 127.0.0.1. Chosen.

## Decision
`ONE_SERVER=true` in deploy/.env. Then `scripts/stack.sh all` starts the parts and, last, `deploy/edge`. For web, gateway and admin the script
blanks that part's own domain and binds it to 127.0.0.1 in its temporary settings copy (deploy/.env is never written), so the part serves plain
http locally; the edge adds HTTPS for SITE_DOMAIN, WEBHOOK_DOMAIN and ADMIN_DOMAIN. A part port of 80 or 443 stops the deployment.
The webhook address still serves only `/webhooks/whatsapp` (and `/healthz`); everything else is 404, as in ADR 0077.
The IP locks (`ALLOW_IPS`) now match `client_ip`, so behind the edge they see the visitor, not 127.0.0.1. The parts' Caddy trusts only private
ranges as proxies and the edge trusts none, so a forwarded address from the internet is never believed (the API reads the first entry).

## Consequences
- Moving to several servers later: set `ONE_SERVER=false`, give each part its own domain, `*_BIND=0.0.0.0` and ports 80/443; nothing else changes.
- The edge uses the host network, so it is for Linux servers (Docker Desktop's host network is not dependable).

## How to revisit
If a load balancer or CDN fronts the parts, drop the edge and point the balancer at the parts' local ports the same way.
