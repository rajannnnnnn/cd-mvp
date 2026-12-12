"""Real-Meta playground: prove the WhatsApp Cloud API keys and the webhook round trip on their own, before the product uses them.

Standard-library Python only (3.10+). Not part of the product and nothing in the product imports it.

    python tools/meta-playground/playground.py check                  read-only: every key, the number, the WABA, webhooks
    python tools/meta-playground/playground.py templates              the message templates and their status
    python tools/meta-playground/playground.py send --to 9198XXXXXXXX --template hello_world --lang en_US
    python tools/meta-playground/playground.py send --to 9198XXXXXXXX --text "hello"      (only inside the 24-hour window)
    python tools/meta-playground/playground.py listen --port 8099 [--echo]   receive webhooks (Meta needs a public https address)
    python tools/meta-playground/playground.py subscribe              subscribe the app to the WABA (needed for webhooks)
    python tools/meta-playground/playground.py selftest               offline: the webhook handshake and signature checks

Keys come from the environment, else from deploy/all.env (or --env FILE). Secrets are never printed.
    META_APP_ID, META_APP_SECRET
    WHATSAPP_ACCESS_TOKEN, WHATSAPP_PHONE_NUMBER_ID, WHATSAPP_BUSINESS_ACCOUNT_ID, WHATSAPP_GRAPH_API_VERSION,
    WHATSAPP_WEBHOOK_VERIFY_TOKEN, WHATSAPP_TEST_RECIPIENT (the default `send --to`)
    (the product's names also work: META_VERIFY_TOKEN, META_GRAPH_VERSION, PLATFORM_SENDER_PHONE_NUMBER_ID,
     PLATFORM_WA_ACCESS_TOKEN, META_WABA_ID; the WHATSAPP_* name wins when both are set)
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import hmac
import json
import os
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
GRAPH = "https://graph.facebook.com"
NEEDED_SCOPES = ("whatsapp_business_messaging", "whatsapp_business_management")

# ---------------------------------------------------------------------------------------------------------------- settings

def read_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.split(" #", 1)[0].strip().strip('"').strip("'")
        out[k.strip()] = v
    return out


class Keys:
    def __init__(self, env_file: Path):
        f = read_env_file(env_file)
        self.source = env_file

        def get(*names: str, default: str = "") -> str:
            for n in names:
                if os.environ.get(n):
                    return os.environ[n].strip()
            for n in names:
                if f.get(n):
                    return f[n]
            return default
        self.app_id = get("META_APP_ID")
        self.app_secret = get("META_APP_SECRET")
        # the names in the Meta dashboard's own sample (WHATSAPP_*) are read too, so keys can be pasted as they were given
        self.verify_token = get("WHATSAPP_WEBHOOK_VERIFY_TOKEN", "META_VERIFY_TOKEN")
        self.version = get("WHATSAPP_GRAPH_API_VERSION", "META_GRAPH_VERSION", default="v21.0")
        self.phone_number_id = get("WHATSAPP_PHONE_NUMBER_ID", "META_PHONE_NUMBER_ID", "PLATFORM_SENDER_PHONE_NUMBER_ID")
        self.token = get("WHATSAPP_ACCESS_TOKEN", "META_ACCESS_TOKEN", "PLATFORM_WA_ACCESS_TOKEN")
        self.waba_id = get("WHATSAPP_BUSINESS_ACCOUNT_ID", "META_WABA_ID")
        self.test_recipient = get("WHATSAPP_TEST_RECIPIENT")

    @property
    def app_token(self) -> str:
        return f"{self.app_id}|{self.app_secret}"

    def missing(self, *names: str) -> list[str]:
        label = {"app_id": "META_APP_ID", "app_secret": "META_APP_SECRET", "verify_token": "WHATSAPP_WEBHOOK_VERIFY_TOKEN",
                 "phone_number_id": "WHATSAPP_PHONE_NUMBER_ID", "token": "WHATSAPP_ACCESS_TOKEN"}
        return [label[n] for n in names if not getattr(self, n)]


# ---------------------------------------------------------------------------------------------------------------- output

USE_COLOR = sys.stdout.isatty()


def _c(code: str, s: str) -> str:
    return f"\033[{code}m{s}\033[0m" if USE_COLOR else s


def ok(msg: str) -> None:
    print(_c("32", "  PASS ") + msg)


def bad(msg: str, hint: str = "") -> None:
    print(_c("31", "  FAIL ") + msg + (("\n         " + hint) if hint else ""))


def warn(msg: str) -> None:
    print(_c("33", "  WARN ") + msg)


def info(msg: str) -> None:
    print("       " + msg)


def head(msg: str) -> None:
    print("\n" + _c("1", msg))


# ---------------------------------------------------------------------------------------------------------------- Graph API

class GraphError(Exception):
    def __init__(self, status: int, body: dict[str, Any]):
        e = body.get("error") or {}
        self.status, self.code, self.subcode = status, e.get("code"), e.get("error_subcode")
        self.message = e.get("message") or str(body)[:200]
        self.trace = e.get("fbtrace_id")
        super().__init__(f"HTTP {status} code {self.code}{'/' + str(self.subcode) if self.subcode else ''}: {self.message}")


def graph(keys: Keys, method: str, path: str, *, token: str, params: dict[str, Any] | None = None,
          body: dict[str, Any] | None = None) -> dict[str, Any]:
    url = f"{GRAPH}/{keys.version}/{path.lstrip('/')}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")             # never in the URL, so it is never in a log
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310 - fixed https host
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            payload = json.loads(e.read() or b"{}")
        except ValueError:
            payload = {}
        raise GraphError(e.code, payload) from None


# ---------------------------------------------------------------------------------------------------------------- check

def check(keys: Keys) -> int:
    print(f"Real-Meta key check  (keys from {'environment / ' if any(os.environ.get(k) for k in ('META_APP_ID', 'PLATFORM_WA_ACCESS_TOKEN')) else ''}{keys.source}; Graph {keys.version})")
    failures = 0
    gone = keys.missing("app_id", "app_secret", "verify_token", "phone_number_id", "token")
    if gone:
        bad("missing: " + ", ".join(gone), f"put them in {keys.source} (or the environment) and run this again")
        failures += 1

    head("1. The app (META_APP_ID + META_APP_SECRET)")
    app_ok = False
    if keys.app_id and keys.app_secret:
        try:
            app = graph(keys, "GET", keys.app_id, token=keys.app_token, params={"fields": "id,name"})
            ok(f"app {app.get('name')!r} ({app.get('id')}): the id and the secret belong together")
            app_ok = True
        except GraphError as e:
            bad(str(e), "check META_APP_ID and META_APP_SECRET (App settings > Basic in the Meta developer dashboard)")
            failures += 1

    head("2. The access token (PLATFORM_WA_ACCESS_TOKEN)")
    wabas: list[str] = []
    if keys.token and app_ok:
        try:
            d = graph(keys, "GET", "debug_token", token=keys.app_token, params={"input_token": keys.token}).get("data", {})
            if not d.get("is_valid"):
                bad("the token is not valid: " + str((d.get("error") or {}).get("message", "expired or revoked")), "make a new system-user token")
                failures += 1
            else:
                ok(f"valid, type {d.get('type')}, for app {d.get('app_id')}")
                if str(d.get("app_id")) != str(keys.app_id):
                    bad(f"the token belongs to app {d.get('app_id')}, not META_APP_ID {keys.app_id}", "use a token made for this app")
                    failures += 1
                exp = int(d.get("expires_at") or 0)
                if exp == 0:
                    ok("never expires (a system-user token, right for production)")
                else:
                    when = dt.datetime.fromtimestamp(exp, dt.UTC).strftime("%Y-%m-%d %H:%M UTC")
                    warn(f"expires {when}: a temporary token. Production needs a system-user token that never expires")
                scopes = set(d.get("scopes") or [])
                lacking = [s for s in NEEDED_SCOPES if s not in scopes]
                if lacking:
                    bad("missing permissions: " + ", ".join(lacking), "give the system user these permissions and make the token again")
                    failures += 1
                else:
                    ok("permissions: " + ", ".join(NEEDED_SCOPES))
                for g in d.get("granular_scopes") or []:
                    if g.get("scope") == "whatsapp_business_management":
                        wabas = [str(t) for t in g.get("target_ids") or []]
        except GraphError as e:
            bad(str(e))
            failures += 1
    elif keys.token:
        warn("not checked: the app keys did not pass, and the token is checked with them")

    head("3. The phone number (PLATFORM_SENDER_PHONE_NUMBER_ID)")
    if keys.phone_number_id and keys.token:
        try:
            n = graph(keys, "GET", keys.phone_number_id, token=keys.token, params={"fields": ",".join([
                "display_phone_number", "verified_name", "quality_rating", "code_verification_status", "name_status",
                "platform_type", "status", "messaging_limit_tier", "throughput"])})
            ok(f"{n.get('display_phone_number')} as {n.get('verified_name')!r}")
            info(f"status {n.get('status')}, platform {n.get('platform_type')}, quality {n.get('quality_rating')}, "
                 f"name {n.get('name_status')}, verification {n.get('code_verification_status')}")
            info(f"messaging limit {n.get('messaging_limit_tier')}, throughput {(n.get('throughput') or {}).get('level')}")
            if n.get("platform_type") not in (None, "CLOUD_API"):
                bad(f"platform is {n.get('platform_type')}, not CLOUD_API", "register the number for the Cloud API (POST /{id}/register with a PIN)")
                failures += 1
        except GraphError as e:
            bad(str(e), "check the number id (WhatsApp > API Setup) and that the token can see this number")
            failures += 1

    head("4. The WhatsApp Business Account")
    waba = keys.waba_id or (wabas[0] if wabas else "")
    if not waba:
        warn("no WABA id: set META_WABA_ID (WhatsApp > API Setup) to check webhooks and templates")
    elif keys.token:
        try:
            w = graph(keys, "GET", waba, token=keys.token, params={"fields": "id,name,currency,timezone_id"})
            ok(f"WABA {w.get('name')!r} ({w.get('id')})" + ("" if keys.waba_id else "  (found from the token; set META_WABA_ID to pin it)"))
            nums = graph(keys, "GET", f"{waba}/phone_numbers", token=keys.token, params={"fields": "id,display_phone_number"}).get("data", [])
            if keys.phone_number_id and keys.phone_number_id not in {str(x.get("id")) for x in nums}:
                bad("the phone number is not in this WABA", "set META_WABA_ID to the WABA that owns the number")
                failures += 1
            else:
                ok(f"the number belongs to it ({len(nums)} number(s) in the WABA)")
            subs = graph(keys, "GET", f"{waba}/subscribed_apps", token=keys.token).get("data", [])
            ids = {str((s.get("whatsapp_business_api_data") or {}).get("id") or s.get("id")) for s in subs}
            if str(keys.app_id) in ids:
                ok("the app is subscribed to the WABA: its webhooks will be sent")
            else:
                bad("the app is NOT subscribed to the WABA: no webhook will arrive", "run: playground.py subscribe")
                failures += 1
        except GraphError as e:
            bad(str(e))
            failures += 1

    head("5. The app's webhook (callback address and fields)")
    if app_ok:
        try:
            subs = graph(keys, "GET", f"{keys.app_id}/subscriptions", token=keys.app_token).get("data", [])
            wa = next((s for s in subs if s.get("object") == "whatsapp_business_account"), None)
            if not wa:
                warn("no WhatsApp webhook set on the app yet: set the callback address and META_VERIFY_TOKEN in the dashboard (WhatsApp > Configuration)")
            else:
                fields = [f.get("name") for f in wa.get("fields") or []]
                (ok if wa.get("active") else warn)(f"callback {wa.get('callback_url')}  active={wa.get('active')}")
                if "messages" in fields:
                    ok("subscribed fields: " + ", ".join(sorted(fields)))
                else:
                    bad("the 'messages' field is not subscribed", "tick 'messages' under Webhook fields (WhatsApp > Configuration)")
                    failures += 1
        except GraphError as e:
            warn(f"could not read the webhook settings: {e}")

    print()
    if failures:
        print(_c("31", f"{failures} problem(s) found."))
        return 1
    print(_c("32", "Everything checked works."))
    return 0


# ---------------------------------------------------------------------------------------------------------------- templates, send, subscribe

def templates(keys: Keys) -> int:
    waba = keys.waba_id or _waba_from_token(keys)
    if not waba:
        bad("no WABA id", "set META_WABA_ID")
        return 1
    data = graph(keys, "GET", f"{waba}/message_templates", token=keys.token,
                 params={"fields": "name,status,language,category", "limit": 100}).get("data", [])
    for t in sorted(data, key=lambda t: (t.get("status") != "APPROVED", t.get("name"))):
        print(f"  {t.get('status'):<10} {t.get('category'):<14} {t.get('language'):<7} {t.get('name')}")
    print(f"{len(data)} template(s)")
    return 0


def _waba_from_token(keys: Keys) -> str:
    try:
        d = graph(keys, "GET", "debug_token", token=keys.app_token, params={"input_token": keys.token}).get("data", {})
    except GraphError:
        return ""
    for g in d.get("granular_scopes") or []:
        if g.get("scope") == "whatsapp_business_management" and g.get("target_ids"):
            return str(g["target_ids"][0])
    return ""


def send(keys: Keys, to: str, text: str | None, template: str | None, lang: str) -> int:
    gone = keys.missing("phone_number_id", "token")
    if gone:
        bad("missing: " + ", ".join(gone))
        return 1
    to = "".join(ch for ch in to if ch.isdigit())
    if template:
        body = {"messaging_product": "whatsapp", "to": to, "type": "template", "template": {"name": template, "language": {"code": lang}}}
    else:
        body = {"messaging_product": "whatsapp", "to": to, "type": "text", "text": {"body": text or "Hello from the ChatDeal playground"}}
    try:
        r = graph(keys, "POST", f"{keys.phone_number_id}/messages", token=keys.token, body=body)
    except GraphError as e:
        hints = {131047: "outside the 24-hour window: send a template instead (--template hello_world --lang en_US)",
                 131030: "this number is not in the test recipients list (development mode: add it under API Setup)",
                 132001: "no such template in this language: run `templates`",
                 190: "the token is expired or invalid"}
        bad(str(e), hints.get(int(e.code or 0), ""))
        return 1
    mid = (r.get("messages") or [{}])[0].get("id")
    ok(f"accepted by Meta: message {mid} to +{to}")
    info("delivery and read receipts arrive as webhooks: watch `listen`")
    return 0


def subscribe(keys: Keys) -> int:
    waba = keys.waba_id or _waba_from_token(keys)
    if not waba:
        bad("no WABA id", "set META_WABA_ID")
        return 1
    try:
        r = graph(keys, "POST", f"{waba}/subscribed_apps", token=keys.token)
    except GraphError as e:
        bad(str(e))
        return 1
    (ok if r.get("success") else bad)(f"subscribe the app to WABA {waba}: {r}")
    return 0 if r.get("success") else 1


# ---------------------------------------------------------------------------------------------------------------- webhooks

def verify_signature(app_secret: str, raw: bytes, header: str | None) -> bool:
    """The same rule as the product: X-Hub-Signature-256 = sha256=<hex HMAC-SHA256 of the raw body, keyed by the app secret>."""
    if not header or not header.startswith("sha256=") or not app_secret:
        return False
    expected = hmac.new(app_secret.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


def summarize(event: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for entry in event.get("entry") or []:
        for ch in entry.get("changes") or []:
            v, field = ch.get("value") or {}, ch.get("field")
            if field != "messages":
                out.append(f"{field}: {json.dumps(v)[:200]}")
                continue
            pnid = (v.get("metadata") or {}).get("phone_number_id")
            for m in v.get("messages") or []:
                body = (m.get("text") or {}).get("body") or m.get("type")
                out.append(f"MESSAGE from +{m.get('from')} to number {pnid}: {body!r}  (id {m.get('id')})")
            for s in v.get("statuses") or []:
                err = "; ".join(f"{e.get('code')} {e.get('title')}" for e in s.get("errors") or [])
                out.append(f"STATUS {s.get('status')} for +{s.get('recipient_id')} (message {s.get('id')})" + (f"  ERROR {err}" if err else ""))
            for e in v.get("errors") or []:
                out.append(f"ERROR {e.get('code')} {e.get('title')}: {e.get('message')}")
    return out or [json.dumps(event)[:300]]


def make_handler(keys: Keys, log_path: Path, echo: bool) -> type[BaseHTTPRequestHandler]:
    class Hook(BaseHTTPRequestHandler):
        def log_message(self, *a: Any) -> None:       # quiet: the events themselves are printed
            pass

        def _send(self, code: int, body: bytes = b"", ctype: str = "text/plain") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802 - Meta's subscription handshake
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            mode, token, challenge = (q.get(k, [""])[0] for k in ("hub.mode", "hub.verify_token", "hub.challenge"))
            if mode == "subscribe" and keys.verify_token and hmac.compare_digest(token, keys.verify_token):
                print(_c("32", "handshake: Meta verified this address (verify token matches)"))
                self._send(200, challenge.encode())
            elif mode:
                print(_c("31", "handshake REFUSED: the verify token Meta sent is not META_VERIFY_TOKEN"))
                self._send(403, b"forbidden")
            else:
                self._send(200, b"meta playground: listening")

        def do_POST(self) -> None:  # noqa: N802
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            signed = verify_signature(keys.app_secret, raw, self.headers.get("X-Hub-Signature-256"))
            self._send(200 if signed else 401)                     # answer first and fast, as the product does (NFR-1)
            stamp = dt.datetime.now().strftime("%H:%M:%S")
            if not signed:
                print(_c("31", f"{stamp} REJECTED: bad or missing signature (is META_APP_SECRET the app's secret?)"))
                return
            try:
                event = json.loads(raw)
            except ValueError:
                print(_c("31", f"{stamp} signed but not JSON"))
                return
            with log_path.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"received_at": dt.datetime.now(dt.UTC).isoformat(), "event": event}) + "\n")
            for line in summarize(event):
                print(f"{stamp} {line}")
            if echo:
                for entry in event.get("entry") or []:
                    for ch in entry.get("changes") or []:
                        for m in (ch.get("value") or {}).get("messages") or []:
                            if m.get("type") == "text":
                                threading.Thread(target=send, args=(keys, m["from"], "echo: " + m["text"]["body"], None, ""), daemon=True).start()
    return Hook


def listen(keys: Keys, port: int, echo: bool, host: str = "0.0.0.0") -> int:  # noqa: S104 - a webhook receiver must be reachable
    gone = keys.missing("app_secret", "verify_token")
    if gone:
        bad("missing: " + ", ".join(gone))
        return 1
    log_path = HERE / "events.jsonl"
    srv = ThreadingHTTPServer((host, port), make_handler(keys, log_path, echo))
    print(f"Listening on http://{host}:{port}  (every signed event is appended to {log_path})")
    print("Meta needs a public https address that reaches this port, e.g.:  cloudflared tunnel --url http://localhost:" + str(port))
    print("Then in the dashboard (WhatsApp > Configuration): callback = that address, verify token = META_VERIFY_TOKEN, tick 'messages'.")
    if echo:
        print("--echo: every text message is answered with 'echo: <text>' (proves receive + send end to end)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


def selftest() -> int:
    """Offline: the handshake and the signature checks against a local listener. No key and no network to Meta needed."""
    class K(Keys):
        def __init__(self) -> None:
            self.app_id, self.app_secret, self.verify_token, self.version = "1", "test-app-secret", "test-verify-token", "v21.0"
            self.phone_number_id = self.token = self.waba_id = self.test_recipient = ""
            self.source = Path("(selftest)")
    keys, log_path = K(), HERE / "selftest-events.jsonl"
    srv = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(keys, log_path, echo=False))
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base, fails = f"http://127.0.0.1:{port}", 0

    def call(method: str, path: str, body: bytes | None = None, sig: str | None = None) -> tuple[int, bytes]:
        req = urllib.request.Request(base + path, data=body, method=method)
        if sig:
            req.add_header("X-Hub-Signature-256", sig)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:  # noqa: S310 - local
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def expect(name: str, got: Any, want: Any) -> None:
        nonlocal fails
        if got == want:
            ok(name)
        else:
            bad(f"{name}: got {got!r}, want {want!r}")
            fails += 1

    print("Self-test (offline)")
    expect("handshake with the right token echoes the challenge", call("GET", "/?hub.mode=subscribe&hub.verify_token=test-verify-token&hub.challenge=42"), (200, b"42"))
    expect("handshake with a wrong token is refused", call("GET", "/?hub.mode=subscribe&hub.verify_token=nope&hub.challenge=42")[0], 403)
    event = {"object": "whatsapp_business_account", "entry": [{"changes": [{"field": "messages", "value": {
        "metadata": {"phone_number_id": "123"}, "messages": [{"from": "919800000000", "id": "wamid.T", "type": "text", "text": {"body": "hi"}}]}}]}]}
    raw = json.dumps(event).encode()
    good = "sha256=" + hmac.new(b"test-app-secret", raw, hashlib.sha256).hexdigest()
    expect("a correctly signed event is accepted", call("POST", "/", raw, good)[0], 200)
    expect("a wrongly signed event is rejected", call("POST", "/", raw, "sha256=" + "0" * 64)[0], 401)
    expect("an unsigned event is rejected", call("POST", "/", raw)[0], 401)
    expect("a changed body fails the signature", call("POST", "/", raw + b" ", good)[0], 401)
    expect("the event is summarised", summarize(event)[0].startswith("MESSAGE from +919800000000"), True)
    srv.shutdown()
    log_path.unlink(missing_ok=True)
    print("all passed" if not fails else f"{fails} failed")
    return 1 if fails else 0


# ---------------------------------------------------------------------------------------------------------------- main

def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Real-Meta playground (WhatsApp Cloud API)")
    p.add_argument("--env", default=str(ROOT / "deploy" / "all.env"), help="settings file (default: deploy/all.env)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    sub.add_parser("templates")
    sub.add_parser("subscribe")
    sub.add_parser("selftest")
    s = sub.add_parser("send")
    s.add_argument("--to", help="the customer's number with country code, e.g. 919812345678 (default: WHATSAPP_TEST_RECIPIENT)")
    s.add_argument("--text")
    s.add_argument("--template")
    s.add_argument("--lang", default="en_US")
    li = sub.add_parser("listen")
    li.add_argument("--port", type=int, default=8099)
    li.add_argument("--echo", action="store_true")
    a = p.parse_args(argv)
    if a.cmd == "selftest":
        return selftest()
    keys = Keys(Path(a.env))
    try:
        if a.cmd == "check":
            return check(keys)
        if a.cmd == "templates":
            return templates(keys)
        if a.cmd == "subscribe":
            return subscribe(keys)
        if a.cmd == "send":
            to = a.to or keys.test_recipient
            if not to:
                bad("no recipient", "give --to 91XXXXXXXXXX or set WHATSAPP_TEST_RECIPIENT")
                return 1
            return send(keys, to, a.text, a.template, a.lang)
        return listen(keys, a.port, a.echo)
    except urllib.error.URLError as e:
        bad(f"could not reach Meta: {e.reason}", "check this machine's internet access to graph.facebook.com")
        return 1


if __name__ == "__main__":
    sys.exit(main())
