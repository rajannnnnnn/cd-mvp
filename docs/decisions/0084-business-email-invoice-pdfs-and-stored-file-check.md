# 0084: A proven business email, invoice PDFs kept in S3, pictures from the app's own address, and a stored-file S3 check

Status: accepted (2026-12-13). Founder: "make the invoices real pdf and store em in s3"; "allow one email adress and make it optional,
and they receive all mails regarding their businesses there, billing, and all but not all lil things like each chat or each handoffs or
pings"; "not barely an input, but otp to the mail, by authenticator@"; "s3 check will be not only reachability but also check if a random
file exists ... so this lets us know if s3 is there but the bucket changed."

## Context
- Invoices were an HTML page printed by the browser: nothing to attach to a mail, nothing kept.
- The shop's email (`businesses.billing_email`, ADR 0054) was a bare field: a typo or someone else's address silently received
  tax invoices.
- Pictures added in onboarding did not show right after upload. The app was given a presigned S3 link, and the app's CSP
  (`img-src 'self' data:`) blocks other origins. WhatsApp was unaffected because it fetches the link itself.
- The S3 start-up check (ADR 0083) only wrote a probe object. A bucket that takes writes but is not the one the pictures were saved in
  (changed name, prefix or account) passed, and every old picture and invoice was then missing.

## Decision
1. **Invoice PDFs.** `billing/invoice_pdf.py` renders the tax invoice with fpdf2 (pure Python, no browser or system fonts in the image).
   - One file is stored per invoice state, at `{S3_INVOICE_PREFIX}/{business}/{number}-{status}.pdf` (default prefix `invoices`).
     The issued copy is kept when the paid copy is made.
   - `invoices.pdf_key/pdf_status/pdf_stored_at` (migration 0055) record what is stored.
   - Download (`GET /billing/invoices/{id}/pdf`) returns the stored copy for the current state, else renders it, stores it and returns it.
     A storage failure never blocks the download.
   - The web scheduler sweeps invoices whose stored state is behind (`store_pending_pdfs`, after each billing cycle).
   - The payment-received mail attaches the PDF.
   - Without S3 (local `MEDIA_STORAGE=db`) nothing is stored and the PDF is made each time.
   - The core Helvetica font is Latin-1. "Rs." stands for ₹, and text in other scripts prints as "?". Embedding a Unicode font
     (Noto) is the upgrade path.
2. **The business email is proven by a code.** It stays optional, owner only, set in onboarding (details step) or Settings.
   - `POST /business/email/code` creates a row in `email_verifications` (migration 0056, platform-only: no shop login can read it).
     The code is 6 digits, valid 10 minutes, at most 5 per business per hour, 5 tries. Only an HMAC of it is stored.
   - The code goes through the mail outbox as template `email_code` (purpose `codes`). It goes to the address being proven, never the
     current one, from `CLIENT_EMAIL_FROM_CODES` (authenticator@).
   - The web scheduler sends codes on a fast pass every 2 s; other mail keeps its half-minute round.
   - The plain code is removed from the outbox row once sent, failed or used.
   - `POST /business/email/verify` sets `billing_email`. A PATCH may only clear the address or repeat the current one; any new address
     is refused with `email_not_verified`.
   - What it receives: billing (invoices with their PDF, trial and plan notices, and now plan-usage warnings at 80% and at the cap,
     `usage_warning`), support and account mail. Never chats, hand-overs, deals or pings: no such mail template exists.
3. **Pictures in the owner app come from the app's own address.** `PictureOut.url` is a relative signed link
   (`/api/v1/media/{id}?e=&s=`), and that endpoint serves the bytes instead of redirecting to S3. WhatsApp still gets the presigned
   S3 link.
4. **The S3 check also finds a stored file.** After the write probe, the start-up check picks one random key the database says is in
   S3 (a picture or an invoice PDF), using the platform login, and HEADs it. A missing file fails the check and names the likely cause:
   another bucket, prefix or account. With nothing stored yet the check passes and says so.

## Consequences
- SES must allow the authenticator@ sender (it is on the already-verified domain). The S3 keys need PutObject and GetObject on the
  `invoices/` prefix, which the bucket-wide policy already gives.
- Existing addresses are kept as they are. Only changes need a code.
- Picture views from the app now pass through the web API (small images, up to 5 MB). WhatsApp's traffic is unchanged.
- A start-up now makes one extra S3 HEAD and one database read.

## How to revisit
- Non-Latin shop names on invoices: embed a Noto font in the image and switch `_t()` off.
- If picture traffic through the API grows, serve the app the S3 link through a CSP-allowed bucket origin or a CDN.
- More than one email per business (separate billing and support contacts) would need a founder decision; the column and outbox
  allow it.
