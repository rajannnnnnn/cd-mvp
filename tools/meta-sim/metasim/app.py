"""Independent Meta simulator + WhatsApp-style test frontend.

It plays Meta toward the product, and plays the customer's phone and the owner's Business app toward a human tester:
  * Webhooks  (sim -> product):  signed POSTs to the product's webhook URL, exactly like Meta (X-Hub-Signature-256, batching not used).
  * Graph API (product -> sim):  POST /{version}/{phone_number_id}/messages and friends, answered with Meta's response/error shapes.
  * UI        (browser -> sim):  /sim/api/*  plus live updates over Server-Sent Events, and the static page at /.

The product is configured only with its normal settings: META_GRAPH_BASE=http://127.0.0.1:<port>, a business access token, and the
webhook callback URL set here. Nothing in the product knows this tool exists, and this tool imports nothing from the product.
"""
from __future__ import annotations

import asyncio
import base64
import csv
import hashlib
import hmac
import io
import json
import random
import re
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, Header, Request
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    Response,
    StreamingResponse,
)
from fastapi.staticfiles import StaticFiles

from metasim import payloads as pl

STATIC = Path(__file__).parent / "static"
# What Meta would hold: the approved templates (name -> language -> body with {{1}} placeholders). Editable data, not product code.
TEMPLATES: dict[str, dict[str, str]] = json.loads((Path(__file__).parent / "templates.json").read_text(encoding="utf-8"))
_PH = re.compile(r"\{\{(\d+)\}\}")


def render_template(name: str, language: str, params: list[str]) -> str | None:
    body = (TEMPLATES.get(name) or {}).get(language) or (TEMPLATES.get(name) or {}).get("en")
    return None if body is None else _PH.sub(lambda m: params[int(m.group(1)) - 1] if int(m.group(1)) <= len(params) else "", body)
WINDOW_S = 24 * 3600
PERSISTED = {"message", "phones", "businesses", "settings", "reset"}      # the events after which the state is saved
SECRET_SETTINGS = {"app_secret", "verify_token", "webhook_url"}                # set from the environment at every start, never read back from the file


@dataclass
class Biz:
    pnid: str
    waba_id: str
    display: str
    name: str
    token: str
    coexistence: bool = True
    kind: str = "business"          # "business" or "platform" (the sender of owner login codes)


@dataclass
class Msg:
    id: str
    pnid: str
    customer: str                   # wa_id (digits)
    direction: str                  # "in" customer->business, "out" business->customer (API), "echo" business app->customer, "p2p" phone->phone
    kind: str
    text: str
    ts: float
    status: str = "sent"            # for "in": sent|delivered|read(by business). for "out"/"echo": accepted|sent|delivered|read|failed
    error: str | None = None
    reply_to: str | None = None
    t_ack_ms: int | None = None     # webhook acknowledgement time (for "in")
    marks: dict[str, float] = field(default_factory=dict)
    template: str | None = None
    media_id: str | None = None
    media_link: str | None = None   # a picture the business sent by link (Cloud API image.link); the phone shows it
    peer: str | None = None         # for "p2p" (one phone to another): the receiving number; `customer` is then the sender


@dataclass
class Settings:
    webhook_url: str = "http://127.0.0.1:8001/webhooks/whatsapp"
    app_secret: str = "dev-app-secret"
    verify_token: str = "dev-verify-token"
    sent_ms: list[int] = field(default_factory=lambda: [300, 800])
    delivered_ms: list[int] = field(default_factory=lambda: [800, 2500])
    read_ms: list[int] = field(default_factory=lambda: [2000, 9000])
    read_receipts: bool = True      # customer has read receipts on
    phone_offline: bool = False     # customer phone offline: sent, never delivered
    fail_next: list[int] = field(default_factory=list)   # error codes applied to the next outbound sends (consumed one per send)
    enforce_window: bool = True


class Sim:
    def __init__(self) -> None:
        self.biz: dict[str, Biz] = {}
        self.phones: dict[str, dict[str, Any]] = {}      # wa_id -> that phone's own settings: contacts, profile name, blocks, pins, layout (every number that has a phone)
        self.msgs: list[Msg] = []
        self.wire: list[dict[str, Any]] = []
        self.settings = Settings()
        self.last_customer_msg: dict[tuple[str, str], float] = {}
        self.typing_until: dict[tuple[str, str], float] = {}
        self.subscribers: list[asyncio.Queue[str]] = []
        self.tasks: set[asyncio.Task[Any]] = set()
        self.client = httpx.AsyncClient(timeout=15)
        self.media: dict[str, tuple[bytes, str]] = {}
        self.signup_codes: dict[str, dict[str, Any]] = {}      # number -> the code a sign-up asked to be sent to that phone (never saved to the file)
        self.signup_verified: dict[str, float] = {}           # number -> when its code was confirmed
        self.state_file: Path | None = None                # set at start-up (SIM_STATE_FILE): where the phones, numbers and chats survive a restart
        self._save_timer: asyncio.TimerHandle | None = None

    # ---------------------------------------------------------------- bus
    def publish(self, kind: str, data: Any) -> None:
        line = json.dumps({"type": kind, "data": data}, ensure_ascii=False, default=str)
        for q in list(self.subscribers):
            q.put_nowait(line)
        if kind in PERSISTED and self.state_file is not None:
            self._dirty()

    # ---------------------------------------------------------------- keeping the phones, numbers and chats across a restart (QA should not have to set up again)
    def _dirty(self) -> None:
        """Save a moment after the last change, not on every one."""
        if self._save_timer is not None:
            return
        try:
            self._save_timer = asyncio.get_running_loop().call_later(1.0, self.save_state)
        except RuntimeError:
            self.save_state()

    def save_state(self) -> None:
        self._save_timer = None
        if self.state_file is None:
            return
        data = {"version": 1, "biz": [asdict(b) for b in self.biz.values()], "phones": self.phones, "msgs": [asdict(m) for m in self.msgs[-3000:]],
                "last_customer_msg": [[p, c, t] for (p, c), t in self.last_customer_msg.items()],
                "settings": {k: v for k, v in asdict(self.settings).items() if k not in SECRET_SETTINGS}}      # the secrets come from the environment on every start
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.state_file)                                                                          # never a half-written file

    def load_state(self) -> bool:
        if self.state_file is None or not self.state_file.exists():
            return False
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            biz = {b["pnid"]: Biz(**b) for b in data["biz"]}
            msgs = [Msg(**m) for m in data["msgs"]]
        except (OSError, ValueError, KeyError, TypeError):
            return False                                                                                     # an unreadable file is ignored: start from the defaults
        self.biz, self.msgs = biz, msgs
        phones = {str(k): _phone_doc(v) for k, v in (data.get("phones") or {}).items() if isinstance(v, dict)}
        for k, name in (data.get("customers") or {}).items():          # a state saved before phones had settings of their own
            phones.setdefault(str(k), _phone_doc({"profile": "" if str(name) == str(k) else str(name)}))
        phones.pop(platform_wa_of(biz), None)                           # the sender of sign-in codes is never a phone, even if an older file made one
        self.phones = phones
        self.last_customer_msg = {(p, c): float(t) for p, c, t in data.get("last_customer_msg", [])}
        for k, v in (data.get("settings") or {}).items():
            if k not in SECRET_SETTINGS and hasattr(self.settings, k):
                setattr(self.settings, k, v)
        return True

    def spawn(self, coro: Any) -> None:
        t = asyncio.create_task(coro)
        self.tasks.add(t)
        t.add_done_callback(self.tasks.discard)

    def log_wire(self, direction: str, **kw: Any) -> dict[str, Any]:
        e = {"id": uuid.uuid4().hex[:8], "t": time.time(), "dir": direction, **kw}
        self.wire.append(e)
        del self.wire[:-500]
        self.publish("wire", e)
        return e

    def msg_out(self, m: Msg) -> dict[str, Any]:
        d = asdict(m)
        d["from"], d["to"] = self.ends(m)
        return d

    def ends(self, m: Msg) -> tuple[str, str]:
        """Who sent it and who it is for, as numbers: a message is always between two numbers, whatever route it took."""
        if m.direction == "p2p":
            return m.customer, m.peer or ""
        b = self.biz.get(m.pnid)
        shop = pl.digits(b.display) if b else ""
        return (m.customer, shop) if m.direction == "in" else (shop, m.customer)

    # ---------------------------------------------------------------- webhooks (sim -> product)
    async def send_webhook(self, payload: dict[str, Any], label: str) -> tuple[int | None, int]:
        raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()
        sig = "sha256=" + hmac.new(self.settings.app_secret.encode(), raw, hashlib.sha256).hexdigest()
        code: int | None = None
        ms = 0
        err = None
        for attempt, wait in enumerate((0, 1, 5, 30), start=1):        # Meta retries a non-200 with decreasing frequency
            if wait:
                await asyncio.sleep(wait)
            t0 = time.perf_counter()
            try:
                r = await self.client.post(self.settings.webhook_url, content=raw, headers={"content-type": "application/json", "x-hub-signature-256": sig})
                code, err = r.status_code, None
            except httpx.HTTPError as e:
                code, err = None, f"{type(e).__name__}: {e}"
            ms = int((time.perf_counter() - t0) * 1000)
            self.log_wire("webhook_out", label=label, attempt=attempt, status=code, ms=ms, error=err, body=payload)
            if code == 200:
                break
        return code, ms

    # ---------------------------------------------------------------- status flow for outbound messages
    def rnd(self, pair: list[int]) -> float:
        return random.uniform(pair[0], pair[1]) / 1000

    async def run_status_flow(self, m: Msg, biz: Biz, fail_code: int | None) -> None:
        s = self.settings
        await asyncio.sleep(self.rnd(s.sent_ms))
        await self._status(m, biz, "failed" if fail_code else "sent", fail_code)
        if fail_code:
            return
        if s.phone_offline or (sim.phones.get(m.customer) or {}).get("offline"):
            return
        await asyncio.sleep(self.rnd(s.delivered_ms))
        await self._status(m, biz, "delivered")
        # read happens when the person opens the chat on their phone (POST /sim/api/phones/{wa}/open), as on a real phone

    async def _status(self, m: Msg, biz: Biz, state: str, fail_code: int | None = None) -> None:
        m.status, m.marks[state] = state, time.time()
        err = None
        if state == "failed" and fail_code:
            _, body = pl.graph_error(fail_code)
            err = {"code": fail_code, "title": body["error"]["message"].split(") ", 1)[-1], "details": body["error"]["error_data"]["details"]}
            m.error = f"{fail_code}: {err['title']}"
        self.publish("message", self.msg_out(m))
        if biz.kind == "business":
            await self.send_webhook(pl.status(biz.waba_id, biz.display, biz.pnid, wamid=m.id, state=state, recipient=m.customer, ts=int(time.time()), error=err),
                                    f"status:{state}")


sim = Sim()
app = FastAPI(title="Meta simulator", docs_url="/sim/docs", openapi_url="/sim/openapi.json")
app.mount("/static", StaticFiles(directory=STATIC), name="static")      # before the catch-all Graph routes below
VER = r"v\d+\.\d+"


def platform_wa_of(biz: dict[str, Biz]) -> str:
    b = next((x for x in biz.values() if x.kind == "platform"), None)
    return pl.digits(b.display) if b else ""


def _digit_list(v: Any, limit: int = 1000) -> list[str]:
    out: list[str] = []
    for x in v if isinstance(v, list) else []:
        d = pl.digits(str(x))
        if d and d not in out:
            out.append(d)
    return out[:limit]


def _clean_patch(p: dict[str, Any]) -> dict[str, Any]:
    """Only what a phone may keep, bounded: a stranger's JSON cannot grow the state file without limit."""
    out: dict[str, Any] = {}
    if "profile" in p:
        out["profile"] = str(p["profile"] or "").strip()[:40]
    if "open" in p:
        out["open"] = bool(p["open"])
    for k in ("offline", "read_receipts", "booted"):
        if k in p:
            out[k] = bool(p[k])                                   # this phone's own network and its own read receipts switch
    if "label" in p:
        out["label"] = str(p["label"] or "").strip()[:24]          # the badge on the phone's frame: what the tester calls this phone
    if isinstance(p.get("contacts"), dict):
        out["contacts"] = {pl.digits(a): str(n).strip()[:60] for a, n in list(p["contacts"].items())[:1000] if pl.digits(a) and str(n).strip()}
    for k in ("cleared", "deleted", "seen"):
        if isinstance(p.get(k), dict):
            out[k] = {pl.digits(a): float(v) for a, v in list(p[k].items())[:1000] if pl.digits(a) and isinstance(v, (int, float))}
    for k in ("pinned", "muted", "unread", "blocked"):
        if k in p:
            out[k] = _digit_list(p[k])
    if isinstance(p.get("hidden"), list):
        out["hidden"] = [str(x)[:80] for x in p["hidden"][-5000:]]
    if isinstance(p.get("layout"), dict):
        out["layout"] = {k: float(p["layout"].get(k, d)) for k, d in (("x", 40), ("y", 40), ("z", 1)) if isinstance(p["layout"].get(k, d), (int, float))}
    return out


def _phone_doc(src: dict[str, Any] | None = None) -> dict[str, Any]:
    d: dict[str, Any] = {"profile": "", "label": "", "open": True, "offline": False, "read_receipts": True, "booted": True, "contacts": {}, "cleared": {}, "deleted": {}, "pinned": [], "muted": [], "unread": [], "seen": {}, "hidden": [],
                         "blocked": [], "layout": {"x": 40, "y": 40, "z": 1}}
    d.update(_clean_patch(src or {}))
    return d


MAX_PHONES = 10                                                      # a tester's desk, not a fleet: no more than ten numbers with a phone


def _default_state(s: Sim = sim) -> None:
    """What exists at a first start: the product's own numbers (the shop and the sender of sign-in codes) and nothing else. No sample phones, contacts or chats."""
    s.biz["sim-pn-1"] = Biz("sim-pn-1", "sim-waba-1", "+919700000001", "Sharma Sarees", "SIMTOKEN-business-1")
    s.biz["sim-platform"] = Biz("sim-platform", "sim-waba-0", "+919700000000", "ChatDeal (platform)", "SIMTOKEN-platform", coexistence=False, kind="platform")


_default_state()


def _auth(authorization: str | None, pnid: str) -> tuple[Biz | None, JSONResponse | None]:
    biz = sim.biz.get(pnid)
    if biz is None:
        body = {"error": {"message": "(#100) Unsupported post request. Object with ID does not exist", "type": "GraphMethodException", "code": 100, "fbtrace_id": "SIMx"}}
        return None, JSONResponse(body, status_code=400)
    tok = (authorization or "").removeprefix("Bearer ").strip()
    if tok != biz.token:
        http, body = pl.graph_error(190)
        return None, JSONResponse(body, status_code=http)
    return biz, None


# ===================================================================== Graph API (product -> sim)
@app.post("/{version}/{pnid}/messages")
async def graph_send(version: str, pnid: str, request: Request, authorization: str | None = Header(default=None)) -> JSONResponse:
    if not re.fullmatch(VER, version):
        return JSONResponse({"error": {"message": "Unknown path components", "code": 2500}}, status_code=400)
    body = await request.json()
    biz, bad = _auth(authorization, pnid)
    sim.log_wire("api_in", method="POST", path=f"/{version}/{pnid}/messages", body=body, ok=bad is None)
    if bad is not None:
        return bad
    assert biz is not None

    if body.get("status") == "read":                                   # mark as read (+ typing indicator)
        mid = body.get("message_id")
        for m in sim.msgs:
            if m.id == mid and m.direction == "in":
                m.status, m.marks["read"] = "read", time.time()
                if body.get("typing_indicator"):
                    sim.typing_until[(pnid, m.customer)] = time.time() + 25
                sim.publish("message", sim.msg_out(m))
                sim.publish("typing", {"pnid": pnid, "customer": m.customer, "until": sim.typing_until.get((pnid, m.customer))})
                return JSONResponse({"success": True})
        http, err = pl.graph_error(131009)
        return JSONResponse(err, status_code=http)

    kind = body.get("type")
    to = pl.digits(str(body.get("to", "")))
    if not to or kind not in ("text", "reaction", "template", "interactive", "image", "audio", "document", "video", "sticker", "location", "contacts"):
        http, err = pl.graph_error(131009 if not to else 131051)
        return JSONResponse(err, status_code=http)
    s = sim.settings
    if s.fail_next:                                                   # injected failure
        code = s.fail_next.pop(0)
        sim.publish("settings", asdict(s))
        if code not in pl.ASYNC_FAILURES:
            http, err = pl.graph_error(code)
            sim.log_wire("api_out", status=http, body=err)
            return JSONResponse(err, status_code=http)
        fail_code: int | None = code
    else:
        fail_code = None
    last = sim.last_customer_msg.get((pnid, to))
    if kind != "template" and s.enforce_window and biz.kind == "business" and (last is None or time.time() - last > WINDOW_S):
        http, err = pl.graph_error(131047)
        sim.log_wire("api_out", status=http, body=err)
        return JSONResponse(err, status_code=http)

    if not phone_exists(to):
        fail_code = fail_code or 131026                             # no phone has this number: accepted, then reported as undeliverable (phones are only made with the create button)
    elif pl.digits(biz.display) in ((sim.phones.get(to) or {}).get("blocked") or []):
        fail_code = fail_code or 131026                             # the person blocked this number
    text = ""
    if kind == "text":
        text = (body.get("text") or {}).get("body", "")
    elif kind == "reaction":
        text = (body.get("reaction") or {}).get("emoji", "")
    elif kind == "template":
        t = body.get("template") or {}
        params = [str(p.get("text", "")) for c in t.get("components") or [] for p in c.get("parameters") or []]
        text = render_template(str(t.get("name")), str((t.get("language") or {}).get("code") or "en"), params) or ""
        if not text:
            err = {"error": {"message": "(#132001) Template name does not exist in the translation", "type": "OAuthException", "code": 132001,
                             "error_data": {"messaging_product": "whatsapp", "details": f"template name ({t.get('name')}) does not exist in {(t.get('language') or {}).get('code')}"}, "fbtrace_id": "SIMx"}}
            sim.log_wire("api_out", status=404, body=err)
            return JSONResponse(err, status_code=404)
    elif kind == "image":
        img = body.get("image") or {}
        if not img.get("link") and not img.get("id"):
            err = {"error": {"message": "(#100) Param image must have a link or an id", "type": "OAuthException", "code": 100, "fbtrace_id": "SIM"}}
            sim.log_wire("api_out", status=400, body=err)
            return JSONResponse(err, status_code=400)
        text = str(img.get("caption") or "")
    else:
        text = f"[{kind}]"
    m = Msg(pl.new_wamid(), pnid, to, "out", kind, text, time.time(), status="accepted", reply_to=(body.get("context") or {}).get("message_id"),
            template=(body.get("template") or {}).get("name") if kind == "template" else None,
            media_link=str((body.get("image") or {}).get("link") or "") or None if kind == "image" else None)
    sim.msgs.append(m)
    sim.typing_until.pop((pnid, to), None)
    sim.publish("message", sim.msg_out(m))
    sim.publish("typing", {"pnid": pnid, "customer": to, "until": None})
    resp = {"messaging_product": "whatsapp", "contacts": [{"input": str(body.get("to")), "wa_id": to}], "messages": [{"id": m.id}]}
    sim.log_wire("api_out", status=200, body=resp)
    sim.spawn(sim.run_status_flow(m, biz, fail_code))
    return JSONResponse(resp)


@app.get("/{version}/oauth/access_token")
async def graph_token(version: str, client_id: str = "", client_secret: str = "", code: str = "") -> JSONResponse:
    sim.log_wire("api_in", method="GET", path=f"/{version}/oauth/access_token", body={"client_id": client_id, "code": code})
    if not code.startswith("sim-code-"):
        return JSONResponse({"error": {"message": "This authorization code has expired or is invalid.", "type": "OAuthException", "code": 100}}, status_code=400)
    pnid = code.removeprefix("sim-code-")
    biz = sim.biz.get(pnid)
    return JSONResponse({"access_token": biz.token if biz else "SIMTOKEN-new", "token_type": "bearer"})


@app.post("/{version}/{waba}/subscribed_apps")
async def graph_subscribe(version: str, waba: str, authorization: str | None = Header(default=None)) -> JSONResponse:
    sim.log_wire("api_in", method="POST", path=f"/{version}/{waba}/subscribed_apps", body={})
    return JSONResponse({"success": True})


@app.get("/{version}/{pnid}")
async def graph_number(version: str, pnid: str, request: Request, fields: str = "", authorization: str | None = Header(default=None)) -> JSONResponse:
    if pnid.startswith("sim-media-"):                                    # the product asks where a voice note or photo can be downloaded
        sim.log_wire("api_in", method="GET", path=f"/{version}/{pnid}", body={})
        if pnid not in sim.media:
            http, err = pl.graph_error(131009)
            return JSONResponse(err, status_code=http)
        return JSONResponse({"id": pnid, "url": f"{str(request.base_url).rstrip('/')}/sim/media/{pnid}", "mime_type": sim.media[pnid][1], "file_size": len(sim.media[pnid][0])})
    if pnid == "me":                                                    # "whose token is this?": the product's deployment check asks it of the platform token
        tok = request.query_params.get("access_token") or (authorization or "").removeprefix("Bearer ").strip()
        owner = next((b for b in sim.biz.values() if b.token == tok), None)
        sim.log_wire("api_in", method="GET", path=f"/{version}/me", body={}, ok=owner is not None)
        if owner is None:
            http, err = pl.graph_error(190)
            return JSONResponse(err, status_code=http)
        return JSONResponse({"id": owner.pnid, "name": owner.name})
    biz, bad = _auth(authorization, pnid)
    sim.log_wire("api_in", method="GET", path=f"/{version}/{pnid}?fields={fields}", body={}, ok=bad is None)
    if bad is not None:
        return bad
    assert biz is not None
    info = {"id": pnid, "display_phone_number": biz.display, "verified_name": biz.name, "quality_rating": "GREEN",
            "is_on_biz_app": biz.coexistence, "platform_type": "CLOUD_API"}
    want = [f.strip() for f in fields.split(",") if f.strip()]
    return JSONResponse({k: v for k, v in info.items() if not want or k in want or k == "id"})


@app.post("/{version}/{pnid}/register")
async def graph_register(version: str, pnid: str) -> JSONResponse:
    sim.log_wire("api_in", method="POST", path=f"/{version}/{pnid}/register", body={})
    return JSONResponse({"success": True})


# ===================================================================== UI API (browser -> sim)
@app.get("/sim/api/state")
async def ui_state() -> dict[str, Any]:
    return {"businesses": [asdict(b) for b in sim.biz.values()], "phones": sim.phones, "reserved": platform_wa(), "messages": [sim.msg_out(m) for m in sim.msgs[-600:]],
            "wire": sim.wire[-200:], "settings": asdict(sim.settings), "typing": {f"{k[0]}|{k[1]}": v for k, v in sim.typing_until.items()}}


@app.get("/sim/api/events")
async def ui_events(request: Request) -> StreamingResponse:
    q: asyncio.Queue[str] = asyncio.Queue()
    sim.subscribers.append(q)

    async def gen() -> Any:
        try:
            yield "retry: 1500\n\n"
            while not await request.is_disconnected():
                try:
                    line = await asyncio.wait_for(q.get(), timeout=15)
                    yield f"data: {line}\n\n"
                except TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            sim.subscribers.remove(q)
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"cache-control": "no-cache"})


@app.post("/sim/api/customer/send")
async def ui_customer_send(body: dict[str, Any]) -> dict[str, Any]:
    pnid, wa = body["pnid"], pl.digits(body["customer"])
    biz = sim.biz[pnid]
    kind = body.get("kind", "text")
    now = time.time()
    if wa == platform_wa():
        return {"error": "reserved"}
    if wa not in sim.phones and len(sim.phones) >= MAX_PHONES:
        return {"error": "limit"}
    if wa not in sim.phones:
        sim.phones[wa] = _phone_doc({"profile": body.get("name") if body.get("name") != wa else ""})
        sim.publish("phones", sim.phones)
    media_id = "sim-media-" + uuid.uuid4().hex[:8] if kind in ("audio", "image") else None
    if media_id:
        data = base64.b64decode(body["media_b64"]) if body.get("media_b64") else (b"" if kind == "audio" else b"\xff\xd8\xff\xd9")
        sim.media[media_id] = (data, body.get("mime") or ("audio/ogg; codecs=opus" if kind == "audio" else "image/jpeg"))
    m = Msg(pl.new_wamid(), pnid, wa, "in", kind, body.get("text") or body.get("emoji") or f"[{kind}]", now, status="sent",
            reply_to=body.get("reply_to") or (body.get("reaction_to") if kind == "reaction" else None), media_id=media_id)
    sim.msgs.append(m)
    if (sim.phones.get(wa) or {}).get("offline"):                  # no network: the message waits on the phone with a clock until it is back online
        m.status = "accepted"
        sim.publish("message", sim.msg_out(m))
        return {"id": m.id, "ack_status": None, "ack_ms": 0, "queued": True}
    sim.last_customer_msg[(pnid, wa)] = now
    sim.publish("message", sim.msg_out(m))
    shop = sim.phones.get(pl.digits(biz.display)) or {}
    if biz.kind != "business" or wa in (shop.get("blocked") or []):    # the reserved sender listens to nobody; a blocked number's message is never delivered
        if biz.kind != "business":
            m.status, m.marks["delivered"] = "delivered", time.time()
            sim.publish("message", sim.msg_out(m))
        return {"id": m.id, "ack_status": None, "ack_ms": 0}
    payload = pl.inbound_message(biz.waba_id, biz.display, pnid, from_wa=wa, name=sim.phones[wa]["profile"] or None, wamid=m.id, ts=int(now), kind=kind,
                                 text=body.get("text"), emoji=body.get("emoji"), reaction_to=body.get("reaction_to"),
                                 media_id=media_id, reply_to=body.get("reply_to"))
    code, ms = await sim.send_webhook(payload, f"message:{kind}")
    m.t_ack_ms = ms
    if code == 200:
        m.status, m.marks["delivered"] = "delivered", time.time()
    sim.publish("message", sim.msg_out(m))
    return {"id": m.id, "ack_status": code, "ack_ms": ms}


@app.post("/sim/api/owner/send")
async def ui_owner_send(body: dict[str, Any]) -> dict[str, Any]:
    """The owner types in the WhatsApp Business app. Meta reports it to the product as an smb_message_echoes webhook (coexistence)."""
    pnid, to = body["pnid"], pl.digits(body["customer"])
    biz = sim.biz[pnid]
    now = time.time()
    if not phone_exists(to):
        return {"error": "not_on_whatsapp"}
    m = Msg(pl.new_wamid(), pnid, to, "echo", "text", body["text"], now, status="sent")
    sim.msgs.append(m)
    sim.typing_until.pop((pnid, to), None)
    sim.publish("message", sim.msg_out(m))
    code, ms = await sim.send_webhook(pl.echo(biz.waba_id, biz.display, pnid, to_wa=to, wamid=m.id, ts=int(now), text=body["text"]), "echo")
    sim.spawn(_echo_ticks(m))
    return {"id": m.id, "ack_status": code, "ack_ms": ms}


async def _echo_ticks(m: Msg) -> None:
    if sim.settings.phone_offline or (sim.phones.get(m.customer) or {}).get("offline") or pl.digits(sim.biz[m.pnid].display) in ((sim.phones.get(m.customer) or {}).get("blocked") or []):
        return
    await asyncio.sleep(sim.rnd(sim.settings.delivered_ms))
    m.status, m.marks["delivered"] = "delivered", time.time()
    sim.publish("message", sim.msg_out(m))


@app.post("/sim/api/customers")
async def ui_add_customer(body: dict[str, Any]) -> dict[str, Any]:
    wa = pl.digits(body["wa_id"])
    if wa == platform_wa():
        return {"error": "reserved"}
    if wa not in sim.phones and len(sim.phones) >= MAX_PHONES:
        return {"error": "limit"}
    doc = sim.phones.setdefault(wa, _phone_doc({}))
    if body.get("name") and body["name"] != body["wa_id"]:
        doc["profile"] = str(body["name"])[:40]
    sim.publish("phones", sim.phones)
    return {k: v["profile"] or k for k, v in sim.phones.items()}


@app.post("/sim/api/businesses")
async def ui_add_business(body: dict[str, Any]) -> dict[str, Any]:
    if body.get("kind") == "platform" and any(b.kind == "platform" for b in sim.biz.values()):
        return {"error": "reserved: there is exactly one sender of sign-in codes"}
    pnid = body.get("pnid") or "sim-pn-" + uuid.uuid4().hex[:6]
    sim.biz[pnid] = Biz(pnid, body.get("waba_id") or "sim-waba-" + uuid.uuid4().hex[:6], body["display"], body.get("name") or body["display"],
                        body.get("token") or "SIMTOKEN-" + uuid.uuid4().hex[:12], bool(body.get("coexistence", True)), body.get("kind", "business"))
    sim.publish("businesses", [asdict(b) for b in sim.biz.values()])
    return asdict(sim.biz[pnid])


@app.post("/sim/api/settings")
async def ui_settings(body: dict[str, Any]) -> dict[str, Any]:
    for k, v in body.items():
        if hasattr(sim.settings, k):
            setattr(sim.settings, k, v)
    sim.publish("settings", asdict(sim.settings))
    return asdict(sim.settings)


@app.post("/sim/api/webhook/verify")
async def ui_verify() -> dict[str, Any]:
    """What Meta does when you save the Callback URL: GET with hub.mode/hub.challenge/hub.verify_token, expect the challenge echoed with 200."""
    ch = str(random.randint(10**8, 10**9))
    try:
        r = await sim.client.get(sim.settings.webhook_url, params={"hub.mode": "subscribe", "hub.challenge": ch, "hub.verify_token": sim.settings.verify_token})
        ok = r.status_code == 200 and r.text.strip() == ch
        sim.log_wire("webhook_verify", status=r.status_code, ok=ok, body={"expected": ch, "got": r.text[:80]})
        return {"ok": ok, "status": r.status_code, "got": r.text[:80]}
    except httpx.HTTPError as e:
        sim.log_wire("webhook_verify", status=None, ok=False, body={"error": str(e)})
        return {"ok": False, "error": str(e)}


@app.post("/sim/api/account-event")
async def ui_account_event(body: dict[str, Any]) -> dict[str, Any]:
    biz = sim.biz[body["pnid"]]
    code, ms = await sim.send_webhook(pl.account_update(biz.waba_id, body["event"], int(time.time()),
                                                        **({"waba_info": {"waba_id": biz.waba_id, "owner_business_id": "sim-owner"},
                                                            "disconnection_info": {"reason": "PRIMARY_INACTIVITY", "initiated_by": "SYSTEM"}} if body["event"] == "PARTNER_REMOVED" else {})),
                                      f"account_update:{body['event']}")
    return {"ack_status": code, "ack_ms": ms}


@app.post("/sim/api/script")
async def ui_script(body: dict[str, Any]) -> dict[str, Any]:
    """Run a scripted customer: steps [{customer, pnid, text, wait_ms}] in order, with real waits, for burst / fragment tests."""
    async def run() -> None:
        for st in body["steps"]:
            await ui_customer_send({"pnid": st["pnid"], "customer": st["customer"], "text": st["text"]})
            await asyncio.sleep(st.get("wait_ms", 0) / 1000)
    sim.spawn(run())
    return {"started": len(body["steps"])}


@app.post("/sim/api/reset")
async def ui_reset() -> dict[str, Any]:
    sim.msgs.clear()
    sim.wire.clear()
    sim.last_customer_msg.clear()
    sim.typing_until.clear()
    for d in sim.phones.values():                                      # the chats go; contacts, profile names, blocks and where each phone sits stay
        d["cleared"], d["deleted"], d["seen"], d["unread"], d["hidden"] = {}, {}, {}, [], []
    sim.publish("reset", {})
    sim.publish("phones", sim.phones)
    return {"ok": True}


# ===================================================================== media the product downloads (voice notes, photos)
@app.get("/sim/media/{media_id}")
async def media_download(media_id: str, authorization: str | None = Header(default=None)) -> Response:
    sim.log_wire("api_in", method="GET", path=f"/sim/media/{media_id}", body={})
    if media_id not in sim.media or not (authorization or "").removeprefix("Bearer ").strip().startswith("SIMTOKEN"):
        return JSONResponse({"error": {"message": "Media not found or token invalid", "code": 100}}, status_code=404)
    data, mime = sim.media[media_id]
    return Response(data, media_type=mime.split(";")[0])


# ===================================================================== a phone: every chat this number has, with the shop and the platform sender
@app.get("/sim/api/phone/{wa}")
async def ui_phone(wa: str) -> dict[str, Any]:
    wa = pl.digits(wa)
    chats = []
    for b in sim.biz.values():
        ms = sorted((m for m in sim.msgs if m.pnid == b.pnid and m.customer == wa), key=lambda m: m.ts)
        last = ms[-1] if ms else None
        chats.append({"pnid": b.pnid, "name": b.name, "display": b.display, "kind": b.kind, "messages": len(ms),
                      "last": {"text": last.text, "ts": last.ts, "direction": last.direction} if last else None})
    chats.sort(key=lambda c: -(c["last"]["ts"] if c["last"] else 0))
    return {"wa": wa, "name": (sim.phones.get(wa) or {}).get("profile") or None, "chats": chats}


# ===================================================================== Meta's sign-up popup, played from outside the product
# The product loads the browser script from META_SDK_URL and accepts the popup's messages from META_SIGNUP_ORIGINS; pointing both at this
# server is all it takes. The popup creates the shop's WhatsApp number here, then answers like Meta's Embedded Signup: a WA_EMBEDDED_SIGNUP
# message with the account and number ids, and an authorization code that the product exchanges at /oauth/access_token.
SDK_JS = """(function(){
  var ORIGIN=(document.currentScript&&new URL(document.currentScript.src).origin)||location.origin;
  window.FB={init:function(o){this._opts=o},
    login:function(cb,opts){
      var w=window.open(ORIGIN+'/sim/app/signup','sim-signup','width=540,height=780');
      function onMsg(e){
        if(e.origin!==ORIGIN)return; var d=e.data||{};
        if(d.sim_code){window.removeEventListener('message',onMsg);cb({authResponse:{code:d.sim_code}})}
        else if(d.sim_cancel){window.removeEventListener('message',onMsg);cb({})}}
      window.addEventListener('message',onMsg);
      var t=setInterval(function(){if(w&&w.closed){clearInterval(t)}},800);}};
  if(window.fbAsyncInit)window.fbAsyncInit();
})();"""

# The sign-up popup is a page of its own (static/signup.html): a Facebook-style login, business portfolio, WhatsApp Business account, phone number with a code sent to that phone, the WhatsApp Business app link, and a review.



@app.get("/sdk.js")
async def sdk_js() -> Response:
    return Response(SDK_JS, media_type="application/javascript", headers={"Access-Control-Allow-Origin": "*"})   # like Meta's script: the page loads it cross-origin


@app.get("/sim/app/signup")
async def signup_popup() -> HTMLResponse:
    return HTMLResponse((STATIC / "signup.html").read_text(encoding="utf-8"))


@app.post("/sim/api/signup/code")
async def signup_code(body: dict[str, Any]) -> Any:
    """What Meta does when a number is added: send a code to it, by text message or by a call. Here it arrives on the simulator's phone with that number, as a notification
    (not a WhatsApp chat: a real code comes by SMS). A new number with no phone here gets its code on the test page itself, so any number can be added."""
    wa = indian_mobile(str(body.get("number") or ""))
    if not wa:
        return JSONResponse({"error": "invalid_number"}, status_code=400)
    if wa == platform_wa() or any(b.kind == "business" and pl.digits(b.display) == wa for b in sim.biz.values()):
        return JSONResponse({"error": "already_connected"}, status_code=409)
    now = time.time()
    recent = [x for x in (sim.signup_codes.get(wa) or {}).get("sent", []) if now - x < 600]
    if len(recent) >= 5:
        return JSONResponse({"error": "too_many"}, status_code=429)
    code = f"{random.randint(0, 999999):06d}"
    sim.signup_codes[wa] = {"code": code, "exp": now + 600, "tries": 0, "sent": [*recent, now]}
    if wa not in sim.phones:                                       # a brand-new number has no phone here to receive the text: this test page shows the code itself (a real one would arrive by SMS)
        sim.log_wire("signup", label="verification code for a number with no phone", body={"to": wa})
        return {"ok": True, "demo_code": code}
    if sim.phones[wa].get("open") is False:                       # the phone receives it: it lights up
        sim.phones[wa]["open"] = True
        sim.publish("phones", sim.phones)
    call = body.get("method") == "call"
    text = ("Automated call. Your WhatsApp Business verification code is " + " ".join(code) + ".") if call else f"{code[:3]}-{code[3:]} is your WhatsApp Business verification code. Don't share this code with anyone."
    sim.publish("sms", {"to": wa, "from": "Voice call" if call else "WhatsApp", "text": text, "ts": now})
    sim.log_wire("signup", label="verification code sent", body={"to": wa, "method": "call" if call else "sms"})
    return {"ok": True}


@app.post("/sim/api/signup/verify")
async def signup_verify(body: dict[str, Any]) -> Any:
    wa = indian_mobile(str(body.get("number") or ""))
    st = sim.signup_codes.get(wa)
    if not st or time.time() > st["exp"]:
        return JSONResponse({"error": "no_code"}, status_code=400)
    if st["tries"] >= 5:
        return JSONResponse({"error": "too_many_tries"}, status_code=429)
    st["tries"] += 1
    if pl.digits(str(body.get("code") or "")) != st["code"]:
        return JSONResponse({"error": "wrong_code", "left": 5 - st["tries"]}, status_code=400)
    sim.signup_verified[wa] = time.time()
    sim.signup_codes.pop(wa, None)
    return {"ok": True}


@app.post("/sim/api/signup/create")
async def signup_create(body: dict[str, Any]) -> Any:
    if body.get("via_popup"):                                       # the popup only creates a number whose code was confirmed; the test-driver calls (without this flag) are not held to it
        wa = indian_mobile(str(body.get("number") or ""))
        if not wa or time.time() - sim.signup_verified.get(wa, 0) > 1800:
            return JSONResponse({"error": "not_verified"}, status_code=403)
    display = body.get("display") or "+919700000099"
    existing = next((b for b in sim.biz.values() if pl.digits(b.display) == pl.digits(display) and b.kind == "business"), None)
    if existing is None:
        pnid = "sim-pn-" + uuid.uuid4().hex[:6]
        existing = Biz(pnid, "sim-waba-" + uuid.uuid4().hex[:6], display, body.get("name") or display, "SIMTOKEN-" + uuid.uuid4().hex[:12], bool(body.get("coexistence", True)))
        sim.biz[pnid] = existing
        sim.publish("businesses", [asdict(b) for b in sim.biz.values()])
    sim.log_wire("signup", label="embedded signup completed", body={"phone_number_id": existing.pnid, "waba_id": existing.waba_id, "display": existing.display, **{k: body[k] for k in ("portfolio", "category", "history") if k in body}})
    return {"phone_number_id": existing.pnid, "waba_id": existing.waba_id, "code": "sim-code-" + existing.pnid, "coexistence": existing.coexistence}


# ===================================================================== phones: real numbers, each with its own contacts, chats and settings
def platform_wa() -> str:
    b = next((x for x in sim.biz.values() if x.kind == "platform"), None)
    return pl.digits(b.display) if b else ""


def indian_mobile(raw: str) -> str:
    """Every phone here is an Indian mobile: +91 and ten digits starting 6 to 9, however it was typed (98000 01001, 098000 01001, +91 98000 01001)."""
    d = pl.digits(raw)
    if len(d) == 11 and d[0] == "0":
        d = d[1:]
    if len(d) == 12 and d.startswith("91"):
        d = d[2:]
    return "91" + d if len(d) == 10 and d[0] in "6789" else ""


def phone_exists(wa: str) -> bool:
    """A number exists in the sandbox if it has a phone, or it is one of the business numbers (the shops' and the reserved sender of sign-in codes)."""
    return bool(wa) and (wa in sim.phones or any(pl.digits(b.display) == wa for b in sim.biz.values()))


@app.post("/sim/api/phones")
async def ui_phone_create(body: dict[str, Any]) -> Any:
    """A new number with a phone: like putting a SIM in. A phone can be closed, never destroyed: the number stays in the sandbox with its chats and contacts."""
    wa = indian_mobile(str(body.get("number") or ""))
    if not wa:
        return JSONResponse({"error": "invalid_number"}, status_code=400)
    if wa == platform_wa():
        return JSONResponse({"error": "reserved"}, status_code=409)         # the one sender of sign-in codes is not a phone
    if wa in sim.phones:
        sim.phones[wa]["open"] = True
    elif len(sim.phones) >= MAX_PHONES:
        return JSONResponse({"error": "limit", "max": MAX_PHONES}, status_code=409)
    else:
        sim.phones[wa] = _phone_doc({"profile": body.get("profile"), "label": body.get("label"), "layout": body.get("layout"), "booted": False})
    sim.publish("phones", sim.phones)
    return {"wa": wa, **sim.phones[wa]}


@app.patch("/sim/api/phones/{wa}")
async def ui_phone_patch(wa: str, body: dict[str, Any]) -> Any:
    wa = pl.digits(wa)
    if wa == platform_wa():
        return JSONResponse({"error": "reserved"}, status_code=409)         # the sender of sign-in codes is not a phone and cannot act as one
    if wa not in sim.phones:
        return JSONResponse({"error": "no_such_phone"}, status_code=404)
    was_offline = bool(sim.phones[wa].get("offline"))
    sim.phones[wa].update(_clean_patch(body))
    sim.publish("phones", sim.phones)
    if was_offline and not sim.phones[wa].get("offline"):
        await _came_online(wa)
    return {"wa": wa, **sim.phones[wa]}


@app.delete("/sim/api/phones/{wa}")
async def ui_phone_delete(wa: str) -> Any:
    """Destroy a phone: the number is no longer on WhatsApp (messages to it fail), and its contacts, settings and place on the desk are gone. What others said to it stays in their chats."""
    wa = pl.digits(wa)
    if wa == platform_wa():
        return JSONResponse({"error": "reserved"}, status_code=409)
    if wa not in sim.phones:
        return JSONResponse({"error": "no_such_phone"}, status_code=404)
    del sim.phones[wa]
    for k in [k for k in sim.typing_until if wa in k]:
        sim.typing_until.pop(k, None)
    sim.publish("phones", sim.phones)
    return {"deleted": wa}


async def _p2p_flow(m: Msg) -> None:
    s = sim.settings
    await asyncio.sleep(sim.rnd(s.sent_ms))
    m.status, m.marks["sent"] = "sent", time.time()
    sim.publish("message", sim.msg_out(m))
    peer = sim.phones.get(m.peer or "")
    if s.phone_offline or peer is None or peer.get("offline") or m.customer in (peer.get("blocked") or []):
        return                                                              # offline or blocked: one tick, never two
    await asyncio.sleep(sim.rnd(s.delivered_ms))
    m.status, m.marks["delivered"] = "delivered", time.time()
    sim.publish("message", sim.msg_out(m))


async def _inbound_webhook(m: Msg) -> None:
    """A customer message that waited on an offline phone reaches the product now."""
    biz = sim.biz.get(m.pnid)
    if biz is None or biz.kind != "business":
        return
    wa = m.customer
    sim.last_customer_msg[(m.pnid, wa)] = time.time()
    if wa in ((sim.phones.get(pl.digits(biz.display)) or {}).get("blocked") or []):
        m.status = "sent"
        sim.publish("message", sim.msg_out(m))
        return
    payload = pl.inbound_message(biz.waba_id, biz.display, m.pnid, from_wa=wa, name=(sim.phones.get(wa) or {}).get("profile") or None, wamid=m.id, ts=int(time.time()),
                                 kind=m.kind, text=m.text if m.kind == "text" else None, emoji=m.text if m.kind == "reaction" else None,
                                 reaction_to=m.reply_to if m.kind == "reaction" else None, media_id=m.media_id, reply_to=m.reply_to if m.kind != "reaction" else None)
    code, ms = await sim.send_webhook(payload, f"message:{m.kind}")
    m.t_ack_ms, m.status = ms, ("delivered" if code == 200 else "sent")
    if code == 200:
        m.marks["delivered"] = time.time()
    sim.publish("message", sim.msg_out(m))


async def _came_online(wa: str) -> None:
    """The network is back: what this phone wrote goes out, and what was waiting for it arrives."""
    for m in list(sim.msgs):
        frm, to = sim.ends(m)
        if frm == wa and m.status == "accepted":
            if m.direction == "p2p":
                sim.spawn(_p2p_flow(m))
            elif m.direction == "in":
                sim.spawn(_inbound_webhook(m))
        elif to == wa and m.status == "sent" and m.direction in ("p2p", "out", "echo"):
            if m.direction == "p2p":
                if frm in ((sim.phones.get(wa) or {}).get("blocked") or []):
                    continue
                m.status, m.marks["delivered"] = "delivered", time.time()
                sim.publish("message", sim.msg_out(m))
            else:
                biz = sim.biz.get(m.pnid)
                if biz is not None:
                    await sim._status(m, biz, "delivered")


@app.post("/sim/api/phones/{wa}/send")
async def ui_phone_send(wa: str, body: dict[str, Any]) -> Any:
    """Send from this phone to a number, whatever the number is: another phone, a shop's number (the product hears it as a customer message), or the sender of
    sign-in codes. A shop's own phone sends as the WhatsApp Business app does."""
    frm, to = pl.digits(wa), pl.digits(str(body.get("to") or ""))
    if frm == platform_wa():
        return JSONResponse({"error": "reserved"}, status_code=409)
    own_shop = next((b for b in sim.biz.values() if b.kind == "business" and pl.digits(b.display) == frm), None)
    if frm not in sim.phones:
        return JSONResponse({"error": "no_such_phone"}, status_code=404)
    if not phone_exists(to) or to == frm:
        return JSONResponse({"error": "not_on_whatsapp"}, status_code=404)
    if to in (sim.phones[frm].get("blocked") or []):
        return JSONResponse({"error": "blocked"}, status_code=409)           # unblock to send, as on a phone
    kind = body.get("kind") or "text"
    target = next((b for b in sim.biz.values() if pl.digits(b.display) == to), None)
    if own_shop is not None:
        if target is None:
            return await ui_owner_send({"pnid": own_shop.pnid, "customer": to, "text": body.get("text") or f"[{kind}]"})
        # anyone can talk to anyone, a shop's number included: the first shop's app sends (its product hears an echo), and the other number receives the message like any other
        text = body.get("text") or f"[{kind}]"
        if own_shop.kind == "business":
            now = time.time()
            wamid = pl.new_wamid()
            await sim.send_webhook(pl.echo(own_shop.waba_id, own_shop.display, own_shop.pnid, to_wa=to, wamid=wamid, ts=int(now), text=text), "echo")
        return await ui_customer_send({**body, "pnid": target.pnid, "customer": frm, "kind": kind})
    if target is not None:
        return await ui_customer_send({**body, "pnid": target.pnid, "customer": frm, "kind": kind})
    media_id = None
    if kind in ("image", "audio"):
        media_id = "sim-media-" + uuid.uuid4().hex[:8]
        sim.media[media_id] = (base64.b64decode(body["media_b64"]) if body.get("media_b64") else b"", body.get("mime") or ("audio/ogg; codecs=opus" if kind == "audio" else "image/jpeg"))
    m = Msg(pl.new_wamid(), "", frm, "p2p", kind, body.get("text") or body.get("emoji") or f"[{kind}]", time.time(), status="accepted",
            reply_to=body.get("reply_to") or (body.get("reaction_to") if kind == "reaction" else None), media_id=media_id, peer=to)
    sim.msgs.append(m)
    sim.publish("message", sim.msg_out(m))
    if not sim.phones[frm].get("offline"):                         # a phone without network keeps the clock until it is back
        sim.spawn(_p2p_flow(m))
    return {"id": m.id}


@app.post("/sim/api/phones/{wa}/open")
async def ui_phone_open(wa: str, body: dict[str, Any]) -> dict[str, Any]:
    """This phone has this chat open: what the other side sent is read (blue ticks), and the product hears it as a read receipt, as on a real phone."""
    me, partner = pl.digits(wa), pl.digits(str(body.get("partner") or ""))
    if me == platform_wa() or (sim.phones.get(me) or {}).get("offline"):
        return {"read": 0}                                         # no network: no read receipt leaves the phone
    n = 0
    for m in list(sim.msgs):
        sender, to = sim.ends(m)
        if to != me or sender != partner or m.status == "read" or not sim.settings.read_receipts or not (sim.phones.get(me) or {}).get("read_receipts", True):
            continue
        if m.direction == "p2p" and m.status == "delivered":
            m.status, m.marks["read"] = "read", time.time()
            sim.publish("message", sim.msg_out(m))
            n += 1
        elif m.direction in ("out", "echo") and m.status == "delivered":
            biz = sim.biz.get(m.pnid)
            if biz is not None:
                await sim._status(m, biz, "read")
                n += 1
        elif m.direction == "in" and m.status in ("sent", "delivered"):    # the shop's own phone opened the customer's chat
            m.status, m.marks["read"] = "read", time.time()
            sim.publish("message", sim.msg_out(m))
            n += 1
    return {"read": n}


@app.post("/sim/api/phones/{wa}/typing")
async def ui_phone_typing(wa: str, body: dict[str, Any]) -> dict[str, Any]:
    me, to = pl.digits(wa), pl.digits(str(body.get("to") or ""))
    if me == platform_wa() or (sim.phones.get(me) or {}).get("offline"):
        return {"ok": False}
    sim.typing_until[(me, to)] = time.time() + 6
    sim.publish("typing", {"from": me, "to": to, "until": sim.typing_until[(me, to)]})
    return {"ok": True}


# ===================================================================== audit: what happened to each message, per phone
def _webhook_attempts() -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for e in sim.wire:
        if e.get("dir") != "webhook_out":
            continue
        for en in (e.get("body") or {}).get("entry", []):
            for ch in en.get("changes", []):
                v = ch.get("value") or {}
                for x in [*v.get("messages", []), *v.get("statuses", [])]:
                    out.setdefault(x.get("id", ""), []).append({"label": e.get("label"), "attempt": e.get("attempt"), "status": e.get("status"), "ms": e.get("ms")})
    return out


def audit_rows(phone: str | None = None, pnid: str | None = None) -> list[dict[str, Any]]:
    wa = pl.digits(phone) if phone else None
    hooks = _webhook_attempts()
    rows = []
    for m in sorted(sim.msgs, key=lambda x: x.ts):
        if (wa and m.customer != wa) or (pnid and m.pnid != pnid):
            continue
        b = sim.biz.get(m.pnid)
        who = {"in": "phone -> business", "out": "business -> phone (API)", "echo": "business app -> phone"}.get(m.direction, m.direction)
        otp = bool(m.template and "otp" in m.template) or (b is not None and b.kind == "platform" and bool(re.search(r"\b\d{6}\b", m.text)) and m.direction == "out")
        rows.append({"time": m.ts, "phone": "+" + m.customer, "business": b.name if b else m.pnid, "business_number": b.display if b else "", "kind_of_business": b.kind if b else "",
                     "direction": who, "type": m.kind, "template": m.template, "text": m.text, "otp": otp, "status": m.status, "error": m.error,
                     "sent_at": m.marks.get("sent"), "delivered_at": m.marks.get("delivered"), "read_at": m.marks.get("read"), "product_ack_ms": m.t_ack_ms,
                     "webhooks_to_product": hooks.get(m.id, []) if m.direction == "in" else [], "id": m.id})
    return rows


def audit_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    ins = [r for r in rows if r["direction"].startswith("phone")]
    acks = [r["product_ack_ms"] for r in ins if r["product_ack_ms"] is not None]
    lat = []
    for i in ins:
        nxt = next((r for r in rows if r["direction"].startswith("business") and r["business"] == i["business"] and r["time"] > i["time"]), None)
        if nxt:
            lat.append(nxt["time"] - i["time"])
    return {"messages": len(rows), "from_phone": len(ins), "to_phone": len(rows) - len(ins), "failed": sum(1 for r in rows if r["status"] == "failed"),
            "otp_codes_delivered": sum(1 for r in rows if r["otp"]), "avg_product_ack_ms": int(sum(acks) / len(acks)) if acks else None,
            "avg_first_reply_s": round(sum(lat) / len(lat), 1) if lat else None,
            "webhook_failures": sum(1 for r in ins for w in r["webhooks_to_product"] if w["status"] != 200)}


@app.get("/sim/api/audit")
async def ui_audit(phone: str | None = None, pnid: str | None = None) -> dict[str, Any]:
    rows = audit_rows(phone, pnid)
    return {"summary": audit_summary(rows), "rows": rows}


@app.get("/sim/api/audit.csv")
async def ui_audit_csv(phone: str | None = None, pnid: str | None = None) -> PlainTextResponse:
    rows = audit_rows(phone, pnid)
    buf = io.StringIO()
    w = csv.writer(buf)
    cols = ["time", "phone", "business", "business_number", "direction", "type", "template", "text", "otp", "status", "error", "sent_at", "delivered_at", "read_at", "product_ack_ms", "id"]
    w.writerow(cols)
    for r in rows:
        w.writerow([time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r[c])) if c in ("time",) else (r[c] if r[c] is not None else "") for c in cols])
    return PlainTextResponse(buf.getvalue(), media_type="text/csv", headers={"content-disposition": 'attachment; filename="meta-sim-audit.csv"'})


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")
