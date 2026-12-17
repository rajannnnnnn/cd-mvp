"""Environment configuration, validated at startup. Invalid configuration stops the process."""
from __future__ import annotations

import base64
import ipaddress
import json
import re
from functools import lru_cache
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Role = Literal["api", "ingress", "web", "admin", "worker", "scheduler", "migrate", "all"]

ALL_QUEUES = (
    "inbound.events",
    "conversation.events",
    "conversation.turns",
    "outbound.actions",
    "owner.notifications",
    "platform.events",
)
# Queues whose workers call a model: the agent's turns, and the owner loop's config-by-chat (ADR 0025, ADR 0034).
MODEL_QUEUES = {"conversation.turns", "owner.notifications"}
# Queues whose jobs send to WhatsApp, so the process needs the master key to open the owner's access token.
# Only the gateway's send queue does (ADR 0025): the owner loop and the platform events no longer send, they ask the gateway.
SENDING_QUEUES = {"outbound.actions"}
# The queue whose jobs decide a turn, which is the one place a price floor is read (INV-1): only its worker holds the floor-reading database login.
TURN_QUEUES = {"conversation.turns"}


# The planner's intents (modules/agent/models.py `Intent`; a test keeps this list in step) and the ones the rules may decide alone.
KNOWN_INTENTS = ("greeting", "product_inquiry", "price_query", "discount_request", "counter_offer", "availability", "business_info", "order_intent",
                 "visit_intent", "affirmation", "complaint", "human_request", "out_of_scope", "unsupported_media", "not_interested", "identity_question",
                 "thanks", "goodbye", "smalltalk", "unknown", "nudge")
DEFAULT_TIERING_INTENTS = ("greeting", "thanks", "goodbye", "identity_question", "human_request", "complaint", "not_interested", "unsupported_media",
                           "business_info", "price_query", "availability", "product_inquiry")


# The floors under the rolling windows (ADR 0088; research and sources in the restructuring plan, read 14 Dec 2026). setting -> (days, rule, 0 allowed)
_ONE_YEAR = "DPDP Rules 2025, rule 8(3): personal data and logs of its processing are kept one year"
LEGAL_MINIMUMS: dict[str, tuple[int, str, bool]] = {
    "chat_retention_days": (365, _ONE_YEAR, True),
    "turn_retention_days": (365, _ONE_YEAR, True),
    "ai_record_retention_days": (365, _ONE_YEAR, True),
    "erasure_after_days": (365, _ONE_YEAR, False),
    "raw_webhook_retention_days": (365, _ONE_YEAR + "; CERT-In direction of 28 April 2022: logs 180 days", False),
    "invalid_webhook_retention_days": (180, "CERT-In direction of 28 April 2022: security logs are kept 180 days", False),
    "sign_in_record_days": (365, _ONE_YEAR + "; CERT-In direction of 28 April 2022: logs 180 days", False),
    "mail_record_days": (365, _ONE_YEAR, False),
    "resolved_alert_retention_days": (180, "CERT-In direction of 28 April 2022: security logs are kept 180 days", False),
    "resolved_ticket_attachment_retention_days": (365, _ONE_YEAR, False),
    "removed_member_retention_days": (365, "IT Rules 2021, rule 3(1)(h): 180 days after a user leaves; and the member's own owner alerts are kept one year", False),
    "account_retention_days": (180, "IT Rules 2021, rule 3(1)(h): user information is kept 180 days after the account ends", False),
    "billing_retention_days": (2922, "Companies Act 2013, section 128(5): books of account are kept 8 years", False),
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", case_sensitive=False)

    env: Literal["dev", "staging", "production"] = "dev"
    role: Role = "all"
    log_level: str = "INFO"
    http_host: str = "0.0.0.0"  # noqa: S104
    http_port: int = 8000

    # --- database (four roles; see db/bootstrap_roles.sql)
    database_url: str = Field(..., description="app_user: tenant work, RLS applies")
    pricing_database_url: str = Field("", description="app_pricing: the only login that can read price floors; held by the agent's turn worker and nobody else (INV-1)")
    system_database_url: str = Field(..., description="app_system: platform work, BYPASSRLS")
    console_database_url: str = Field("", description="app_console: the founder console only; the one login that can read admin sign-in secrets and sessions (ADR 0043)")
    migration_database_url: str = Field("", description="app_owner: the migration job only (ADR 0050); no other part holds the schema owner's login")
    db_pool_max: int = 10

    # --- queue / blob
    queue_backend: Literal["postgres", "redis"] = "postgres"
    redis_url: str = "redis://localhost:6379/0"
    worker_queues: str = ",".join(ALL_QUEUES)
    scheduler_component: Literal["all", "web", "gateway", "agent"] = "all"   # which component's timers this scheduler runs (ADR 0025)
    worker_concurrency: int = 8
    # how many jobs of ONE shop a queue runs at the same time, across all copies (fairness: one busy shop cannot take every
    # slot). Different chats of the same shop run side by side up to this; one chat's jobs always run one at a time, in order.
    worker_tenant_cap: int = Field(4, ge=1, le=64)
    # restart tolerance (ADR 0035): a job's lease is short and renewed while it runs, so a crashed worker's jobs return within
    # seconds; on a stop request, unfinished jobs are given back after the grace period instead of waiting for a lease
    worker_lease_s: int = Field(30, ge=5, le=600)
    worker_shutdown_grace_s: float = Field(20.0, ge=0, le=300)
    # the recovery sweep: work the database says should be happening that nobody is doing
    recovery_stuck_after_s: float = Field(90.0, ge=0)         # an unanswered customer message this old with nobody working on it is re-driven
    recovery_retry_after_s: float = Field(180.0, ge=0)        # ...and given this long to work before it is tried again
    recovery_max_attempts: int = Field(3, ge=1)               # after this many tries the owner is handed the chat and the founder is alerted
    recovery_queued_reply_s: float = Field(120.0, ge=0)       # a reply planned this long ago and still not sent is requested again
    recovery_mailbox_s: float = Field(60.0, ge=0)             # a hand-off row between components nobody picked up for this long is requested again
    relay_poll_ms: int = 100                 # the relay's own poll, used only while database notifications are not flowing
    # event-driven hand-offs (ADR 0074): the database notifies the waiting part the moment there is work. The backup poll catches a
    # notification that was ever missed; while the notification connection is down, every part falls back to its own fast poll.
    wake_enabled: bool = True
    wake_backup_poll_ms: int = Field(500, ge=50, le=10_000)
    blob_backend: Literal["fs"] = "fs"
    blob_path: str = "./.data/blobs"

    # --- secrets (environment or secret store only; INV-11)
    # Each secret is required only by the process roles that use it (ADR 0020, `_required_secrets`); a role that does not need one
    # is run without it, so a break-in there cannot read it. A secret that is present is always validated.
    master_key: str = Field("", description="base64 32 bytes; wraps per-tenant data keys. Senders and the API only")
    jwt_secret: str = Field("", description="at least 32 characters. API only")
    otp_secret: str = Field("", description="at least 32 characters. API only")
    meta_app_secret: str = Field("", description="at least 8 characters. Receive, API, and anything that signs simulated webhooks")
    meta_verify_token: str = Field("", description="at least 8 characters. Receive and API")
    meta_app_id: str = ""                  # Embedded Signup: the Meta app id (public) and its configuration id
    meta_config_id: str = ""
    meta_sdk_url: str = "https://connect.facebook.net/en_US/sdk.js"      # the browser script that opens Meta's sign-up popup; an address like META_GRAPH_BASE
    meta_signup_origins: str = "https://www.facebook.com,https://web.facebook.com"   # origins the sign-up popup's messages are accepted from
    meta_graph_version: str = "v21.0"
    meta_graph_base: str = "https://graph.facebook.com"

    # --- api
    allowed_origins: str = "http://localhost:5173,http://localhost:8080"
    trust_proxy: bool = True             # honour X-Forwarded-For from the reverse proxy
    access_token_ttl_s: int = 900
    refresh_token_ttl_s: int = 60 * 60 * 24 * 30
    otp_ttl_s: int = 300
    otp_max_attempts: int = 5
    otp_accept_any: bool = False          # DEMO ONLY: any code signs a number in (refused in production, see _production_rules)
    otp_min_interval_s: int = 20          # spacing between code requests for one number
    otp_delivery_wait_s: float = Field(6.0, gt=0, le=30)   # how long a sign-in request waits for the gateway to send the code
    number_connect_wait_s: float = Field(30.0, gt=0, le=120)   # how long a connect request waits for the gateway (several Meta calls)
    otp_per_phone_per_hour: int = 5
    otp_per_ip_per_hour: int = 30

    # --- the admin plane (ADR 0028): the founder's console is its own application on its own origin
    admin_jwt_secret: str = Field("", description="at least 32 characters, different from JWT_SECRET. Admin part only")
    admin_session_minutes: int = 30           # how long a console session lasts; there is no refresh, only a fresh authenticator code
    # The console's people: exactly one or two admins, each four settings, all in the environment (ADR 0085; was FOUNDER_* in ADR 0056). Admin 1 is
    # required by the console part; admin 2 is all four or none. ADMIN_3_* (or any other number) stops start-up: there is never a third.
    admin_1_username: str = Field("", description="admin 1's sign-in name, lowercase a-z 0-9 . _ - (3 to 32); shown on every audit line. Admin part only")
    admin_1_phone: str = Field("", description="admin 1's WhatsApp number: the elevated-login code goes here (ADR 0047, 0085). Admin part only")
    admin_1_email: str = Field("", description="admin 1's email: the second out-of-band channel for a console sign-in (ADR 0056, 0085). Admin part only")
    admin_1_totp_secret: str = Field("", description="admin 1's authenticator secret (base32, `python -m salesai admin-enroll --admin 1 --new-secret`); the database never holds it. Admin part only")
    admin_2_username: str = Field("", description="admin 2's sign-in name (optional: all four ADMIN_2_* or none)")
    admin_2_phone: str = Field("", description="admin 2's WhatsApp number (optional: all four ADMIN_2_* or none)")
    admin_2_email: str = Field("", description="admin 2's email (optional: all four ADMIN_2_* or none)")
    admin_2_totp_secret: str = Field("", description="admin 2's authenticator secret (optional: all four ADMIN_2_* or none)")
    admin_email_from: str = Field("", description="the sender of the console's sign-in code emails, e.g. ChatDeal Access <access@yourcompany.example>; verified in SES. Admin part only")
    admin_geo_city_header: str = Field("", description="the proxy's header carrying the visitor's city (Cloudflare: CF-IPCity), recorded on each console session; empty = not recorded")
    admin_geo_region_header: str = Field("", description="the proxy's header carrying the visitor's region (Cloudflare: CF-Region), recorded on each console session; empty = not recorded")
    admin_device_trust_days: int = Field(30, ge=1, le=90)   # how long a browser the founder has signed in from stays trusted (no WhatsApp code needed there)
    admin_geo_header: str = Field("", description="the front proxy's country header, e.g. CF-IPCountry; shown as the sign-in's country (no IP lookup is ever made, ADR 0048)")
    admin_allowed_origins: str = ""           # the console's own origin(s), e.g. https://admin.yourcompany.example
    admin_allowed_ips: str = ""               # optional: comma-separated addresses or ranges that may reach the console (empty = anyone who can sign in)

    # --- channels
    simulator_enabled: bool = False   # the product's own in-process stand-in network: development and tests only, never by default (ADR 0045)
    otp_channel: Literal["simulator", "whatsapp_cloud"] = "whatsapp_cloud"   # how login codes reach a number
    platform_wa_access_token: str = ""      # platform sender (login codes) when otp_channel=whatsapp_cloud
    # Business number the platform uses to send owner login codes / alerts when a business
    # has no number yet (e.g. operator onboarding).
    platform_sender_phone_number_id: str = "sim-platform"

    # --- LLM (ADR 0034). Which vendor and model run each pipeline stage is configuration: switching a model, a host or
    # a vendor is a settings change and a restart, never a code change. Founder's default: openai/gpt-oss-20b on every
    # stage at medium effort, until the benchmark says a stage needs more. Misconfiguration stops startup.
    # Rules before models (ADR 0039): the planner tries deterministic rules first and keeps their answer only for the cases below, when they are
    # sure and it is safe; everything else goes to the language model. Money, negotiation and commitments are never on the list.
    tiering_enabled: bool = False   # off by default (ADR 0066): the rules read only some languages by word lists; the model reads every language
    tiering_planner_intents: str = ""          # comma-separated intents the rules may decide alone; empty = the built-in safe list
    tiering_skip_check_when_low_risk: bool = True    # skip the optional model check for replies that state nothing risky (greetings, thanks, questions back)
    llm_provider: Literal["local", "anthropic", "openai_compat"] = "openai_compat"   # OpenRouter by default (the base URL below decides the vendor); `local` is the test stand-in only
    llm_provider_planner: Literal["", "local", "anthropic", "openai_compat"] = ""   # "" = llm_provider
    llm_provider_writer: Literal["", "local", "anthropic", "openai_compat"] = ""
    llm_provider_check: Literal["", "local", "anthropic", "openai_compat"] = ""
    llm_fallback_provider: Literal["local", "anthropic", "openai_compat", "none"] = "none"
    llm_fallback_model: str = ""                       # model the fallback runs; "" = each stage's own model
    owner_wa_alerts: bool = Field(False, description="send the owner a WhatsApp alert when a customer needs them, a deal is captured or a plan is nearly used. Off: those go out from the shop's own number to the owner's own number, which is a message to oneself. Turn on again when they are sent from the platform's own sender (see docs/PROGRESS.md)")
    anthropic_api_key: str = ""
    anthropic_base_url: str = "https://api.anthropic.com"
    openai_compat_base_url: str = "https://openrouter.ai/api/v1"   # OpenRouter by default; e.g. https://api.groq.com/openai/v1, or a self-hosted vLLM
    openai_compat_api_key: str = ""
    openai_compat_thinking_tokens: int = Field(0, ge=0, le=32000)   # extra tokens per reply for a thinking model (Gemini 2.5, gpt-oss); billed only as used
    openai_compat_provider_sort: Literal["throughput", "latency", "price", ""] = "throughput"   # OpenRouter only: which host first ("" = OpenRouter's own choice)
    llm_json_mode: Literal["json_schema", "json_object"] = "json_schema"   # json_object for hosts without schema support
    # ADR 0076: "one" = one model call plans and drafts the reply; the writer runs only when the draft does not fit what the code decided.
    # "two" = the planner and the writer, always (the path before ADR 0076).
    agent_calls: Literal["one", "two"] = "one"
    llm_model_planner: str = "openai/gpt-oss-20b"
    llm_model_writer: str = "openai/gpt-oss-20b"
    llm_model_check: str = "openai/gpt-oss-20b"
    llm_effort_planner: Literal["low", "medium", "high"] = "medium"
    llm_effort_writer: Literal["low", "medium", "high"] = "low"
    llm_effort_check: Literal["low", "medium", "high"] = "low"
    llm_prices: str = ""                               # JSON {"model": [input, output, cached_input, cache_write]}, USD/1M tokens
    llm_timeout_s: float = 30.0

    def llm_stage_provider(self, stage: str) -> str:
        return str(getattr(self, f"llm_provider_{stage}", "") or self.llm_provider)

    # --- Meta message pricing (ADR 0026). Estimates only: Meta changed these twice in 2026; re-check Meta's own pricing
    # page. Rates in INR per delivered message by category; the allowance is free service messages per number per month.
    meta_rates_inr: str = '{"service": 0.115, "utility": 0.115, "authentication": 0.115, "marketing": 0.8631}'
    meta_free_service_per_number: int = Field(default=1000, ge=0)

    @property
    def meta_rates(self) -> dict[str, float]:
        return {k: float(v) for k, v in json.loads(self.meta_rates_inr).items()}

    # --- billing: how money is collected. `test` settles instantly (demo); `manual` = bank transfer/UPI marked paid by the platform team
    payment_provider: Literal["test", "manual", "mock"] = "test"      # mock = the owner is sent to a stand-in payment page that offers "Mark as paid" (like a hosted gateway; no money moves)
    payment_instructions: str = "Pay by UPI or bank transfer to the account shared by our team and quote the invoice number."
    invoice_seller_name: str = "[Company name]"
    invoice_seller_address: str = "[Registered address]"
    invoice_seller_gstin: str = "[GSTIN]"

    # --- alert routing (ADR 0029): where platform alerts go. Empty = the operator console only. They go to the platform team
    # (the founder) and never to a shop owner: the recipients below are the only addresses the alert path knows.
    deletion_grace_days: int = Field(60, ge=0, le=365, description="days between an owner asking to delete their shop and the erasure; the owner can cancel until then")
    alert_email_to: str = ""                # comma-separated addresses, e.g. you@yourcompany.example
    alert_email_cc: str = ""                # comma-separated; copied openly on every alert mail
    alert_email_bcc: str = ""               # comma-separated; copied, hidden from the other recipients
    # console security alerts (ADR 0091): every suspicious console sign-in event (a new network or browser, any wrong code, a blocked network) is
    # mailed here as well as to the founder alerts. Empty TO = only the usual founder alerts
    security_alert_email_from: str = ""     # e.g. ChatDeal Security <security-alert@yourcompany.example>; verified in SES
    security_alert_email_to: str = ""       # comma-separated
    security_alert_email_cc: str = ""       # comma-separated
    security_alert_email_bcc: str = ""      # comma-separated, hidden from the other recipients
    alert_email_from: str = ""              # the sender address the mail provider allows, e.g. alerts@yourcompany.example
    email_transport: Literal["smtp", "ses"] = Field("ses", description="how alert mail leaves: any SMTP server, or the Amazon SES API (ADR 0052)")
    ses_region: str = Field("", description="the AWS region where the sender address or domain is verified, e.g. ap-south-1. Used when EMAIL_TRANSPORT=ses")
    ses_access_key_id: str = Field("", description="AWS access key for SES. Leave empty to use the machine's IAM role. Web part only")
    ses_secret_access_key: str = Field("", description="secret for SES_ACCESS_KEY_ID. Web part only")
    client_email_from: str = Field("", description="the default sender for mail to shop owners (payment, support). Empty with no per-purpose sender = no client mail")
    client_email_from_billing: str = Field("", description="sender for payment and trial mail, e.g. billing@yourcompany.example; empty = CLIENT_EMAIL_FROM")
    client_email_from_support: str = Field("", description="sender for support-request mail, e.g. support@yourcompany.example; empty = CLIENT_EMAIL_FROM")
    client_email_from_account: str = Field("", description="sender for account mail (deletion notices); empty = CLIENT_EMAIL_FROM")
    client_email_from_updates: str = Field("", description="sender for product notices; empty = CLIENT_EMAIL_FROM")
    client_email_from_codes: str = Field("", description="sender for codes that prove a business email, e.g. authenticator@yourcompany.example (ADR 0084); empty = CLIENT_EMAIL_FROM")
    client_email_bcc_billing: str = Field("", description="a real mailbox that gets a hidden copy of billing mail (mail sent through SES never reaches a Google Sent folder)")
    client_email_bcc_support: str = Field("", description="a real mailbox that gets a hidden copy of support mail, e.g. the Google Workspace support@ inbox")
    client_email_bcc_account: str = ""
    client_email_bcc_updates: str = ""
    client_email_per_minute: int = Field(60, ge=1, le=1000, description="the most shop-owner mails sent per minute: a share of the provider's rate, so founder alerts always have room")
    site_url: str = Field("", description="the public address of the owner app, used in mail links. Empty = the first ALLOWED_ORIGINS entry")
    # pictures (ADR 0064): product and business pictures, and the welcome picture sent at the start of a chat
    media_storage: Literal["db", "s3"] = Field("db", description="where pictures are kept: s3 for real use (WhatsApp fetches them from a presigned link); db for local development")
    s3_bucket: str = Field("", description="the S3 bucket for pictures (MEDIA_STORAGE=s3)")
    startup_checks: bool = Field(True, description="each container checks the database, model, S3 and Meta for its role before it starts (off only in tests)")
    s3_region: str = Field("", description="the bucket's AWS region, e.g. ap-south-1; optional: empty = found from the bucket with the keys")
    s3_access_key_id: str = Field("", description="AWS access key for the bucket; empty = the machine's IAM role. Web and gateway parts")
    s3_secret_access_key: str = Field("", description="secret for S3_ACCESS_KEY_ID. Web and gateway parts")
    s3_endpoint_url: str = Field("", description="only for an S3-compatible store that is not AWS (e.g. Cloudflare R2, MinIO)")
    s3_prefix: str = Field("pictures", description="folder inside the bucket")
    s3_invoice_prefix: str = Field("invoices", description="folder inside the same bucket for invoice PDFs (ADR 0084). Web part")
    media_public_url: str = Field("", description="MEDIA_STORAGE=db only: the address the phone simulator reaches the API on. Empty = SITE_URL")
    # picture understanding (ADR 0065): optional; without a key pictures are still sent, described only by the business's own words
    vision_provider: Literal["none", "openai_compat"] = Field("openai_compat", description="who reads the pictures; none = off")
    vision_base_url: str = Field("https://openrouter.ai/api/v1", description="an OpenAI-compatible endpoint that accepts image input")
    vision_api_key: str = Field("", description="key for VISION_BASE_URL; empty = picture understanding is off. Agent part")
    vision_model: str = Field("google/gemini-2.5-flash-lite", description="a vision-capable model at VISION_BASE_URL")
    smtp_host: str = ""
    smtp_port: int = Field(587, ge=1, le=65535)
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"
    smtp_username: str = ""
    smtp_password: str = Field("", description="the mail provider's SMTP password or API key. Web part only")
    alert_webhook_url: str = ""
    alert_whatsapp_numbers: str = ""        # comma-separated E.164 numbers of the platform team (Critical only)
    alert_min_severity: Literal["low", "medium", "high", "critical"] = "low"
    alert_reminder_minutes: int = Field(30, ge=1)           # an unresolved Critical alert repeats at this interval
    alert_high_cooldown_minutes: int = Field(30, ge=1)      # a High alert is repeated at most this often, and only if it happened again
    alert_medium_rollup_minutes: int = Field(60, ge=1)      # Medium alerts are gathered into one email per this interval
    alert_low_digest_minutes: int = Field(1440, ge=1)       # Low alerts are gathered into one digest per this interval
    # --- knowing when a part is down (ADR 0046)
    heartbeat_every_s: int = Field(30, ge=5, le=300)        # every process records that it is alive this often
    part_down_after_s: int = Field(120, ge=20)              # a part unseen this long raises a part_down alert
    queue_stall_alert_s: int = Field(300, ge=30)            # a queue whose oldest due job waits this long raises queue_stalled
    alert_heartbeat_url: str = ""                           # the web scheduler posts here after each alert run; an outside checker alerts when posts stop

    @field_validator("alert_min_severity", mode="before")
    @classmethod
    def _old_severity_names(cls, v: Any) -> Any:
        """Existing env files say info / warning; they mean low / medium."""
        return {"info": "low", "warning": "medium"}.get(v, v)

    # --- safety bounds
    max_turn_wait_ms_ceiling: int = 60_000
    default_owner_pause_minutes: int = 120
    max_ai_turns_per_conversation_10min: int = Field(0, ge=0)    # 0 = never limit a conversation. A number here stops the AI replying in that chat once it is reached (a deliberate safety only)
    alert_ai_turns_per_conversation_10min: int = Field(60, ge=0)  # tell the founder when one conversation is this active (a loop between two auto-replies?); never blocks. 0 = off

    # --- retention: rolling windows (ADR 0030, 0088). Each one is the founder's choice; the law sets a floor under most of them, and a
    # value below its floor stops start-up with the rule it breaks (LEGAL_MINIMUMS). 0 on a chat or AI window = keep while the shop is open.
    chat_retention_days: int = Field(400, ge=0)                # a conversation and its messages, hand-overs and owner alerts, after its last message
    turn_retention_days: int = Field(400, ge=0)                # AI decision records (what it decided, model, prompt version, tokens, cost)
    ai_record_retention_days: int = Field(400, ge=0)           # AI runs and AI step records
    ai_full_text_days: int = Field(30, ge=1)                   # the exact prompt and answer inside an AI step record; the record itself stays
    erasure_after_days: int = Field(400, ge=1)                 # an erased customer's chats, and a closed shop's chats, are removed this long after their last message
    raw_webhook_retention_days: int = Field(400, ge=1)         # the record of each verified WhatsApp webhook (time, signature check)
    webhook_body_days: int = Field(30, ge=1)                   # the webhook's bytes and signature (a copy of what the messages keep)
    invalid_webhook_retention_days: int = Field(200, ge=1)     # requests that failed signature verification (a security log)
    sign_in_record_days: int = Field(400, ge=1)                # sign-in attempts and codes sent, ended app sessions, email checks, number connect requests
    mail_record_days: int = Field(400, ge=1)                   # mail sent to owners
    mail_body_days: int = Field(30, ge=1)                      # what that mail said
    resolved_alert_retention_days: int = Field(200, ge=1)      # operator alerts after they are resolved, and alert delivery records
    resolved_ticket_attachment_retention_days: int = Field(400, ge=1)   # pictures on support tickets resolved this long ago
    removed_member_retention_days: int = Field(400, ge=1)      # a removed team member's row (name, link to their phone)
    account_retention_days: int = Field(200, ge=1)             # a sign-in account that belongs to no shop, after its last sign-in
    billing_retention_days: int = Field(2922, ge=1)            # a closed shop's invoices, payments and audit trail (8 years)
    sim_message_retention_days: int = Field(30, ge=1)          # simulator chats: demo data only
    invalid_webhook_max_bytes: int = Field(4096, ge=0)         # how much of a failed request's body is kept

    @field_validator("master_key")
    @classmethod
    def _master_key_ok(cls, v: str) -> str:
        if not v:
            return v                                   # absence is judged per role in _required_secrets
        try:
            raw = base64.b64decode(v, validate=True)
        except Exception as e:  # noqa: BLE001
            raise ValueError("MASTER_KEY must be base64") from e
        if len(raw) != 32:
            raise ValueError("MASTER_KEY must decode to exactly 32 bytes")
        return v

    @model_validator(mode="before")
    @classmethod
    def _never_a_third_admin(cls, data: Any) -> Any:
        """ADR 0085: the console has at most two admins. A setting for any other number (ADMIN_3_PHONE, ADMIN_0_EMAIL, ...) in the environment or
        given directly stops start-up, so a third person can never be added by configuration that the code silently ignores."""
        import os
        names = [str(k) for k in (data.keys() if isinstance(data, dict) else [])] + list(os.environ)
        extra = sorted({n.upper() for n in names if (m := re.match(r"ADMIN_(\d+)_", n.upper())) and m.group(1) not in ("1", "2")})
        if extra:
            raise ValueError(f"{', '.join(extra)}: the console has at most two admins (ADMIN_1_*, ADMIN_2_*); remove the setting (ADR 0085)")
        return data

    @field_validator("admin_1_username", "admin_2_username")
    @classmethod
    def _admin_username_ok(cls, v: str, info: Any) -> str:
        v = v.strip().lower()
        if v and not re.fullmatch(r"[a-z0-9._-]{3,32}", v):
            raise ValueError(f"{info.field_name.upper()} must be 3 to 32 characters: lowercase letters, digits, dot, underscore or dash")
        return v

    @field_validator("admin_1_phone", "admin_2_phone")
    @classmethod
    def _admin_phone_is_a_number(cls, v: str, info: Any) -> str:
        if not v.strip():
            return ""
        from salesai.phone import normalize_phone
        try:
            return normalize_phone(v)
        except ValueError as e:
            raise ValueError(f"{info.field_name.upper()} must be a phone number like +919876543210") from e

    @field_validator("admin_1_email", "admin_2_email")
    @classmethod
    def _admin_email_is_an_address(cls, v: str, info: Any) -> str:
        v = v.strip().lower()
        if v and not re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+", v):
            raise ValueError(f"{info.field_name.upper()} must be an email address")
        return v

    @field_validator("admin_1_totp_secret", "admin_2_totp_secret")
    @classmethod
    def _admin_totp_secret_is_base32(cls, v: str, info: Any) -> str:
        v = v.replace(" ", "").replace("-", "").strip().upper()
        if v and not re.fullmatch(r"[A-Z2-7]{20,128}", v):
            n = info.field_name.split("_")[1]
            raise ValueError(f"{info.field_name.upper()} must be a base32 key of at least 20 characters: make one with `python -m salesai admin-enroll --admin {n} --new-secret`")
        return v

    @model_validator(mode="after")
    def _retention_meets_the_law(self) -> Settings:
        """ADR 0088: a rolling window below its legal floor would make the system delete what the law says to keep. Refuse to start."""
        for name, (floor, rule, zero_ok) in LEGAL_MINIMUMS.items():
            v = getattr(self, name)
            if v == 0 and zero_ok:
                continue
            if v < floor:
                raise ValueError(f"{name.upper()}={v} is below the legal minimum of {floor} days ({rule}). "
                                 f"Set it to {floor} or more{' (or 0 to keep while the shop is open)' if zero_ok else ''}.")
        if self.ai_full_text_days > self.ai_record_retention_days > 0:
            raise ValueError("AI_FULL_TEXT_DAYS cannot be longer than AI_RECORD_RETENTION_DAYS: the text is part of the record")
        if self.webhook_body_days > self.raw_webhook_retention_days:
            raise ValueError("WEBHOOK_BODY_DAYS cannot be longer than RAW_WEBHOOK_RETENTION_DAYS: the body is part of the record")
        if self.mail_body_days > self.mail_record_days:
            raise ValueError("MAIL_BODY_DAYS cannot be longer than MAIL_RECORD_DAYS: the body is part of the record")
        return self

    @model_validator(mode="after")
    def _admins_are_two_different_people(self) -> Settings:
        """ADR 0085: admin 2 is all four settings or none, and never the same username, number, email or authenticator secret as admin 1."""
        parts = ("username", "phone", "email", "totp_secret")
        two = {p: getattr(self, f"admin_2_{p}") for p in parts}
        if any(two.values()) and not all(two.values()):
            missing = ", ".join(f"ADMIN_2_{p.upper()}" for p, v in two.items() if not v)
            raise ValueError(f"{missing}: admin 2 is all four settings (ADMIN_2_USERNAME, _PHONE, _EMAIL, _TOTP_SECRET) or none")
        if all(two.values()):
            same = [f"ADMIN_2_{p.upper()}" for p in parts if getattr(self, f"admin_1_{p}") and getattr(self, f"admin_1_{p}") == two[p]]
            if same:
                raise ValueError(f"{', '.join(same)} must differ from admin 1's: two admins are two different people (ADR 0085)")
        return self

    @model_validator(mode="after")
    def _required_secrets(self) -> Settings:
        """INV-11 / ADR 0020: each role gets the secrets it uses and no more; a required one that is missing stops startup."""
        need: set[str] = set()
        if self.role == "all":
            need |= {"master_key", "jwt_secret", "otp_secret", "meta_app_secret", "meta_verify_token"}
        elif self.role == "api":                       # the public web part holds no Meta secret and no master key (ADR 0025, 0028)
            need |= {"jwt_secret", "otp_secret"}
        elif self.role == "admin":                     # the founder's console: the master key is for registering a pilot number by hand
            need |= {"master_key", "jwt_secret", "otp_secret", "admin_jwt_secret", "admin_1_username", "admin_1_phone", "admin_1_email", "admin_1_totp_secret", "admin_email_from"}
        elif self.role == "ingress":
            need |= {"meta_app_secret", "meta_verify_token"}
        elif self.role == "worker" and set(self.queues) & SENDING_QUEUES:
            need |= {"master_key", "meta_app_secret"}  # the gateway's send part: opens the WhatsApp tokens, completes Embedded Signup
            if self.otp_channel == "whatsapp_cloud":
                need.add("platform_wa_access_token")   # the platform's own sender: sign-in codes, and alerts when a shop's number is down
        if self.simulator_enabled and self.role not in ("web", "admin", "migrate"):
            need.add("meta_app_secret")                # the simulator signs the webhooks it plays back
        if self.role in ("migrate", "all"):
            need.add("migration_database_url")         # ADR 0050: the schema owner's login goes to the migration job and to nothing else
        if self.role in ("admin", "all"):
            need.add("console_database_url")           # ADR 0043: the console's own database login
        if self.reads_floors:
            need.add("pricing_database_url")           # INV-1: the login that can read price_floors goes to the agent's turn worker only
        missing = [n.upper() for n in sorted(need) if not getattr(self, n)]
        if missing:                          # all of them at once, so one start-up report shows everything that is missing
            raise ValueError(f"{', '.join(missing)} {'is' if len(missing) == 1 else 'are'} required for role {self.role!r}")
        for name, minimum in (("jwt_secret", 32), ("otp_secret", 32), ("admin_jwt_secret", 32), ("meta_app_secret", 8), ("meta_verify_token", 8)):
            v = getattr(self, name)
            if v and len(v) < minimum:
                raise ValueError(f"{name.upper()} must be at least {minimum} characters")
        if self.media_storage == "s3" and not self.s3_bucket:
            raise ValueError("MEDIA_STORAGE=s3 needs S3_BUCKET (S3_REGION is optional: the bucket's region is found with the keys)")
        if self.role == "admin" and self.otp_channel != "simulator":        # the console sends its own sign-in code emails, so it needs a way to send them
            if self.email_transport == "ses" and not self.ses_region:
                raise ValueError("SES_REGION is required for the console's sign-in code emails when EMAIL_TRANSPORT=ses")
            if self.email_transport == "smtp" and not self.smtp_host:
                raise ValueError("SMTP_HOST is required for the console's sign-in code emails when EMAIL_TRANSPORT=smtp")
        if self.admin_jwt_secret and self.admin_jwt_secret == self.jwt_secret:
            raise ValueError("ADMIN_JWT_SECRET must differ from JWT_SECRET: the public application must not be able to sign admin sessions")
        if not 5 <= self.admin_session_minutes <= 480:
            raise ValueError("ADMIN_SESSION_MINUTES must be between 5 and 480")
        for cidr in self.admin_ips:
            try:
                ipaddress.ip_network(cidr, strict=False)
            except ValueError as e:
                raise ValueError(f"ADMIN_ALLOWED_IPS entry {cidr!r} is not an address or range") from e
        return self

    @property
    def reads_floors(self) -> bool:
        """Whether this process decides turns and so reads price floors: the agent's turn worker, or everything-in-one."""
        return self.role == "all" or (self.role == "worker" and bool(set(self.queues) & TURN_QUEUES))

    @property
    def uses_model(self) -> bool:
        """Whether this process can call a model: the agent's workers, or everything-in-one. The web and gateway parts never do."""
        return self.role == "all" or (self.role == "worker" and bool(set(self.queues) & MODEL_QUEUES))

    @property
    def client_mail_enabled(self) -> bool:
        return bool(self.client_email_from or self.client_email_from_billing or self.client_email_from_support
                    or self.client_email_from_account or self.client_email_from_updates or self.client_email_from_codes)

    def client_sender(self, purpose: str) -> str:
        return str(getattr(self, f"client_email_from_{purpose}", "") or self.client_email_from)

    def client_bcc(self, purpose: str) -> list[str]:
        return [a.strip() for a in str(getattr(self, f"client_email_bcc_{purpose}", "")).split(",") if a.strip()]

    @property
    def owner_site_url(self) -> str:
        return (self.site_url or self.allowed_origins.split(",")[0]).strip().rstrip("/")

    @model_validator(mode="before")
    @classmethod
    def _a_comment_is_not_a_value(cls, data: Any) -> Any:
        """`KEY=   # note` in an env file reaches the process as the text of the note on some readers (docker compose does). It is an empty setting, so
        the operator is told it is missing instead of the product starting on a made-up secret or address list."""
        if isinstance(data, dict):
            return {k: ("" if isinstance(v, str) and v.lstrip().startswith("#") else v) for k, v in data.items()}
        return data

    @model_validator(mode="after")
    def _llm_rules(self) -> Settings:
        """ADR 0034: a vendor any stage (or the fallback) uses must be reachable, and a model must suit its vendor.
        Prices are checked by the agent's factory at startup; here only their shape, since config imports no module.
        Only processes that can call a model are held to this: asking the web or gateway part for an API key is noise."""
        if not self.uses_model:
            return self
        stages = {st: self.llm_stage_provider(st) for st in ("planner", "writer", "check")}
        used = set(stages.values()) | ({self.llm_fallback_provider} - {"none"})
        if "anthropic" in used and not self.anthropic_api_key:
            raise ValueError("an LLM stage uses anthropic, which requires ANTHROPIC_API_KEY")
        if "openai_compat" in used and not (self.openai_compat_base_url and self.openai_compat_api_key):
            raise ValueError("an LLM stage uses openai_compat, which requires OPENAI_COMPAT_BASE_URL and OPENAI_COMPAT_API_KEY")
        for st, prov in stages.items():
            model = getattr(self, f"llm_model_{st}")
            if prov == "anthropic" and not model.startswith("claude-"):
                raise ValueError(f"LLM_MODEL_{st.upper()}={model!r} runs on anthropic, which serves only claude- models")
        if self.llm_fallback_provider == "anthropic" and self.llm_fallback_model and not self.llm_fallback_model.startswith("claude-"):
            raise ValueError(f"LLM_FALLBACK_MODEL={self.llm_fallback_model!r} runs on anthropic, which serves only claude- models")
        if self.llm_prices.strip():
            try:
                rows = json.loads(self.llm_prices)
            except json.JSONDecodeError as e:
                raise ValueError(f"LLM_PRICES is not valid JSON: {e}") from e
            if not isinstance(rows, dict) or not all(
                    isinstance(r, list) and len(r) == 4 and all(isinstance(x, int | float) and x >= 0 for x in r)
                    for r in rows.values()):
                raise ValueError("LLM_PRICES must map each model to four non-negative numbers: "
                                 "[input, output, cached_input, cache_write] in USD per 1M tokens")
        try:
            rates = json.loads(self.meta_rates_inr)
        except json.JSONDecodeError as e:
            raise ValueError(f"META_RATES_INR is not valid JSON: {e}") from e
        if not (isinstance(rates, dict) and {"service", "utility"} <= set(rates)
                and all(isinstance(v, int | float) and v >= 0 for v in rates.values())):
            raise ValueError("META_RATES_INR must map categories to non-negative INR rates and include service and utility")
        if self.env == "production" and "local" in used:
            raise ValueError("the local LLM stand-in is not allowed in production on any stage or as the fallback")
        return self

    @model_validator(mode="after")
    def _production_rules(self) -> Settings:
        if self.env == "production":
            if self.otp_accept_any:
                raise ValueError("OTP_ACCEPT_ANY must be false in production: it would let anyone sign in as any number")
            if self.simulator_enabled or self.otp_channel == "simulator":
                raise ValueError("SIMULATOR_ENABLED must be false and OTP_CHANNEL=whatsapp_cloud in production")
            sends = self.role == "all" or (self.role == "worker" and bool(set(self.queues) & SENDING_QUEUES))
            if sends and (
                    not self.platform_sender_phone_number_id or self.platform_sender_phone_number_id.startswith("sim")):
                raise ValueError("PLATFORM_SENDER_PHONE_NUMBER_ID must be the real Phone number ID of the platform's own WhatsApp number in production "
                                 "(WhatsApp > API Setup), not the simulator's stand-in")
            if self.media_storage == "db" and self.role in ("api", "worker", "all"):   # the parts that keep or send pictures
                raise ValueError("MEDIA_STORAGE=db is for local development and the simulator; use MEDIA_STORAGE=s3 in production")
            if self.payment_provider in ("test", "mock"):
                raise ValueError(f"PAYMENT_PROVIDER={self.payment_provider} settles invoices without taking money; use PAYMENT_PROVIDER=manual in production")
            if self.role == "admin" and (not self.admin_origins or "*" in self.admin_origins):
                raise ValueError("ADMIN_ALLOWED_ORIGINS must name the console's own origin in production (never empty or *)")
            if self.role == "admin" and any(not o.startswith("https://") for o in self.admin_origins):
                raise ValueError("ADMIN_ALLOWED_ORIGINS must be https:// addresses in production")
            if self.role in ("api", "all") and "*" in self.origins:
                raise ValueError("ALLOWED_ORIGINS must name the owner app's own origin in production, never *")
            weak = ("change-me", "dev-", "test-")
            for name in ("jwt_secret", "otp_secret", "admin_jwt_secret", "meta_app_secret", "meta_verify_token"):
                if any(w in getattr(self, name).lower() for w in weak):
                    raise ValueError(f"{name.upper()} looks like a placeholder; set a real secret")
        if self.part_down_after_s < 2 * self.heartbeat_every_s:
            raise ValueError("PART_DOWN_AFTER_S must be at least twice HEARTBEAT_EVERY_S, or one late heartbeat reads as a part down")
        if self.alert_heartbeat_url and not self.alert_heartbeat_url.startswith(("https://", "http://")):
            raise ValueError("ALERT_HEARTBEAT_URL must be an http(s) address")
        unknown_intents = sorted(set(n.strip() for n in self.tiering_planner_intents.split(",") if n.strip()) - set(KNOWN_INTENTS))
        if unknown_intents:
            raise ValueError(f"TIERING_PLANNER_INTENTS names intents that do not exist: {unknown_intents}")
        for name, emails in (("ALERT_EMAIL_TO", self.alert_emails), ("ALERT_EMAIL_CC", self.alert_cc), ("ALERT_EMAIL_BCC", self.alert_bcc)):
            for e in emails:
                if not re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+", e):
                    raise ValueError(f"{name} entry {e!r} is not an email address")
        sto, scc, sbcc = self.security_alert_lists
        for name, emails in (("SECURITY_ALERT_EMAIL_TO", sto), ("SECURITY_ALERT_EMAIL_CC", scc), ("SECURITY_ALERT_EMAIL_BCC", sbcc)):
            for e in emails:
                if not re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+", e):
                    raise ValueError(f"{name} entry {e!r} is not an email address")
        if (scc or sbcc) and not sto:
            raise ValueError("SECURITY_ALERT_EMAIL_CC / _BCC need SECURITY_ALERT_EMAIL_TO: set at least one main recipient")
        if sto and not self.security_alert_email_from:
            raise ValueError("SECURITY_ALERT_EMAIL_FROM is required when SECURITY_ALERT_EMAIL_TO is set (the sender, verified in SES)")
        if (self.alert_cc or self.alert_bcc) and not self.alert_emails:
            raise ValueError("ALERT_EMAIL_CC / ALERT_EMAIL_BCC need ALERT_EMAIL_TO: set at least one main recipient")
        if self.alert_emails:
            if self.email_transport == "smtp" and not self.smtp_host:
                raise ValueError("SMTP_HOST is required when ALERT_EMAIL_TO is set")
            if self.email_transport == "ses" and not self.ses_region:
                raise ValueError("SES_REGION is required when EMAIL_TRANSPORT=ses")
            if not self.alert_email_from:
                raise ValueError("ALERT_EMAIL_FROM is required when ALERT_EMAIL_TO is set")
        if self.client_mail_enabled:
            if self.email_transport == "ses" and not self.ses_region:
                raise ValueError("SES_REGION is required for client mail when EMAIL_TRANSPORT=ses")
            if self.email_transport == "smtp" and not self.smtp_host:
                raise ValueError("SMTP_HOST is required for client mail when EMAIL_TRANSPORT=smtp")
        for purpose in ("billing", "support", "account", "updates"):
            for addr in self.client_bcc(purpose):
                if not re.fullmatch(r"[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+", addr):
                    raise ValueError(f"CLIENT_EMAIL_BCC_{purpose.upper()} entry {addr!r} is not an email address")
        if bool(self.ses_access_key_id) != bool(self.ses_secret_access_key):
            raise ValueError("SES_ACCESS_KEY_ID and SES_SECRET_ACCESS_KEY must be set together (or both left empty to use the IAM role)")
        if self.smtp_username and not self.smtp_password:
            raise ValueError("SMTP_PASSWORD is required when SMTP_USERNAME is set")
        for n in self.alert_numbers:
            if not n.startswith("+") or not n[1:].isdigit():
                raise ValueError(f"ALERT_WHATSAPP_NUMBERS entry {n!r} must look like +919999900000")
        unknown = set(self.queues) - set(ALL_QUEUES)
        if unknown:
            raise ValueError(f"unknown queues in WORKER_QUEUES: {sorted(unknown)}")
        return self

    @property
    def queues(self) -> list[str]:
        return [q.strip() for q in self.worker_queues.split(",") if q.strip()]

    @property
    def tiering_intents(self) -> frozenset[str]:
        names = [n.strip() for n in self.tiering_planner_intents.split(",") if n.strip()]
        return frozenset(names or DEFAULT_TIERING_INTENTS)

    @property
    def admin_origins(self) -> list[str]:
        return [o.strip() for o in self.admin_allowed_origins.split(",") if o.strip()]

    @property
    def admin_ips(self) -> list[str]:
        return [i.strip() for i in self.admin_allowed_ips.split(",") if i.strip()]

    @property
    def alert_emails(self) -> list[str]:
        return [e.strip() for e in self.alert_email_to.split(",") if e.strip()]

    @property
    def security_alert_lists(self) -> tuple[list[str], list[str], list[str]]:
        """(to, cc, bcc) for console security alerts."""
        return tuple([e.strip() for e in v.split(",") if e.strip()] for v in (self.security_alert_email_to, self.security_alert_email_cc, self.security_alert_email_bcc))  # type: ignore[return-value]

    @property
    def alert_cc(self) -> list[str]:
        return [e.strip() for e in self.alert_email_cc.split(",") if e.strip()]

    @property
    def alert_bcc(self) -> list[str]:
        return [e.strip() for e in self.alert_email_bcc.split(",") if e.strip()]

    @property
    def alert_numbers(self) -> list[str]:
        return [n.strip() for n in self.alert_whatsapp_numbers.split(",") if n.strip()]

    @property
    def origins(self) -> list[str]:
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    @property
    def master_key_or_none(self) -> bytes | None:
        """The master key where this part holds one (gateway, console), None where it must not (the web part, ADR 0028)."""
        return base64.b64decode(self.master_key) if self.master_key else None

    @property
    def master_key_bytes(self) -> bytes:
        if not self.master_key:
            raise RuntimeError(f"MASTER_KEY is not configured for role {self.role!r}")
        return base64.b64decode(self.master_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()
