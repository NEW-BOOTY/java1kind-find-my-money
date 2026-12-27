# FIND MY MONEY™ v1.2.0 — Commercial Readiness & Deployment Checklist

Copyright © 2026 Devin B. Royal. All Rights Reserved.

This document states, plainly, what this release is, what an operator must
configure before selling it, and what it does not do. Nothing here is
aspirational: every claim was verified against the code and the test suite
(133 tests passing) at release time.

## What this product is

A focused profit-leak finder for small and mid-size businesses and the
bookkeepers / fractional CFOs who serve them. Connect the books (CSV upload
or an HTTPS ledger endpoint), press FIND MONEY, get a ranked list of
specific dollars being lost — each finding backed by the exact source
records — then record and verify recoveries. North-star metric:
Verified Profit Created.

## Sell it as

- Pilot: **$197/month**, one organization, all 15 detectors, unlimited
  runs and data sources, evidence workflow, email support.
- **14-day free trial**, no credit card. The trial is enforced in-app from
  organization creation; after it ends, FIND MONEY runs require an active
  subscription (when Stripe is configured — see below).
- First-run promise (honoured in the Pilot Agreement): if a customer's
  first run shows less than $197 in actionable findings, their first paid
  month is free.
- Bookkeeper / multi-client use is a separate **Bookkeeper plan** under a
  partner agreement — do not sell multi-client access on the single-org
  pilot price.

## Operator checklist before taking money

1. **Hosting:** run behind HTTPS (e.g. Cloudflare Tunnel or a reverse
   proxy). Set `FMM_COOKIE_SECURE=1`, `FMM_HOST=127.0.0.1`, a persistent
   `FMM_DATA_DIR`, and a generated `FMM_SECRET_KEY`. No-Docker start
   (`./start.sh`) is the primary path; Docker is optional.
2. **Stripe (required to enforce payment):** create the $197/month price,
   set `STRIPE_SECRET_KEY`, `STRIPE_PRICE_ID`, `STRIPE_WEBHOOK_SECRET`,
   and register the webhook endpoint for subscription + invoice events.
   Until Stripe is configured the app runs in "unconfigured" mode and the
   trial gate does not block runs — do not sell in that state.
3. **Email:** set the `FMM_SMTP_*` variables, or password resets and team
   invites cannot be delivered.
4. **Encryption key:** the vault key for connector credentials is
   generated at `$FMM_DATA_DIR/.encryption_key` (mode 0600) or pinned via
   `FMM_ENCRYPTION_KEY`. Back it up with the database; losing it makes
   stored credentials unrecoverable.
5. **Backups:** schedule `deploy/backup.sh` (or equivalent) for the data
   directory. Verify a restore once before launch.
6. **Demo account:** if you seeded the demo, change or delete the demo
   login before exposing the deployment.
7. **Legal:** Terms and Privacy in-app are aligned with the pilot offer as
   of v1.2.0. Have counsel review before selling outside the pilot, and
   before making any compliance claim (this product is **not** SOC 2 or
   ISO 27001 certified and must not be marketed as such).

## What it does NOT do (do not sell these)

- **No live OAuth account connections yet.** QuickBooks, Xero, Stripe,
  HubSpot and M365 records arrive via CSV upload or the generic HTTPS
  endpoint with payload mappers. "Connect QuickBooks in one click" is not
  in this release.
- **No automatic recovery actions.** The product drafts the reminder email;
  the customer sends it. It does not chase invoices, cancel subscriptions,
  or move money.
- **No SSO/MFA, no Postgres, no public API** in this release. SQLite is
  the supported database; plan a migration before multi-thousand-record
  or multi-tenant-at-scale deployments.
- **Predictions are transparent heuristics**, not machine learning, and
  must be described that way.
- Findings are **estimates with stated assumptions**, verified only when a
  recovery passes the evidence workflow. Marketing must label the
  $145,122 validation example as sample data (it is, in all sales files).

## Verification at release

- Full test suite: **133 passed** (`pytest tests/`), including v1.2 tests
  for encryption at rest, per-currency totals, cross-connection entity
  identity, finding persistence, detector error isolation, SSRF DNS
  checks, upload + auto-detection, sample data, data export, and the
  trial/subscription gate.
- Fresh-database smoke test: setup → register → sample data → FIND MONEY
  run → dashboard renders findings — verified for this release package.
- Audit log is hash-chained; `python -m app.cli verify-audit` checks it.

Copyright © 2026 Devin B. Royal. All Rights Reserved.
