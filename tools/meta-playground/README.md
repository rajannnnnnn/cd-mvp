# Real-Meta playground

Proves the WhatsApp Cloud API keys and the webhook round trip **on their own**, before the product uses them. Standard-library
Python only (3.10+), nothing to install. Not part of the product; the product never imports it.

## Keys
Read from the environment, else from `deploy/all.env` (or `--env FILE`). Secrets are never printed.

| Key | Where in the Meta dashboard |
|---|---|
| `META_APP_ID`, `META_APP_SECRET` | App settings > Basic |
| `META_VERIFY_TOKEN` | any long random text you choose; give the same text to Meta with the callback address |
| `PLATFORM_SENDER_PHONE_NUMBER_ID` | WhatsApp > API Setup > Phone number ID |
| `PLATFORM_WA_ACCESS_TOKEN` | a system-user token (Business settings > System users) with `whatsapp_business_messaging` and `whatsapp_business_management` |
| `META_WABA_ID` (optional) | WhatsApp > API Setup > WhatsApp Business Account ID; found from the token when empty |
| `META_GRAPH_VERSION` | e.g. v21.0 |

## Steps
1. `python tools/meta-playground/playground.py check` — every key, the number, the account and the webhook settings, read-only.
2. `python tools/meta-playground/playground.py subscribe` — only if step 1 says the app is not subscribed to the account.
3. Make the listener public over https, e.g. `cloudflared tunnel --url http://localhost:8099`, then run
   `python tools/meta-playground/playground.py listen --port 8099 --echo`.
4. In the dashboard (WhatsApp > Configuration): callback = the tunnel address, verify token = `META_VERIFY_TOKEN`, tick `messages`.
   The listener prints "handshake: Meta verified this address".
5. `python tools/meta-playground/playground.py send --to 91XXXXXXXXXX --template hello_world --lang en_US` — a real message
   (a template, since the 24-hour window is closed until the customer writes). Statuses arrive in the listener.
6. Reply from that phone: the listener prints the message and, with `--echo`, answers "echo: ..." — receive and send proven end to end.

`templates` lists the account's templates; `selftest` checks the handshake and signature handling offline.
Every signed event is appended to `tools/meta-playground/events.jsonl` (git-ignored): real payloads to record for the product's tests.
