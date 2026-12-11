"""How a reply is split into WhatsApp messages (ADR 0026, revised by ADR 0069).

People on WhatsApp send a longer answer as a few short messages, not one block. So: the writer's own parts are kept as it wrote them,
and a single long part is cut at paragraph ends, then sentence ends, into messages of about `split_over_chars` characters, at most
`max_parts` messages (overflow joins the last one, nothing is dropped). A short answer stays one message.

Pure and deterministic: it only cuts at whitespace between the writer's sentences and never changes a word, so the price checks that
already ran on the text still hold (INV-2). Thresholds are per-business settings, not constants. Sentence ends are read from
punctuation used across scripts (. ! ? and the Devanagari, CJK and Arabic stops), never from words of any language."""
from __future__ import annotations

import re

JOIN = "\n"
_PARA = re.compile(r"\n\s*\n|\n")
_SENT = re.compile(r"(?<=[.!?।॥。！？؟])\s+")


def _units(text: str) -> list[str]:
    """Paragraphs, and inside a paragraph its sentences: the places where a person would start a new message."""
    out: list[str] = []
    for para in _PARA.split(text):
        para = para.strip()
        if para:
            out += [s.strip() for s in _SENT.split(para) if s.strip()]
    return out


def split_long(text: str, limit: int, max_parts: int) -> list[str]:
    """Cut one long text into about-even messages of at most about `limit` characters, at sentence ends (a sentence is never cut)."""
    text = text.strip()
    if len(text) <= limit or max_parts <= 1:
        return [text] if text else []
    units = _units(text)
    n = min(max_parts, len(units), -(-len(text) // limit))          # how many messages: enough for the length, within the ceiling
    if n <= 1:
        return [text]
    total = sum(len(u) + 1 for u in units)
    ends, run = [], 0
    for i, u in enumerate(units[:-1]):
        run += len(u) + 1
        ends.append((i + 1, run))
    cuts: list[int] = []
    for k in range(1, n):                                            # the sentence end closest to each even share of the text
        want = k * total / n
        options = [(abs(r - want), i) for i, r in ends if i > (cuts[-1] if cuts else 0)]
        if options:
            cuts.append(min(options)[1])
    bounds = [0, *cuts, len(units)]
    return [" ".join(units[a:b]) for a, b in zip(bounds, bounds[1:], strict=False) if a < b]


def shape_reply(parts: list[str], customer_texts: list[str], *, max_parts: int = 3, split_over_chars: int = 160,
                burst_chars: int = 80) -> list[str]:
    """`customer_texts` and `burst_chars` are kept for the call signature; the writer already mirrors the customer's rhythm."""
    del customer_texts, burst_chars
    parts = [p.strip() for p in parts if p and p.strip()]
    if not parts:
        return []
    if max_parts <= 1:
        return [JOIN.join(parts)]
    if len(parts) == 1:
        parts = split_long(parts[0], split_over_chars, max_parts)
    if len(parts) > max_parts:                       # the ceiling: overflow joins the last message, nothing is dropped
        parts = [*parts[: max_parts - 1], JOIN.join(parts[max_parts - 1:])]
    return parts
