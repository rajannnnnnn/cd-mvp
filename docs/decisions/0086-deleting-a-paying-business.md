# 0086: Deleting a business that makes money needs two people (or one person and a day)

Status: accepted (2026-12-13). Founder: deleting a money-making business must not be easy.

## Context
- A console delete needed only the business name typed into a box. One stolen or careless session could erase a paying customer's
  chats, customers, products and prices, with no way back.
- With two admins (ADR 0085), a second person can be asked to agree.

## Options
1. **Name only** (as before). Too easy.
2. **Name, reason and a fresh authenticator code for every delete.** This stops a stolen session token, but not a stolen phone.
3. **Option 2, plus a second admin's approval for a business that makes money.** If there is one admin, they confirm again after a
   cooling-off period. Chosen.
4. **Soft delete with a grace period for every business.** Already covered by the owner-side deletion grace. Doing it for
   console deletes too adds a sweep, and still lets one person do it alone.

## Decision
1. **"Makes money"** means any of these:
   - the subscription is `active` or `past_due`;
   - an invoice was paid in the last 90 days;
   - an invoice is open.

   `GET /api/v1/operator/businesses/{id}/deletion` returns the answer, the reasons, the plan and status, the money received in
   90 days, the open invoices and any open request.
2. **Every delete** (`POST /api/v1/operator/businesses/{id}/deletion`) needs three things:
   - the exact name;
   - a reason of at least 10 characters;
   - a fresh authenticator code, checked on the server (single use).

   The name and reason are checked before the code, so a typo does not spend a code. The old `DELETE` by name is removed.
3. **A business that makes no money** is deleted at once (`200`). The trail records `tenant.deleted` with the reason.
4. **A business that makes money** is not deleted. The request returns `202` and becomes a row in `business_deletion_approvals`
   (migration 0058). The table is platform-only: no shop login can read it.
   - The row keeps the money facts at the time of asking.
   - There is at most one open request per business.
   - It expires after 72 hours (lazily, the next time requests are listed or acted on).
5. **Approval.** The other admin approves with their own fresh code. The business is then deleted, and the request records who
   decided and how many rows were deleted.
   - **Who cannot approve.** The asker can never approve their own request while a second admin is configured. The database also
     refuses a self-approval within 24 hours.
   - **One admin alone.** With one admin, that admin may confirm their own request after 24 hours, with a new code.
   - **Refusing and cancelling.** The other admin may refuse with a code. Either admin may cancel.
6. **Every step is audited** with `admin:<username>`: `tenant.deletion_asked`, `_approved`, `_refused`, `_cancelled`, `_expired`,
   `tenant.deleted`. Asking and deleting raise High alerts (`paid_business_deletion_asked`, `paid_business_deleted`), so the
   alert channels reach the other admin.
7. **Console.**
   - The delete dialog shows whether the business makes money and why: plan, status, money received in 90 days and open invoices.
     It asks for the reason, the name and a code.
   - A "Pending deletions" panel lists open requests. It offers approve or refuse with a code, or cancel, plus the last few decided
     requests.
   - The business list labels each plan plainly: "Trial · 5 days left", "Trial lapsed", "Growth · payment overdue",
     "Cancelled (was Growth)", "Pilot", with a "Paying" mark.

## Consequences
- Removing a paying customer takes two people, or one person on two days.
- A test or abandoned shop still goes in one step, with a reason and a code.
- The request outlives the business (`business_id` is set to null on delete), so the trail keeps the name, the reason and who decided.

## Built
`modules/tenants/paid_deletion.py`, routes in `api/routes/operator.py` (`plan_label`, the `makes_money` column), migration 0058,
`_grants.sql` (console only), and the console dialog and panel. Tests: `tests/test_paid_business_deletion.py`; `test_api.py` and
`test_audit_and_retention.py` moved to the new endpoint.

## Not done
- No scheduled sweep for expiry. Lazy expiry is enough, because only the console acts on requests.
- The owner's own deletion (with its grace period) is unchanged.

## How to revisit
- To change the 90-day window, the 72-hour expiry or the 24-hour cooling-off, edit the constants in `paid_deletion.py`. The cooling-off
  also needs a matching check in a new migration.
- If refunds or a payment provider add new money states, extend `money_status`.
