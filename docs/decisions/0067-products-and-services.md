# 0067 — Every item is a product or a service; the business describes itself in its own words

Status: accepted (2026-12-11, founder's decision)

## Context
Onboarding asked a service business about stock ("In stock", "Limited", "Out of stock"), which made no sense for a haircut or a
consultation. It also asked for a city instead of an address, typed opening hours as free text, made price look required, labelled
steps "Optional", and spread the business's own description across small boxes (about, delivery, returns, facts).

## Options
1. Keep one item type and hide stock fields when the business says it offers services. Mixed businesses ("both") stay confused.
2. Give every item a kind, product or service, and decide its questions by kind. Chosen.

## Decision
- `products.kind` is `product` or `service` (default `product`; existing items are products). A service never carries stock or
  availability (it is hidden with `active` instead) and may carry `duration_min` per option; a product never carries a duration.
  The database enforces both (trigger `product_variants_kind_rules`), and switching an item's kind clears the other kind's fields.
- The assistant is told the kind (`catalog_public.kind`, `duration_min`): for a service it never speaks of stock or delivery, and
  may say how long it takes (writer prompt, `kind_facts`).
- Price is never required: an empty price means "on request" (the assistant asks what the customer needs and tells the business).
- The business profile has a short `about` and a large `details` ("everything else customers should know"), both stored exactly as
  typed: no AI rewrites them. When a customer asks something not in the fixed fields, the writer is given these words and answers
  only from them (otherwise it says it will check); the hand-over ping stays for businesses that wrote nothing.
- Onboarding asks for the full address, takes working hours per day with time pickers (plus "by appointment only", stored as
  `hours.appointment_only`), and does not label steps optional or offer "skip" (Continue works without the answers).
- Pictures: choose the picture first; its description box appears next to it.
- Every page uses one frame (`.page`: 1,200 px wide at most, same padding); form pages keep their blocks to a 760 px column.

## Consequences
- Older businesses' delivery, returns, areas and facts open inside "everything else" in Settings and move there on save.
- Migration 0047 (kind, duration, triggers, view columns at the end).

## How to revisit
If services need bookable slots or capacity, add them to the service kind only; products are unaffected.
