# 0079: Each part receives only the settings its compose file names (no env_file)

Status: accepted (2026-12-12). Fixes an INV-11 breach introduced by ADR 0071.

## Context
ADR 0071 added `env_file: ../all.env` to the web, gateway, agent and admin compose files so that no setting could go missing. It also
handed every container every line of the file: the agent held the Meta app secret, the master key and the WhatsApp token; the gateway
held the model key; the owner app held the console's secret. INV-11 (each part holds only the secrets it uses) was broken, and the
per-service secret test could not see it because it read only the `environment:` blocks.

## Decision
- `env_file:` is removed from every part. A container receives only what its compose file's `environment:` names.
- Settings that were reachable only through `env_file` and that an operator may want to change are now named where they are used:
  `WAKE_ENABLED`, `WAKE_BACKUP_POLL_MS` (gateway, agent, web), `AGENT_CALLS`, `WORKER_TENANT_CAP` (the agent's worker). They are in
  `deploy/.env.example` and the parts' own lists.
- Other backend fine-tuning settings (retention days, alert timings, recovery timings, token lifetimes) keep their built-in defaults.
  To make one adjustable on a deployment, name it in that part's compose file; the template test then requires it in the templates.
- Test: `test_no_part_is_handed_the_whole_settings_file`. Checked with docker compose itself: all 13 services hold exactly the secrets
  in `EXPECTED_SECRETS`.

## Consequences
- A breach of one part's server exposes that part's secrets only.
- A setting put in `deploy/.env` that no compose file names does not reach any container; `test_every_line_of_the_shared_file...`
  keeps the template free of such lines.

## How to revisit
If a secrets manager replaces the file, load each part's list from `deploy/<part>/.env.example`.
