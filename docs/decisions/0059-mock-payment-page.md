# 0059 A stand-in payment page (PAYMENT_PROVIDER=mock)

**Status:** accepted · 2026-12-03 · founder: "mock the pay, redirect, then that page just says mark as paid"

## Context
`test` settles an invoice the moment "Pay" is pressed, so the redirect to a hosted gateway page and the return were never exercised; `manual` leaves the invoice open for the platform team. A real gateway (Razorpay) sends the owner to its page and calls back when money moves.

## Decision
A third provider, `mock`: "Pay" returns a `checkout_url` (`/api/v1/mock-pay/<unguessable reference>`) and the app redirects the browser there with a `return` path. The page shows the invoice and has two buttons, **Mark as paid** (what the gateway's callback would do: the payment succeeds, the invoice is paid, the plan starts, the receipt mail is queued, all in one transaction; idempotent) and **Cancel**. Either sends the owner back to the Billing page with `?paid=1` or `?canceled=1`, and only to a path of the same site (never another host). The page and its two POSTs answer 404 unless the mock gateway is the provider in use, and the setting is refused in production, like `test`. Asking for manual payment details twice no longer fails ("That already exists"): each attempt has its own reference.

## How to revisit
Replace `MockGateway` by a real provider that returns its own `checkout_url` and confirms by signed webhook; the app's redirect and the return handling stay.
