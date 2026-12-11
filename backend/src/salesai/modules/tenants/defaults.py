"""Seed values for per-tenant settings. After creation these live in the database and are tunable per
business; nothing in the engine reads these constants at runtime (Technical Design: never constants)."""
from __future__ import annotations

from typing import Any

CONVERSATION_SETTINGS: dict[str, Any] = {
    "first_check_ms": 1200,              # first end-of-turn check after a customer message
    "max_wait_ms": 12000,                # never wait longer than this to batch messages
    "min_quiet_complete_ms": 1200,       # quiet time needed when the last message looks complete
    "min_quiet_incomplete_ms": 3500,     # ... when it looks unfinished
    "default_gap_ms": 4000,              # assumed customer gap until history exists
    "owner_pause_minutes": 120,          # AI pause after the owner replies manually (FR-CV-9)
    "business_hours_behavior": "reply_normally",   # reply_normally | slower | wait_for_open
    "nudge_after_minutes": 240,          # one in-window nudge after the customer goes quiet (FR-SL-8)
    "history_tokens": 1500,              # how much of the chat every model call is given, by length (estimated tokens), within the 48-hour hard cap
    # reply shape (ADR 0026): one message unless the answer is long or the customer writes in short bursts
    "max_reply_parts": 3,                # ceiling on messages per reply; a safety valve, not a target
    "split_over_chars": 320,             # a reply longer than this may go as several messages
    "burst_message_chars": 80,           # several customer messages this short in one turn = writing in bursts
}

TIMING_PARAMS: dict[str, Any] = {
    # log-normal priors (ms); replaced per business as owner echo data accumulates
    # No human-like pacing (ADR 0057): the model and the wait for the end of the customer's turn are already the delay. Read ticks and typing do not wait on purpose;
    # only the messages of ONE reply are spaced, one to two seconds apart.
    "read_delay": {"mu": 0.0, "sigma": 0.01, "min_ms": 0, "max_ms": 0},
    "typing_ms_per_char": {"mu": 0.0, "sigma": 0.01, "min_ms": 0, "max_ms": 0},
    "part_gap": {"mu": 7.31, "sigma": 0.25, "min_ms": 1000, "max_ms": 2000},
    "max_total_delay_ms": 8000,          # pacing never costs a sale
    "slower_multiplier": 2.5,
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
