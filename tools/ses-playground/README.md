# SES playground

Proves the Amazon SES keys **on their own**, with the same two calls the product makes (`GetSendQuota`, `SendEmail`).
Standard-library Python only (3.10+), nothing to install. Not part of the product.

1. `copy tools\ses-playground\.env.example tools\ses-playground\.env` and fill in the 5 lines.
2. `python tools\ses-playground\ses.py check`: the keys and region, the daily limit, sandbox or production, and whether the sender and
   recipient are verified. Read-only. Each failure says what to fix.
3. `python tools\ses-playground\ses.py send`: one real test email to `SES_TO` (or `--to someone@example.com`).

`selftest` checks the request signing against AWS's published example, offline.
