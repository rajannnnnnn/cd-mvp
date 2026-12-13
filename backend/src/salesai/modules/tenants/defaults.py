"""Seed values for per-tenant settings. After creation these live in the database and are tunable per
business; nothing in the engine reads these constants at runtime (Technical Design: never constants)."""
from __future__ import annotations

from typing import Any

CONVERSATION_SETTINGS: dict[str, Any] = {
    "owner_pause_minutes": 120,          # AI pause after the owner replies manually (FR-CV-9)
    "business_hours_behavior": "reply_normally",   # always: replies are never slowed or held for opening hours (ADR 0068)
    "nudge_after_minutes": 240,          # one in-window nudge after the customer goes quiet (FR-SL-8)
    "history_tokens": 1500,              # how much of the chat every model call is given, by length (estimated tokens), within the 48-hour hard cap
    # reply shape (ADR 0069): a longer answer goes as a few short messages, the way people text
    "max_reply_parts": 3,                # ceiling on messages per reply
    "split_over_chars": 160,             # a single part longer than this is cut at sentence ends into messages of about this length
    "burst_message_chars": 80,           # several customer messages this short in one turn = writing in bursts
}

TIMING_PARAMS: dict[str, Any] = {
    # log-normal priors (ms); replaced per business as owner echo data accumulates
    # No deliberate delay anywhere (ADR 0057, 0068, 0075): read ticks, typing and the parts of one reply all go at once. Their order is
    # kept by the send queue (one chat's sends one at a time, in order), not by waiting.
    "read_delay": {"mu": 0.0, "sigma": 0.01, "min_ms": 0, "max_ms": 0},
    "typing_ms_per_char": {"mu": 0.0, "sigma": 0.01, "min_ms": 0, "max_ms": 0},
    "part_gap": {"mu": 0.0, "sigma": 0.01, "min_ms": 0, "max_ms": 0},
    "max_total_delay_ms": 8000,          # pacing never costs a sale
}

SALES_SETTINGS: dict[str, Any] = {
    "proactiveness": "medium",           # low | medium | high
    "may_mention_offers": True,
    "honorific": None,                   # optional word added after a customer's name; the owner may set one, nothing is assumed
    "handoff_value_threshold": 50000,    # order value that always alerts the owner (high_value)
    "language_default": "en",
}

LIMITS: dict[str, Any] = {
    "max_concurrent_turns": 2,
    "llm_tokens_per_day": 500_000,
    "outbound_per_day": 2_000,
}
