# 0088: Soft delete, closed shops keep their tax records, customer erasure, and rolling windows with legal floors

Status: accepted (2026-12-16). Founder: "start with the proposed values"; "Database only for now" (no Trash screen); "Button on the customer
page" (erasure); "Yes, as planned" (a closed shop keeps its tax records). Implements sections 4 and 5 of the restructuring plan of 14 Dec 2026
(the explorer's RESTRUCTURE_PLAN.md v3). Supersedes the open part of ADR 0021 and completes ADR 0030.

## Context
- "Delete" removed rows for good: a product, a team member, an offer, a style example or a picture could not be recovered, and a mistake
  in code could erase them too.
- Deleting a shop erased its invoices and payments, which GST and company law require keeping for 8 years.
- Chats and AI records were kept forever by default. Several platform logs were kept for less than the law requires: webhooks 30 days,
  sign-ins 2 days, invalid webhooks 3 days. Others, AI runs and AI steps, were never cleaned at all.
- There was no way to act on a customer's request to delete their data (DPDP).

## Options
1. **Keep hard deletes and add backups.** A backup cannot restore one product, and it does not stop a bug.
2. **Soft delete in the application only** (a `deleted_at` filter in each query). One forgotten filter shows deleted rows to the AI.
3. **Soft delete enforced by the database** (chosen). A restrictive row-security policy hides deleted rows from the shop's logins, and
   those logins lose the DELETE right on these tables. A spike showed that such a policy also blocks the shop's own soft-delete UPDATE
   (Postgres checks the new row against SELECT policies). So the delete runs through `soft_delete()`, a definer function that refuses
   any table outside its list and any other shop's row.

## Decision
- **Soft delete:** business_users, products, product_variants, offers, style_examples and media_images get `deleted_at`, `deleted_by`
  and `delete_reason`.
  - Deleting a product takes its variants, their offers and its pictures with it.
  - A removed member can be added again: the uniqueness check counts only members who have not been removed.
  - A deleted picture frees its welcome slot and its place in the limits, and its stored file is kept.
  - Removed members' rows go after `REMOVED_MEMBER_RETENTION_DAYS` (400), through `purge_removed_members()`. That function refuses a
    window under 180 days.
  - There is no Trash screen yet; support can restore a row by clearing `deleted_at`.
- **Closing a shop** (after the 60-day grace, or from the console) calls `close_shop()`. It:
  - deletes the shop's sign-in sessions and its encryption key, so stored tokens become unreadable;
  - disconnects its numbers and frees their Meta ids;
  - removes pending work, the catalogue, style examples, knowledge gaps, config proposals and learning records;
  - redacts the team ("Former member") and the customer details on deals;
  - keeps the business row as a tombstone: status `churned`, `deleted_at` set, the profile reduced to legal name, GSTIN, address,
    state and PAN.
- **Billing records stay 8 years.** Invoices, payments, subscriptions, usage notices and the audit log refer to the business with
  `ON DELETE RESTRICT`, so the database refuses to lose them. `purge_closed_shop()` removes the tombstone after
  `BILLING_RETENTION_DAYS` (2922); it refuses a shorter window.
- **Sales records outlive their chat.** When a chat, customer or product is removed, deals, negotiations and learning records lose
  only that link (`ON DELETE SET NULL` on that one column). The deals list shows such a deal without a customer.
- **Customer erasure** (`POST /customers/{id}/erase`, owner only; an "Erase" button on the Customers page):
  - Takes effect at once: the number moves to `erased_wa_id`, `wa_id` becomes `erased:<id>`, and the name and profile are cleared.
  - The customer is opted out, pending timers are cancelled, and the customer and their chats disappear from every list.
  - A new message from that number starts a new customer.
  - The chats stay as the year-long processing log; the retention job removes them and the customer after `ERASURE_AFTER_DAYS` (400).
- **Rolling windows** (proposed values, approved):

  | What | Default | Floor |
  |---|---|---|
  | Chats, whole, after their last message | 400 | 365 |
  | AI decisions | 400 | 365 |
  | AI runs and steps | 400 | 365 |
  | AI step full text | 30 | none |
  | Webhook records | 400 | 365 |
  | Webhook bodies | 30 | none |
  | Invalid webhooks | 200 | 180 |
  | Sign-in records | 400 | 365 |
  | Mail records | 400 | 365 |
  | Mail bodies | 30 | none |
  | Resolved alerts and alert deliveries | 200 | 180 |
  | Ticket pictures after the ticket is resolved | 400 | 365 |
  | Accounts that belong to no shop | 200 | 180 |
  | Heartbeats | 7 | none |
  | Rate counters | 2 | none |

  - The floors are in `config.LEGAL_MINIMUMS`. A setting below its floor stops start-up with the rule it breaks.
  - A closed shop's chats follow the erasure window even when the chat window keeps chats forever.
  - Customers with no chat left go too, unless the owner marked them personal or they opted out; those are instructions to keep.
- **Rules behind the floors** (sources in the plan, read 14 Dec 2026):
  - DPDP Rules 2025, rule 8(3): one year for personal data and its processing logs; in force from 13 May 2027.
  - CERT-In direction of 28 April 2022: logs kept 180 days.
  - IT Rules 2021, rule 3(1)(h): user information kept 180 days after the account ends.
  - Companies Act 2013, section 128(5): books of account kept 8 years.

## Consequences
- Nothing the shop deletes is lost, and no code path with the shop's login can hard-delete the catalogue or the team.
- The database grows to a flat size instead of forever (plan, section 7).
- On the first daily run after deploy, chats whose last message is more than 400 days old are deleted. Before, the default kept them
  forever.
  - There is no count-only week. Today's data is younger than the window, so that run deletes nothing.
  - A deployment that already holds older chats should set `CHAT_RETENTION_DAYS=0` until it has looked.
- No deploy/.env change is needed: the new settings have their defaults, and the deploy templates never listed the old retention keys.
- Deletes run in one statement per shop per table. Batching becomes worthwhile when one shop's daily share runs into hundreds of
  thousands of rows.
- To confirm with a lawyer: blanking the AI's full text at 30 days (the conservative choice is 365). And with a chartered accountant:
  the 8-year billing period.
- Not in this change (the plan's later steps):
  - partitioning ai_steps and webhook_events;
  - the review fixes (links from AI records to turns, the price checks, who-did-it links);
  - retention for the console's own sessions and email codes (the console's login owns those tables);
  - a Trash screen.

## How to revisit
- Each window is a setting: change it in `.env`, but never below its floor.
- To restore a soft-deleted row, clear `deleted_at`. To bring hard delete back, re-grant DELETE and drop the `hide_deleted` policies;
  no data is lost by either.
- The RESTRICT links can return to CASCADE only by a migration that someone has to write on purpose.
