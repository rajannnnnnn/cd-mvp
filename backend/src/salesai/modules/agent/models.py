"""Structured contracts between code and the model. Model output that drives actions is always
schema-validated (never parsed from free text). The model PROPOSES; code validates and executes."""
from __future__ import annotations

import re
import uuid
from collections.abc import Callable
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

Intent = Literal[
    "greeting", "product_inquiry", "price_query", "discount_request", "counter_offer", "availability",
    "business_info", "order_intent", "visit_intent", "affirmation", "complaint", "human_request", "out_of_scope",
    "unsupported_media", "not_interested", "identity_question", "thanks", "goodbye", "smalltalk", "unknown", "nudge"]
Action = Literal["reply", "silent", "handoff", "react_only"]
Stage = Literal["new", "exploring", "interested", "negotiating", "ready_to_buy", "won", "lost"]


def _label(default: str) -> Callable[[Any], str]:
    """A free-text label from the model (a language or script name), kept short and plain. Any language is allowed: the customer is answered in
    whatever they write (founder, 2026-11-24). A label the model garbles falls back to the default instead of failing the whole turn."""
    def clean(v: Any) -> str:
        if not isinstance(v, str):
            return default
        v = re.sub(r"[^\w\-_ /+().]", "", v, flags=re.UNICODE).strip().lower()[:40]
        return v or default
    return clean


Lang = Annotated[str, BeforeValidator(_label("en")), Field(description="The language the customer writes in: a code or plain name, e.g. en, hi, ta, bn, mr, te, gu, kn, ml, pa, ur, or hinglish for Hindi in Latin letters.")]
Script = Annotated[str, BeforeValidator(_label("latin")), Field(description="The writing system the customer uses, as a Unicode script name in lower case: latin, devanagari, tamil, bengali, telugu, gujarati, kannada, malayalam, gurmukhi, arabic ...")]
Topic = Literal["hours", "address", "delivery", "payment", "returns", "contact", "other"]


class _M(BaseModel):
    model_config = ConfigDict(extra="ignore")


class ProductRef(_M):
    variant_id: uuid.UUID
    quantity: int = Field(default=1, ge=1, le=100000)
    counter_price: Decimal | None = Field(default=None, ge=0)     # a price the CUSTOMER proposed
    advance_payment: bool = False


class Commitment(_M):
    kind: Literal["order", "visit"]
    variant_id: uuid.UUID | None = None
    quantity: int = Field(default=1, ge=1)
    delivery_address: str | None = None
    visit_time: str | None = None
    confirmed: bool = False


class PlannerOutput(_M):
    intent: Intent
    action: Action = "reply"
    lead_stage: Stage = "new"
    language: Lang = "en"
    script: Script = "latin"
    formality: Literal["casual", "neutral", "formal"] = "neutral"
    ask: Literal["price", "discount", "counter", "none"] = "none"
    product_refs: list[ProductRef] = []
    qualification: dict[str, Any] = {}
    commitment: Commitment | None = None
    info_topics: list[Topic] = []
    knowledge_question: str | None = None
    greeted: bool = False
    sincere_identity_question: bool = False
    wants_human: bool = False
    complaint: bool = False
    show_picture: bool = False         # a product picture would genuinely help right now (ADR 0064)
    selling_stopped: bool = False
    reaction_emoji: str | None = None
    handoff_reason: Literal["unknown_answer", "on_request_price", "below_floor", "customer_asked_human",
                            "complaint", "high_value", "other"] | None = None
    rationale: str = ""


class WriterOutput(_M):
    parts: list[str] = Field(min_length=1, max_length=4)
    reaction_emoji: str | None = None
    not_in_own_words: bool = False     # the business's own description did not say what was asked: the question is logged and the business pinged


class ComposeOutput(PlannerOutput):
    """One call does the planner's job and the writer's (ADR 0076). The planning fields go through the same rules and pricing engine as a
    planner's; `parts` is a draft that is used only when it fits what the code decided, with every price a `{price:<variant_id>}`
    placeholder filled from the engine. Empty `parts` = the model leaves the words to the writer."""
    parts: list[str] = Field(default_factory=list, max_length=4)
    not_in_own_words: bool = False


class CheckOutput(_M):
    scope_ok: bool = True
    claims_human: bool = False
    identity_ok: bool = True                  # when `must_disclose` was asked: the reply says it is the shop's assistant (false = it does not)
    invented_claims: list[str] = []
    issues: list[str] = []


def schema_of(model: type[BaseModel]) -> dict[str, Any]:
    """JSON schema handed to the provider for structured output."""
    s = model.model_json_schema()
    return s
