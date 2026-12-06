"""Model-assisted end of turn (ADR 0057). The rules in eot.py stay the safety net and the upper bound: this wraps them and can only RELEASE a turn EARLY, when a small,
fast decision model is confident the customer has finished. It never makes anyone wait longer than the rules would, and any failure falls straight back to them.

The model is Jev (TypeSafe) on OpenRouter: a yes/no "noul" question answered with a probability, in well under a second, at a few hundredths of a cent. It reads the
meaning of the messages in any language, which no rule can. The request carries only the customer's words in this burst and one flag: no name, number, shop or price."""
from __future__ import annotations

import hashlib
import logging
import time
from collections import OrderedDict
from typing import Any

import httpx

from salesai.modules.conversations.eot import EndOfTurnPredictor, EotDecision, EotInput

log = logging.getLogger("salesai.eot")

QUESTION = {
    "type": "noul",
    "instructions": "Has the customer finished writing, so that the shop should reply now?",
    "criteria": {
        "true": "The messages form a complete thought, question or request, and the customer is now waiting for an answer.",
        "false": "The customer is clearly still writing: the last message is cut off, is only a greeting or a fragment that is usually followed by the real question, or announces that more is coming.",
    },
}
FAILURES_BEFORE_PAUSE = 5      # this many failed calls in a row and the model is skipped for a while, so a down service never adds its timeout to every check
PAUSE_S = 60.0


class JevEOT:
    def __init__(self, rules: EndOfTurnPredictor, *, api_key: str, base_url: str = "https://openrouter.ai/api", model: str = "typesafe/jev-1.14",
                 after_ms: int = 600, release_p: float = 0.85, timeout_ms: int = 800, client: httpx.AsyncClient | None = None, cache_size: int = 512):
        self.rules, self.api_key, self.url, self.model = rules, api_key, base_url.rstrip("/") + "/alpha/decisions", model
        self.after_ms, self.release_p, self.timeout_s = after_ms, release_p, timeout_ms / 1000
        self._client = client
        self._cache: OrderedDict[str, float] = OrderedDict()
        self._cache_size = cache_size
        self._failures = 0
        self._paused_until = 0.0

    async def decide(self, inp: EotInput) -> EotDecision:
        base = await self.rules.decide(inp)
        if base.ready or not self.api_key:
            return base                                              # nothing to speed up (or the shop's maximum wait has come)
        if not inp.texts or (inp.kinds and inp.kinds[-1] != "text") or not (inp.texts[-1] or "").strip():
            return base                                              # audio and pictures keep the rules' own timing
        quiet = int((inp.now - inp.last_message_at).total_seconds() * 1000)
        if quiet < self.after_ms:                                    # look again at the model's moment, not the rules' later one
            return EotDecision(False, max(150, min(base.wait_ms, self.after_ms - quiet)), base.reason)
        p, detail = await self._finished(inp, quiet)
        if p is not None and p >= self.release_p:
            return EotDecision(True, 0, "model_finished", detail)
        return EotDecision(base.ready, base.wait_ms, base.reason, detail)

    async def _finished(self, inp: EotInput, quiet_ms: int) -> tuple[float | None, dict[str, Any] | None]:
        texts = [(t or "")[:500] for t in inp.texts[-8:]]
        key = hashlib.sha1(("\x1f".join(texts) + str(inp.ai_asked_question)).encode()).hexdigest()       # noqa: S324  a cache key, not a secret
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key], {"model_p": self._cache[key], "cached": True}
        if time.monotonic() < self._paused_until:
            return None, None
        body = {"model": self.model,
                "state": {"messages_just_received": texts, "the_shop_just_asked_the_customer_a_question": inp.ai_asked_question,
                          "seconds_since_the_last_message": round(quiet_ms / 1000, 1)},
                "questions": {"finished": QUESTION}}
        t0 = time.perf_counter()
        try:
            client = self._client or httpx.AsyncClient()
            try:
                r = await client.post(self.url, json=body, headers={"Authorization": f"Bearer {self.api_key}"}, timeout=self.timeout_s)
            finally:
                if self._client is None:
                    await client.aclose()
            r.raise_for_status()
            data = r.json()
            p = float(data["answers"]["finished"]["noul"])
            cost = (data.get("usage") or {}).get("cost")
        except Exception as e:  # noqa: BLE001  a failing helper must never hold a customer up: the rules decide
            self._failures += 1
            if self._failures >= FAILURES_BEFORE_PAUSE:
                self._paused_until = time.monotonic() + PAUSE_S
                self._failures = 0
                log.warning("end-of-turn model failed %d times in a row (%s); using the rules alone for %d s", FAILURES_BEFORE_PAUSE, type(e).__name__, int(PAUSE_S))
            return None, None
        self._failures = 0
        self._cache[key] = p
        if len(self._cache) > self._cache_size:
            self._cache.popitem(last=False)
        return p, {"model_p": round(p, 3), "model_ms": int((time.perf_counter() - t0) * 1000), "model_cost_usd": cost}
