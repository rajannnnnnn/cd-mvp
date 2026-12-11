"""Catalog and pricing input/output models. Validation mirrors the DB CHECK constraints so owners get a
useful error before the database refuses. Floor prices are WRITE-ONLY (INV-1): they exist on input
models only and never on any output model."""
from __future__ import annotations

import re
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator

Disclosure = Literal["fixed", "range", "starts_from", "after_qualifying", "on_request"]
Availability = Literal["in_stock", "limited", "made_to_order", "out_of_stock"]
ItemKind = Literal["product", "service"]
_MONEY = re.compile(r"^[0-9]{1,10}(\.[0-9]{1,2})?$")


def _plain_money(v: Any) -> Any:
    """A price is a plain number: digits and at most one decimal point with up to two places. Anything a person could mistype or paste
    (letters, 1,200, 1e3, spaces, signs, NaN) is refused here, so it never reaches the pricing engine or the database."""
    if v is None or isinstance(v, Decimal):
        return v
    if isinstance(v, bool):
        raise ValueError("must be a number such as 1200 or 1200.50")
    if isinstance(v, int):
        v = str(v)
    elif isinstance(v, float):
        v = repr(v)
    if isinstance(v, str) and _MONEY.fullmatch(v):
        return Decimal(v)
    raise ValueError("must be a number such as 1200 or 1200.50 (digits and one decimal point only)")


Money = Annotated[Decimal, BeforeValidator(_plain_money)]


class RequirementIn(BaseModel):
    type: Literal["quantity", "advance_payment", "repeat_customer"]
    min: int | None = Field(default=None, ge=2, le=1000)


class PolicyIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    disclosure: Disclosure
    currency: str = Field(default="INR", pattern="^[A-Z]{3}$")
    list_price: Money | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    range_min: Money | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    range_max: Money | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    negotiable: bool = False
    ai_may_negotiate: bool = False
    concession_steps: int = Field(default=0, ge=0, le=10)
    concession_requires: list[RequirementIn] = []
    round_to: Money = Field(default=Decimal("1"), gt=0, max_digits=12, decimal_places=2)
    # WRITE-ONLY. Never returned by any endpoint, never logged.
    floor_price: Money | None = Field(default=None, gt=0, max_digits=12, decimal_places=2, repr=False)
    clear_floor: bool = False

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        d = self.disclosure
        if d in ("fixed", "starts_from") and self.list_price is None:
            raise ValueError(f"disclosure '{d}' needs a list price")
        if d == "range" and (self.range_min is None or self.range_max is None or self.range_min > self.range_max):
            raise ValueError("disclosure 'range' needs range_min <= range_max")
        if self.negotiable and self.list_price is None:
            raise ValueError("a negotiable item needs a list price")
        if self.ai_may_negotiate and not self.negotiable:
            raise ValueError("AI negotiation requires the item to be negotiable")
        if self.ai_may_negotiate and self.concession_steps < 1:
            raise ValueError("AI negotiation needs at least one concession step")
        if self.floor_price is not None and self.list_price is not None and self.floor_price > self.list_price:
            raise ValueError("floor price cannot be above the list price")
        if self.floor_price is not None and self.clear_floor:
            raise ValueError("set a floor or clear it, not both")
        return self


class PolicyOut(BaseModel):
    disclosure: Disclosure
    currency: str
    list_price: Money | None
    range_min: Money | None
    range_max: Money | None
    negotiable: bool
    ai_may_negotiate: bool
    concession_steps: int
    concession_requires: list[dict[str, Any]]
    round_to: Money
    floor_set: bool          # whether a floor exists; the VALUE is never exposed


class VariantIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(default="default", min_length=1, max_length=120)
    attributes: dict[str, Any] = {}
    availability: Availability = "in_stock"
    stock_qty: int | None = Field(default=None, ge=0)
    duration_min: int | None = Field(default=None, ge=5, le=10080, description="Services only: how long it takes, in minutes")
    is_default: bool = False
    active: bool = True
    policy: PolicyIn


class VariantOut(BaseModel):
    id: uuid.UUID
    name: str
    attributes: dict[str, Any]
    availability: Availability
    stock_qty: int | None
    duration_min: int | None = None
    is_default: bool
    active: bool
    policy: PolicyOut | None


class ProductIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: ItemKind = "product"
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=4000)
    category: str | None = Field(default=None, max_length=120)
    attributes: dict[str, Any] = {}
    active: bool = True
    variants: list[VariantIn] = Field(min_length=1)

    @field_validator("variants")
    @classmethod
    def _one_default(cls, v: list[VariantIn]) -> list[VariantIn]:
        if not any(x.is_default for x in v):
            v[0].is_default = True
        return v

    @model_validator(mode="after")
    def _kind_fields(self) -> Self:
        for v in self.variants:
            fit_kind(self.kind, v)
        return self


def fit_kind(kind: str, v: "VariantIn") -> None:
    """A service has no stock or availability; a product has no duration (ADR 0067). Stock sent for a service is an error, not dropped."""
    if kind == "service":
        if v.stock_qty is not None:
            raise ValueError("a service has no stock count")
        v.availability = "in_stock"
    elif v.duration_min is not None:
        raise ValueError("only a service has a duration")


class ProductPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: ItemKind | None = None
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    category: str | None = None
    attributes: dict[str, Any] | None = None
    active: bool | None = None


class ProductOut(BaseModel):
    id: uuid.UUID
    kind: ItemKind = "product"
    name: str
    description: str | None
    category: str | None
    attributes: dict[str, Any]
    active: bool
    variants: list[VariantOut]
    created_at: datetime


class OfferIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=160)
    kind: Literal["percent", "flat", "bundle", "free_item"]
    value: Money | None = Field(default=None, gt=0, max_digits=12, decimal_places=2)
    free_item: str | None = Field(default=None, max_length=200)
    variant_id: uuid.UUID | None = None
    category: str | None = Field(default=None, max_length=80, description="Applies to every product in this category. Not together with variant_id.")
    conditions: dict[str, Any] = {}
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    may_cross_floor: bool = False
    active: bool = True

    @model_validator(mode="after")
    def _ok(self) -> Self:
        self.category = (self.category or "").strip() or None
        if self.category and self.variant_id:
            raise ValueError("an offer applies to one product variant or to a category, not both")
        if self.kind in ("percent", "flat", "bundle") and self.value is None:
            raise ValueError(f"offer kind '{self.kind}' needs a value")
        if self.kind == "percent" and self.value is not None and self.value > 100:
            raise ValueError("percent offer cannot exceed 100")
        if self.kind == "free_item" and not self.free_item:
            raise ValueError("free_item offer needs the item name")
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            raise ValueError("offer must end after it starts")
        return self


class OfferOut(OfferIn):
    id: uuid.UUID
    created_at: datetime
