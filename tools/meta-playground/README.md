# Real-Meta playground

Proves the WhatsApp Cloud API keys and the webhook round trip **on their own**, before the product uses them. Standard-library
Python only (3.10+), nothing to install. Not part of the product; the product never imports it.

## Keys
Copy `.env.example` to `.env` in this folder and fill it (or set them in the environment, or `--env FILE`). Exactly these 8 are read,
nothing else. `.env` is git-ignored. Secrets are never printed.

| Key | Whose | Where in the Meta dashboard |
|---|---|---|
| `META_APP_ID`, `META_APP_SECRET` | ours | App settings > Basic |
| `WHATSAPP_GRAPH_API_VERSION` | ours | e.g. v25.0 |
| `WHATSAPP_WEBHOOK_VERIFY_TOKEN` | ours | any long random text you choose; give the same text to Meta with the callback address |
| `WHATSAPP_ACCESS_TOKEN` | client | a system-user token (Business settings > System users) with `whatsapp_business_messaging` and `whatsapp_business_management` |
| `WHATSAPP_PHONE_NUMBER_ID` | client | WhatsApp > API Setup > Phone number ID |
| `WHATSAPP_BUSINESS_ACCOUNT_ID` | client | WhatsApp > API Setup > WhatsApp Business Account ID (found from the token when empty) |
| `WHATSAPP_TEST_RECIPIENT` | test | your own phone with country code, e.g. 91XXXXXXXXXX: the default `send --to` |

## Steps
1. `python tools/meta-playground/playground.py check` — every key, the number, the account and the webhook settings, read-only.
2. `python tools/meta-playground/playground.py subscribe` — only if step 1 says the app is not subscribed to the account.
3. Make the listener public over https, e.g. `cloudflared tunnel --url http://localhost:8099`, then run
   `python tools/meta-playground/playground.py listen --port 8099 --echo`.
4. In the dashboard (WhatsApp > Configuration): callback = the tunnel address, verify token = `WHATSAPP_WEBHOOK_VERIFY_TOKEN`, tick `messages`.
   The listener prints "handshake: Meta verified this address".
5. `python tools/meta-playground/playground.py send --template hello_world --lang en_US` (to `WHATSAPP_TEST_RECIPIENT`) — a real message
   (a template, since the 24-hour window is closed until the customer writes). Statuses arrive in the listener.
6. Reply from that phone: the listener prints the message and, with `--echo`, answers "echo: ..." — receive and send proven end to end.

`templates` lists the account's templates; `selftest` checks the handshake and signature handling offline.
Every signed event is appended to `tools/meta-playground/events.jsonl` (git-ignored): real payloads to record for the product's tests.
