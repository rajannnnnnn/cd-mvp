# Meta simulator and phones (a stand-in for Meta, for trying the product before you have Meta credentials)

**Separate from the product.** Its own folder, its own process or container, no imports in either direction, nothing of it in the product's deployed parts.
The product reaches it only through its normal settings (the Meta address, app id and secret, tokens, the browser sign-up script), and it reaches the
product only through the webhook address you give it, signing every webhook as Meta does. To go live with real Meta, change those settings back; nothing in the product changes.

## What it is
Meta (the Graph API and signed webhooks, the sign-up popup, template store, the 24-hour rule, errors you can inject) **and a desk of real-looking phones** that chat with each other and with the product.
Nothing on a phone says whether it is a shop or a customer: a phone is a number.

**The desk**
* **Phones** (top left) opens the list of phones. Click a phone to open or close it, or drag its card onto the desk: a small preview follows the pointer and the full phone appears where you drop it. A phone remembers where it sits and whether it is open, across restarts (the volume `meta-sim-data`).
* **+ Add phone**: any Indian mobile (+91 is fixed, you type ten digits), with an optional name shown on the phone's frame. At most 10 phones. A brand-new phone boots once (logo, loading, WhatsApp) before it is usable. A phone can be closed, or deleted (the number is then not on WhatsApp). The one number that sends sign-in codes is reserved: it can never be a phone.
* A first start has **no sample phones, contacts or chats**: only the product's own numbers (the shop and the code sender).

**On a phone** (it behaves like WhatsApp): a chat appears only after the first message; **new chat** finds only numbers that exist here, **new contact** saves a name on that one phone only; unread badges, pin, mute, mark unread, block, clear chat, delete chat; ticks (clock, one, two, blue; red ! when it fails), message times with seconds, "typing…", a heads-up banner and a sound for a message on a chat you are not looking at. Settings has the phone's own name and its **read receipts** switch.

**Developer tools** (top right, closed until you need them)
* **Logs**: every webhook sent to the product (status, milliseconds, retries) and every call received; click a row for the raw message. Filters: to the product, from the product, failures.
* **Network**: for the highlighted phone (the one you clicked last): switch its network off. Then messages to it stay at one tick, what it sends waits with a clock, it sends no read receipts or typing, and it shows "Waiting for network…"; when it is back it catches up.
* **Verify webhook** checks the connection to the product. There is deliberately no button that wipes everything at once.

**Sign-in codes** sent by the product arrive on the phone that has that number, from the reserved number, as an ordinary message. A number with no phone cannot receive anything (the send fails as undeliverable).

## Run it
```
cd tools/meta-sim
pip install -r requirements.txt
python -m metasim --port 9100 --webhook-url http://127.0.0.1:8001/webhooks/whatsapp --app-secret <META_APP_SECRET> --verify-token <META_VERIFY_TOKEN>
```
or in Docker: copy `.env.example` to `.env`, then `docker compose --env-file .env up -d --build` (settings `SIM_*`, no code changes). Open http://127.0.0.1:9100/.

## Point the product at it (settings only; Test controls > "Settings to copy into the product" prints these)
```
# gateway
META_GRAPH_BASE=http://host.docker.internal:9100     # http://127.0.0.1:9100 when the gateway runs on the host
META_APP_ID=sim-app   META_CONFIG_ID=sim-config   META_APP_SECRET=<same as the simulator>   META_VERIFY_TOKEN=<same>
OTP_CHANNEL=whatsapp_cloud   PLATFORM_SENDER_PHONE_NUMBER_ID=sim-platform   PLATFORM_WA_ACCESS_TOKEN=SIMTOKEN-platform
# web (what the browser loads)
META_APP_ID=sim-app   META_CONFIG_ID=sim-config   META_SDK_URL=http://localhost:9100/sdk.js   META_SIGNUP_ORIGINS=http://localhost:9100
```
Then sign up as a shop owner with a phone you add on the desk (the code appears on that phone), press **Connect WhatsApp** (the popup is the simulator's: it creates the shop's number),
and chat to that number from another phone. `e2e/drive_local_product.py` does the whole journey through HTTP as a check.

## Tests
`pip install -r requirements.txt pytest && pytest tests` (the simulator alone) and `pytest contract` (the product's own Meta code against it; skips if the product is not installed).

---

## Reference (how the original simulator was described)

Independent of the product: its own folder, its own process, no imports either way. The product talks to it exactly as it would talk to Meta.

```
cd tools/meta-sim
pip install -r requirements.txt
python -m metasim --port 9100 --webhook-url http://127.0.0.1:8001/webhooks/whatsapp --app-secret <META_APP_SECRET> --verify-token <META_VERIFY_TOKEN>
```
Open http://127.0.0.1:9100/ — you are the customer's phone (or, with the toggle, the owner's WhatsApp Business app).

Point the product at it with its normal settings only: `META_GRAPH_BASE=http://127.0.0.1:9100`, the `META_APP_SECRET` / `META_VERIFY_TOKEN`
used above, and a number whose `phone_number_id` and access token are the ones listed in the Settings tab.

| Direction | What the simulator does |
|---|---|
| sim → product | Signed webhooks (`X-Hub-Signature-256`): customer messages (text, voice, photo), statuses (sent, delivered, read, failed), owner echoes (`smb_message_echoes`), `account_update`. Retries a non-200 like Meta. GET handshake via "Verify webhook". |
| product → sim | `POST /{version}/{phone_number_id}/messages` (text, reaction, template…, mark-as-read with typing indicator), `GET /{version}/{id}?fields=`, `oauth/access_token`, `subscribed_apps`, `register`. Meta's real response and error shapes; token check (190), 24-hour window (131047), injected failures (130429, 131049 …). |
| browser | Chat view with ticks and typing, owner mode, wire log of every webhook and API call, timing table, settings, scripted customers (fragments/bursts). Live over Server-Sent Events. |

Payload shapes follow `docs/WHATSAPP_WEBHOOK_REFERENCE.md`. All timings shown are wall-clock through whatever is connected; if the model is the
LLM bridge, they are not product latency.
