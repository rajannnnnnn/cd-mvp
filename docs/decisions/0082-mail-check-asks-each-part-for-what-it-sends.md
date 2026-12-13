# 0082: The mail check asks each part for what it really sends with

Status: accepted (2026-12-12). Corrects the role list of the SES check (founder rule of 12 Dec 2026 kept: a part that sends mail does not deploy without SES).

## Context
After ADR 0079 a part receives only the settings its compose file names. The shop API then failed its start-up check ("SES ... missing"):
the check asked the API for the SES keys and the alert addresses, but the API never sends mail. It queues it (mail_outbox) and the web
part's timers deliver it (scheduler.py). The console sends its own sign-in codes, from ADMIN_EMAIL_FROM to FOUNDER_EMAIL, yet was asked
for the alert addresses.

## Decision
- The web part's timers (scheduler): SES keys and region, ALERT_EMAIL_FROM, ALERT_EMAIL_TO, as before.
- The console: SES keys and region, ADMIN_EMAIL_FROM, FOUNDER_EMAIL.
- The shop API: no SES check and no SES key (INV-11). The web part still cannot come up without SES: its scheduler checks it.

## Consequences
The API holds two fewer secrets. A wrong SES key shows on the web scheduler and the console, which are the parts that would fail to send.

## How to revisit
If the API ever sends mail itself, give it the keys in deploy/web/docker-compose.yml and put "api" back in the check's role list.
