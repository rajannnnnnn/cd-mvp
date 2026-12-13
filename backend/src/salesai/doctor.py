"""`python -m salesai doctor`: the check to run after filling in the configuration and before opening the doors.

Every check says what it found and, when something is wrong, what to change. Nothing here changes data. Checks that need a service the shop has
not set up yet (email, the platform's WhatsApp token) are skipped with the setting to fill in; a model that is not real (the local stand-in) is
reported as such. Exit code 0 when nothing failed, 1 otherwise."""
from __future__ import annotations

import asyncio
import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Literal

import psycopg
from pydantic import BaseModel

from salesai.config import Settings
from salesai.db import check_logins, check_separation
from salesai.migrate import migrations_dir
from salesai.modules.agent import prompts
from salesai.modules.agent.llm import factory
from salesai.modules.agent.llm.base import LLMRequest, cost_micros_inr
from salesai.modules.agent.models import PlannerOutput
from salesai.modules.alerting.email_sink import SesNotReady, ses_check, smtp_check

Status = Literal["ok", "fail", "skip"]


@dataclass(frozen=True)
class Check:
    name: str
    status: Status
    detail: str
    hint: str = ""


class _Ping(BaseModel):
    ok: bool


async def _connect(url: str) -> psycopg.AsyncConnection[Any]:
    return await psycopg.AsyncConnection.connect(url, connect_timeout=20, autocommit=True)


async def _database(s: Settings) -> Check:
    ok, detail, hint = await check_logins(s)
    return Check("database", "ok" if ok else "fail", detail, hint)


async def _migrations(s: Settings) -> Check:
    want = sorted(f.stem for f in migrations_dir().glob("*.sql") if not f.name.startswith("_"))
    try:
        async with await _connect(s.migration_database_url or s.system_database_url) as c:
            rows = await (await c.execute("SELECT version FROM schema_migrations")).fetchall()
    except Exception as e:  # noqa: BLE001
        return Check("migrations", "fail", f"could not read schema_migrations: {plain(e)}", "Run the migrations first: python -m salesai migrate (deploy/migrate).")
    missing = [v for v in want if v not in {r[0] for r in rows}]
    if missing:
        return Check("migrations", "fail", f"{len(missing)} not applied, first: {missing[0]}", "Run the migration job (python -m salesai migrate) before starting any part.")
    return Check("migrations", "ok", f"{len(want)} applied")


# What the error means, in plain words, in front of the raw error (founder, 13 Dec 2026: every start-up failure states the issue).
_PLAIN = [
    (r"\b401\b|User not found|invalid[_ ]api[_ ]key|Incorrect API key|Unauthorized", "the API key is wrong, deleted or expired: put a valid key in deploy/.env"),
    (r"\b402\b|insufficient[_ ]credits|insufficient_quota|exceeded your current quota", "the account is out of credit: top it up with the provider"),
    (r"\b403\b|AccessDenied|not authorized to perform", "the key works but lacks a permission: add the action named here to its IAM/user policy"),
    (r"\b404\b|model.*not found|No endpoints found|NoSuchBucket", "the thing named does not exist: check the model name, bucket or URL"),
    (r"\b429\b|rate.?limit|Throttling", "too many requests right now: wait a minute and run again"),
    (r"InvalidClientTokenId|InvalidAccessKeyId", "the access key ID is wrong or deleted"),
    (r"SignatureDoesNotMatch", "the secret key does not match the access key ID"),
    (r"MessageRejected|not verified", "SES refuses the mail: verify the sender (and, in the sandbox, the recipients) in that region"),
    (r"Timeout|timed out|ConnectError|Name or service not known|getaddrinfo|Connection refused|EndpointConnectionError", "could not reach the service: check this machine's network, firewall or proxy, and the URL"),
    (r"password authentication failed", "the database password is wrong"),
]


def plain(e: object) -> str:
    """The raw error with its meaning in front, e.g. "the API key is wrong ... (AuthenticationError: 401 User not found)"."""
    raw = f"{type(e).__name__}: {e}" if isinstance(e, BaseException) else str(e)
    for pat, meaning in _PLAIN:
        if re.search(pat, raw, re.I):
            return f"{meaning} ({raw[:160]})"
    return raw[:200]


async def _media(s: Settings) -> Check:
    """Pictures (ADR 0064): S3 is required for every deployment (founder, 11 Dec 2026): one real write to the bucket (ADR 0083).
    WhatsApp fetches each picture from a link, so pictures kept in the database (MEDIA_STORAGE=db, the tests' setting) never deploy."""
    from salesai.media import MediaStore
    store = MediaStore(s)
    if store.backend != "s3":
        return Check("pictures", "fail", "pictures are not in S3 (MEDIA_STORAGE=db)",
                     "Set MEDIA_STORAGE=s3, S3_BUCKET, S3_ACCESS_KEY_ID and S3_SECRET_ACCESS_KEY (S3_REGION optional) in deploy/web, gateway and agent .env; the one command asks for them.")
    problem = await store.check_reachable()
    if problem:
        return Check("pictures", "fail", f"the S3 bucket {s.s3_bucket} could not be written: {plain(problem)}",
                     "Check S3_BUCKET and the access keys (they need s3:GetBucketLocation, s3:PutObject, s3:GetObject and s3:DeleteObject on the bucket).")
    # one random file the database says is in S3 (a picture or an invoice PDF) should really be there: a writable but wrong bucket shows as a warning
    url = s.system_database_url              # the platform login: the shop login sees no rows without a business (row security)
    if not url:
        return Check("pictures", "ok", f"S3 bucket {s.s3_bucket}: written (no database login here to pick a stored file)")
    try:
        async with await _connect(url) as c:
            row = await (await c.execute(
                """SELECT k FROM (SELECT object_key AS k FROM media_images WHERE storage='s3' AND object_key IS NOT NULL
                                  UNION ALL SELECT pdf_key FROM invoices WHERE pdf_key IS NOT NULL) f ORDER BY random() LIMIT 1""")).fetchone()
    except Exception as e:  # noqa: BLE001
        return Check("pictures", "skip", f"S3 bucket {s.s3_bucket} written; WARNING: the stored files could not be listed: {plain(e)}",
                     "Check this part's database login (SYSTEM_DATABASE_URL) and that the migrations ran.")
    if row is None:
        return Check("pictures", "ok", f"S3 bucket {s.s3_bucket}: written (no stored file yet to look for)")
    missing = await store.check_stored(row[0])
    if missing:
        # a warning, never a block (founder, 13 Dec 2026): the write above is what decides whether the part starts
        return Check("pictures", "skip", f"S3 bucket {s.s3_bucket} written; WARNING: the stored file {row[0]} is not there: {missing}",
                     "S3_BUCKET, S3_PREFIX or the account may point at another bucket than the one the pictures and invoices were saved in; the keys also need s3:GetObject.")
    return Check("pictures", "ok", f"S3 bucket {s.s3_bucket}: written, and a stored file ({row[0].rsplit('/', 1)[-1]}) found")


async def _separation(s: Settings) -> Check:
    problems = await check_separation(s)
    if problems:
        return Check("separation", "fail", "; ".join(problems), "Re-run db/bootstrap_roles.sql and the migrations as the owner: the grants are applied every time.")
    return Check("separation", "ok", "floors and console secrets are out of reach of the shop and platform logins")


async def _model(s: Settings, *, strict: bool = False) -> Check:
    """A real call to the model, per stage. `strict` (a deployment check): the stand-in model is a failure, not a skip: a deployment without a working model is not done."""
    stages = [st for st in factory.STAGES if s.llm_stage_provider(st) != "local"]
    if not stages:
        return Check("model", "fail" if strict else "skip", "the local stand-in is configured: replies are rule-based, not from a real model",
                     "Set LLM_PROVIDER (openai_compat or anthropic), its API key and base URL in deploy/agent/.env.")
    try:
        llm = factory.make_llm(s)
    except Exception as e:  # noqa: BLE001
        return Check("model", "fail", f"the model settings are not usable: {e}", "Fix LLM_PROVIDER / LLM_MODEL_* / LLM_PRICES (a model needs a price: [input, output, cached, cache-write] USD per 1M tokens).")
    done = []
    for st in stages:
        req = LLMRequest(stage=st, system='Reply with JSON exactly {"ok": true}.', input={"ping": 1}, model=getattr(s, f"llm_model_{st}"),
                         prompt_ref="doctor.v1", max_tokens=60, effort=getattr(s, f"llm_effort_{st}", None))
        try:
            r = await llm.generate(req, _Ping)
        except Exception as e:  # noqa: BLE001
            return Check("model", "fail", f"{st}: {plain(e)}", f"Check LLM_PROVIDER_{st.upper()} / LLM_PROVIDER, the API key, OPENAI_COMPAT_BASE_URL and LLM_MODEL_{st.upper()}.")
        done.append(f"{st} {r.model} {r.latency_ms}ms")
    return Check("model", "ok", "; ".join(done))


# ---------------------------------------------------------------- the real-prompt model probe (a deployment check)
# The same prompts, the same output limits, the same effort and the same structured-output request as a customer turn, on a made-up shop, so that what fails in a deployment fails
# here and not on the first customer. A reply that stops short, a reply that is not valid JSON for the schema, a host that returns no usage (so no cost can be recorded), a model
# with no price, text that comes back garbled, a model that invents product ids, a call that takes longer than a customer would wait: each is a failure with the setting to change.
_PROBE_VARIANT = "3f0c2d9e-5b1a-4c7e-9a64-0d2f6b8e1a11"
_PROBE_PRODUCT = "7a9e1c44-2d3b-4f10-8c55-9b6d0e2a4f22"
_PROBE_SLOW_MS = 25_000          # a customer would not wait longer for one step
_PROBE_NEAR_LIMIT = 0.85         # an answer that used this share of its limit will be cut off on a longer chat


def _probe_candidates() -> list[dict[str, Any]]:
    c: dict[str, Any] = {k: None for k in ("variant_id", "product_id", "product_name", "variant_name", "description", "category", "attributes", "product_attributes",
                                          "availability", "is_default", "variant_count")}
    c.update(variant_id=_PROBE_VARIANT, product_id=_PROBE_PRODUCT, product_name="Green Cotton Saree", variant_name="default", description="Soft handloom cotton saree with a zari border.",
             category="Sarees", attributes={}, product_attributes={}, availability="in_stock", is_default=True, variant_count=1)
    return [c]


def _garbled(text: str) -> bool:
    return "\ufffd" in text or "Ã" in text or "à¤" in text or "à®" in text           # the signs of UTF-8 read as Latin-1 (a proxy or host that re-encodes)


def _judge(st: str, res: Any, limit: int, s: Settings) -> str | None:
    """None when the call was healthy, else what is wrong with it."""
    if res.input_tokens <= 0 or res.output_tokens <= 0:
        return "the host returned no token usage, so the cost of a turn cannot be recorded"
    if cost_micros_inr(res.model, res.input_tokens, res.output_tokens, cache_read=res.cache_read_tokens, cache_write=res.cache_write_tokens) <= 0:
        return f"the model {res.model} has no price, so a turn would be recorded as free (set LLM_PRICES)"
    if res.output_tokens >= _PROBE_NEAR_LIMIT * (limit + s.openai_compat_thinking_tokens):
        return f"the answer used {res.output_tokens} of its {limit + s.openai_compat_thinking_tokens} tokens: on a longer chat it will be cut off"
    if res.latency_ms > _PROBE_SLOW_MS:
        return f"the call took {res.latency_ms // 1000} s: a customer would not wait that long"
    return None


async def _model_probe(s: Settings) -> Check:
    stages = [st for st in factory.STAGES if s.llm_stage_provider(st) != "local"]
    if not stages:
        return Check("model", "fail", "the local stand-in is configured: replies are rule-based, not from a real model",
                     "Set LLM_PROVIDER (openai_compat or anthropic), its API key and base URL in deploy/agent/.env: a deployment needs a real model.")
    try:
        llm = factory.make_llm(s.model_copy(update={"tiering_enabled": False}))      # the probe is about the model: rules in front of the planner (ADR 0039) would answer it without one
    except Exception as e:  # noqa: BLE001
        return Check("model", "fail", f"the model settings are not usable: {e}", "Fix LLM_PROVIDER / LLM_MODEL_* / LLM_PRICES (a model needs a price: [input, output, cached, cache-write] USD per 1M tokens).")
    now = "2026-12-03T10:30:00+05:30"
    cand = _probe_candidates()
    history = [{"who": "customer", "sender": "customer", "kind": "text", "body": "Hi"}, {"who": "assistant (you, the AI)", "sender": "ai", "kind": "text", "body": "Hello! Welcome to Probe Sarees. How can I help you today?"}]
    business = {"name": "Probe Sarees", "profile": {"about": "A small saree shop.", "hours": "10am to 8pm, every day", "delivery": "Free delivery within the city"}, "sales": {}}
    # ONE call (founder, 12 Dec 2026: "just one should be enough"): the planner with its real prompt proves the key, the model, the host,
    # the JSON answer and the token limits. The other steps use the same key and host.
    cases = [("Do you have a green cotton saree? What is the price?", "en", "latin")]
    done: list[str] = []
    for text, lang, script in cases:
        pr = prompts.load("planner")
        planner_in = {"trigger": "reply", "now": now, "business": business, "candidates": cand,
                      "conversation": {"lead_stage": "new", "qualification": {}, "summary": None, "history": history},
                      "unanswered": [{"id": "00000000-0000-4000-8000-000000000001", "kind": "text", "text": text}], "customer": {"name": None, "style": {}}}
        req = LLMRequest("planner", pr.text, planner_in, s.llm_model_planner, pr.ref, max_tokens=1200, cache_keys=("business",), effort=s.llm_effort_planner)
        try:
            res = await llm.generate(req, PlannerOutput)
        except Exception as e:  # noqa: BLE001
            return Check("model", "fail", f"planner ({lang}): {plain(e)}", "Check the API key, OPENAI_COMPAT_BASE_URL / the network path to the host, LLM_MODEL_PLANNER, and OPENAI_COMPAT_THINKING_TOKENS / LLM_EFFORT_PLANNER if the reply was cut off.")
        bad = _judge("planner", res, 1200, s)
        out: PlannerOutput = res.output
        if bad is None and any(str(ref.variant_id) != _PROBE_VARIANT for ref in out.product_refs):
            bad = "the model named a product that was not in the list it was given"
        if bad is None and (_garbled(out.rationale) or _garbled(out.language) or _garbled(out.script)):
            bad = "text came back garbled (the host or a proxy re-encodes it)"
        if bad:
            return Check("model", "fail", f"planner ({lang}): {bad}", "See the setting named; LLM_PRICES, OPENAI_COMPAT_THINKING_TOKENS, LLM_EFFORT_PLANNER, LLM_MODEL_PLANNER, the host, the network.")
        done.append(f"planner/{lang} {res.latency_ms}ms {res.output_tokens}/{1200 + s.openai_compat_thinking_tokens}tok")

    return Check("model", "ok", "one real call with the planner's prompt, complete and valid: " + "; ".join(done))


async def _email(s: Settings, send: bool) -> Check:
    if s.email_transport == "ses":
        if not (s.alert_emails and s.ses_region and s.alert_email_from):
            return Check("email", "skip", "alert email is not set up", "Fill in ALERT_EMAIL_TO, ALERT_EMAIL_FROM, SES_REGION (and SES_ACCESS_KEY_ID / SES_SECRET_ACCESS_KEY) in deploy/web/.env; or set EMAIL_TRANSPORT=smtp and SMTP_HOST.")
        try:
            note = await asyncio.to_thread(ses_check, s.ses_region, s.ses_access_key_id, s.ses_secret_access_key, s.alert_email_from, s.alert_emails, send=send)
        except Exception as e:  # noqa: BLE001
            return Check("email", "fail", plain(e), "Check SES_REGION (the region where the sender is verified), the access key and secret, and that ALERT_EMAIL_FROM (and in the SES sandbox ALERT_EMAIL_TO) is verified in SES.")
        return Check("email", "ok", note + ("; test message sent to " + ", ".join(s.alert_emails) if send else "; add --send-test-mail to send one"))
    if not (s.alert_emails and s.smtp_host and s.alert_email_from):
        return Check("email", "skip", "alert email is not set up", "Fill in ALERT_EMAIL_TO, ALERT_EMAIL_FROM, SMTP_HOST (and SMTP_USERNAME / SMTP_PASSWORD) in deploy/web/.env.")
    try:
        await asyncio.to_thread(smtp_check, s.smtp_host, s.smtp_port, s.smtp_security, s.smtp_username, s.smtp_password, s.alert_email_from, s.alert_emails, send=send)
    except Exception as e:  # noqa: BLE001
        return Check("email", "fail", plain(e), "Check SMTP_HOST, SMTP_PORT, SMTP_SECURITY (starttls/ssl), the username and password, and that ALERT_EMAIL_FROM is an address the provider allows.")
    return Check("email", "ok", ("test message sent to " if send else "logged in; add --send-test-mail to send one to ") + ", ".join(s.alert_emails))


def _graph_me(s: Settings) -> str:
    url = f"{s.meta_graph_base}/{s.meta_graph_version}/me?access_token={s.platform_wa_access_token}"
    with urllib.request.urlopen(url, timeout=10) as r:  # noqa: S310 - the base is configuration (https://graph.facebook.com)
        return str(json.loads(r.read()).get("id", "?"))


async def _meta(s: Settings) -> Check:
    if not s.platform_wa_access_token:
        return Check("meta", "skip", "PLATFORM_WA_ACCESS_TOKEN is not set", "Needed for sign-in codes and platform alerts over WhatsApp (OTP_CHANNEL=whatsapp_cloud): deploy/gateway/.env.")
    try:
        who = await asyncio.to_thread(_graph_me, s)
    except urllib.error.HTTPError as e:
        return Check("meta", "fail", f"Meta answered {e.code}", "The platform token is rejected or expired: create a new system-user token in Meta Business settings.")
    except Exception as e:  # noqa: BLE001
        return Check("meta", "fail", plain(e), "Could not reach Meta: check the server's outbound network and META_GRAPH_BASE.")
    return Check("meta", "ok", f"token accepted (id {who})")


SES_NEEDS = ("SES_REGION", "SES_ACCESS_KEY_ID", "SES_SECRET_ACCESS_KEY", "ALERT_EMAIL_FROM", "ALERT_EMAIL_TO")          # the timers: alerts and shop mail
SES_NEEDS_CONSOLE = ("SES_REGION", "SES_ACCESS_KEY_ID", "SES_SECRET_ACCESS_KEY", "ADMIN_EMAIL_FROM", "ADMIN_1_EMAIL")    # the console: its sign-in codes (to each admin, ADR 0085)


async def _ses(s: Settings) -> Check:
    """Mail (founder, 12 Dec 2026: Amazon SES is mandatory for every deployment, like S3). The parts that send mail: the web part's
    timers (receipts and support mail to shops, alerts to the founder) and the console (its sign-in codes, from ADMIN_EMAIL_FROM to
    ADMIN_1_EMAIL and ADMIN_2_EMAIL). The shop API only queues mail, so it holds no SES key (INV-11, ADR 0082). Each is asked for what it sends with.
    A real call that proves the keys and the region (SES's send limit); nothing is sent. Not skippable, not even in development."""
    console = s.role == "admin"
    needs = SES_NEEDS_CONSOLE if console else SES_NEEDS
    have = {"SES_REGION": s.ses_region, "SES_ACCESS_KEY_ID": s.ses_access_key_id, "SES_SECRET_ACCESS_KEY": s.ses_secret_access_key,
            "ALERT_EMAIL_FROM": s.alert_email_from, "ALERT_EMAIL_TO": ",".join(s.alert_emails),
            "ADMIN_EMAIL_FROM": s.admin_email_from, "ADMIN_1_EMAIL": s.admin_1_email}
    missing = [k for k in needs if not have[k]]
    if s.email_transport != "ses":
        missing.insert(0, "EMAIL_TRANSPORT=ses")
    if missing:
        return Check("email", "fail", "Amazon SES is not set up: " + ", ".join(missing) + (" is" if len(missing) == 1 else " are") + " missing",
                     "Fill in " + ", ".join(needs) + " in deploy/.env (EMAIL_TRANSPORT=ses); " + needs[3] + " must be verified in SES.")
    try:
        admins = [e for e in (s.admin_1_email, s.admin_2_email) if e]          # both admins' addresses: each gets their own sign-in codes
        sender, to = (s.admin_email_from, admins) if console else (s.alert_email_from, s.alert_emails)
        note = await asyncio.to_thread(ses_check, s.ses_region, s.ses_access_key_id, s.ses_secret_access_key, sender, to, send=False)
    except SesNotReady as e:
        return Check("email", "fail", f"SES would refuse the mail: {e}",
                     "Fix it in AWS SES (same region): verify the sender's address or domain, re-enable sending, or in the sandbox verify each recipient / request production access.")
    except Exception as e:  # noqa: BLE001
        return Check("email", "fail", f"SES did not answer: {plain(e)}",
                     "Check SES_REGION (where the sender is verified) and the access key and secret (they need ses:GetSendQuota and ses:SendEmail).")
    return Check("email", "ok", note)


async def _alerts(s: Settings) -> Check:
    """Do platform alerts (a model that cannot be reached, a part that is down, a failed payment) reach a person? One working destination is enough. With none set, the alert is
    still raised and shown in the founder console, but nobody is told: in development that is a skip that says so, anywhere else a deployment is not done."""
    if s.alert_emails and s.alert_email_from and (s.ses_region if s.email_transport == "ses" else s.smtp_host):     # settings only: SES itself is called once, by the mail check
        return Check("alerts", "ok", f"founder alerts go by email to {len(s.alert_emails)} address(es)")
    if getattr(s, "alert_webhook_url", "") or getattr(s, "alert_whatsapp_numbers", ""):
        return Check("alerts", "ok", "alerts go to a webhook or WhatsApp number (email is not set up)")
    detail = "no alert destination is set: platform alerts appear in the founder console only and nobody is told"
    hint = "Set ALERT_EMAIL_TO, ALERT_EMAIL_FROM, SES_REGION, SES_ACCESS_KEY_ID and SES_SECRET_ACCESS_KEY (or SMTP_*) in deploy/.env or deploy/web/.env; then run this again."
    return Check("alerts", "skip" if s.env == "dev" else "fail", detail, hint)


def _reach(url: str) -> None:
    try:
        urllib.request.urlopen(url, timeout=8)  # noqa: S310 - the address is configuration
    except urllib.error.HTTPError:
        return                                   # any HTTP answer, even 404 or 400, means the host is reachable and speaks HTTP


async def _meta_reach(s: Settings) -> Check:
    """Can this part reach Meta (or the stand-in that plays Meta) at all? The platform token is checked separately, when there is one.
    Not connected to Meta yet (no app id, no token, the default address): nothing to reach, so the check is skipped and says why."""
    if not (s.meta_app_id or s.platform_wa_access_token) and s.meta_graph_base.rstrip("/") == "https://graph.facebook.com":
        return Check("meta_reach", "skip", "Meta is not connected yet (no app id or token is set, and no stand-in address)", "When you connect Meta: META_APP_ID, META_CONFIG_ID, PLATFORM_WA_ACCESS_TOKEN in deploy/gateway/.env.")
    try:
        await asyncio.to_thread(_reach, s.meta_graph_base)
    except Exception as e:  # noqa: BLE001
        return Check("meta_reach", "fail", f"{s.meta_graph_base}: {plain(e)}", "Check META_GRAPH_BASE and this server's outbound network (a firewall or proxy may block it).")
    return Check("meta_reach", "ok", f"{s.meta_graph_base} answers")


async def verify(s: Settings) -> list[Check]:
    """The deployment check (`doctor --deploy`): what THIS part needs, each one a real call, none skippable. A deployment is not done until every one is ok.
    Every part: a login to the database with each of its logins, and the migrations all applied. The shop API and the console: the separation of secrets. The timers (scheduler): that platform alerts reach a person.
    The agent (the worker that takes conversation turns): a real call to the model, per stage. The gateway (ingress, and the worker that sends): Meta reachable,
    and the platform token accepted when there is one."""
    role, queues = s.role, s.queues
    agent = role == "all" or (role == "worker" and "conversation.turns" in queues)
    gateway = role in ("ingress", "all") or (role == "worker" and "outbound.actions" in queues)
    # A start-up check is a ping, not an audit (founder, 12 Dec 2026): one SELECT 1 per database login, the list of applied migrations, and
    # each outside service once. The tables themselves are the migration's job. Every check runs at the same time (ADR 0083).
    todo = [_database(s), _migrations(s)]
    if role in ("migrate", "all"):                   # the login separation (INV-1) once, in the job that holds every login
        todo.append(_separation(s))
    if role in ("api", "all") or gateway or agent:      # the API stores pictures, the gateway and the agent send and read them
        todo.append(_media(s))
    mail_timers = role == "all" or (role == "scheduler" and s.scheduler_component in ("web", "all"))   # only the web part's timers send mail and alerts
    if role == "admin" or mail_timers:               # the parts that send mail. The shop API only queues it; the web timers send it (ADR 0082)
        todo.append(_ses(s))
    if mail_timers:
        todo.append(_alerts(s))
    if agent:
        todo.append(_model_probe(s))           # ONE model call; picture reading is not probed at start-up (it never blocks, ADR 0065)
    if gateway:
        todo.append(_meta_reach(s))
        if s.platform_wa_access_token:
            todo.append(_meta(s))
    return list(await asyncio.gather(*todo))


async def run_checks(s: Settings, *, send_mail: bool = False, deploy: bool = False) -> list[Check]:
    if deploy:
        return await verify(s)
    return [await _database(s), await _migrations(s), await _separation(s), await _model(s), await _email(s, send_mail), await _meta(s)]


def render(checks: list[Check]) -> tuple[str, int]:
    mark = {"ok": "OK  ", "fail": "FAIL", "skip": "skip"}
    lines = []
    for c in checks:
        lines.append(f"[{mark[c.status]}] {c.name}: {c.detail}")
        if c.hint and c.status != "ok":
            lines.append(f"        -> {c.hint}")
    failed = sum(c.status == "fail" for c in checks)
    lines.append("")
    lines.append("Everything that is set up works." if not failed else f"{failed} check(s) failed: fix them and run the command again.")
    return "\n".join(lines), 1 if failed else 0
