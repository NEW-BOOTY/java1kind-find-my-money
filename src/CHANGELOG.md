# Changelog

## 1.2.1 - 2026-11-19 — Stripe connector-helper transport
- Billing can now run through the JAVA1KIND Stripe connector helper
  (FMM_STRIPE_HELPER, the Revenue Sentinel pattern): the app never holds a
  secret key, API calls shell out to stripe_api.py, responses with
  livemode=true are refused (test-mode only), and webhook signatures are
  verified with a stdlib HMAC implementation. Direct-key mode
  (STRIPE_SECRET_KEY + SDK) is unchanged for standard hosting.

## 1.2.0 - 2026-11-19 — Commercial release
- Simplicity: drag-and-drop CSV upload with automatic record-kind detection
  (paste kept as fallback); a FIND MONEY run always syncs ALL connections
  (v1.1 silently ran only the dashboard-selected one); one-click sample data
  inside the product; invoices-first 3-step onboarding on the dashboard.
- Findings UX: human evidence tables by default (raw JSON under Technical
  details); ready-to-send payment-reminder draft on overdue-invoice
  findings; three plain tiles — Found (estimated) / In progress / Actually
  recovered; owner-language renames (Your data, Money recovered,
  "I did this"); currency is now a dropdown at signup.
- Correctness: dashboard/run totals are per-currency and never mixed
  (v1.1 summed across currencies and labelled the sum as base currency);
  entity identity now includes the connection, so the same record from two
  sources no longer overwrites itself; findings carry a stable fingerprint
  and keep their identity (and claims) across runs; per-detector error
  isolation — one failing detector marks the run "partial" instead of
  killing it; versioned schema migrations (schema v2) upgrade v1.x
  databases in place.
- Security: connector tokens, API keys and uploaded CSV data are encrypted
  at rest (app/crypto_vault.py; key held outside the database); SSRF guard
  resolves DNS and checks every resulting address, requires HTTPS for
  public endpoints, and no longer follows redirects; only admins can run
  FIND MONEY or manage billing; Stripe webhook handler resolves the org
  from the customer when metadata is absent (v1.1 silently dropped those
  events) and stores only minimal event records, not full payloads.
- Commercial: 14-day free trial from organization creation (no card);
  after the trial, runs require an active subscription when Stripe is
  configured; data export (JSON) for every organization; Terms gained a
  Billing & Pricing section; Privacy corrected (records are stored,
  third parties named, encryption claims match the implementation);
  landing page placeholder testimonial removed and sample-data examples
  labelled as such; pilot/bookkeeper terms aligned across all sales docs.
- Tests: 133 passing (13 new v1.2 feature tests).
- Known limits (unchanged, stated honestly): live QuickBooks/Xero/Stripe
  account connections are payload mappers over the HTTPS transport, not
  OAuth — CSV upload is the supported on-ramp; no SSO/MFA; SQLite is the
  supported database at SMB scale.


## 1.1.0 - 2026-11-08
- Reconciliation engine (`app/reconciliation.py`): cross-source payment identity
  and net cash projections. File sources (csv/http) with matching identity auto-
  merge into one economic event. Cross-source matches (different providers) create
  human-review candidates — never auto-merged. Payment reversals (refund,
  chargeback, reversal, failed_settlement, dispute, write_off, correction) link to
  the original event and reduce its net. All revisions and decisions are append-
  only. Wired into the FIND MONEY orchestrator pipeline after normalization.
- Currency-aware Decimal money module (`app/money.py`): Decimal-based amounts with
  correct rounding per currency, minor-unit conversion (Stripe cents), zero-decimal
  and three-decimal currency sets. No external dependencies.
- Reconciliation page in the web UI (`/reconciliation`): view economic events, net
  projections, revision history, and pending candidates. Admins can review
  candidates (match/distinct) with a reason. Linked from dashboard and results nav.
- Adjustment entity kinds registered in the normalization engine: refund, chargeback,
  reversal, failed_settlement, dispute, write_off, correction.
- 28 new reconciliation tests covering identity deduplication, all payment lifecycle
  adjustments, out-of-order arrivals, currency mismatch orphans, over-refunds,
  corrections, cross-source candidates, human decisions, and idempotency.

## 1.0.0 - 2026-10-22
- Complete deployable implementation of the FIND MY MONEY blueprint set
  (Master Blueprint PRD/TRD, Engine Specification, Technical Architecture
  Blueprint, Business Blueprint) and the behavior of the original on-drive app.
- Connector framework with CSV and HTTP/JSON transports; payload mappers for
  QuickBooks, Stripe, and HubSpot record shapes.
- Normalization engine with content-hash deduplication and the source-record
  evidence model (content_hash, financial_period, normalization_version).
- Money Graph (relational graph layer) with revenue attribution.
- Profit Leak Engine (11 detectors), Opportunity Engine (renewals,
  upsell/cross-sell), Prediction Engine (cashflow risk, revenue decline),
  ROI Engine and Executive Agent Top Five Actions.
- FIND MONEY orchestrator: sync -> normalize -> graph -> detect -> rank ->
  executive summary, with per-detector insufficient-evidence reporting.
- Results lifecycle completing the original app's deferred workflow:
  claim -> evidence verification -> Verified Profit Created KPI.
- Owner auth (PBKDF2, sessions, CSRF), multi-organization tenancy with RBAC,
  hash-chained audit log with verification CLI.
- No-Docker start scripts (primary) and optional Docker packaging.
- 18-test pytest suite; end-to-end verified against the reference scenario
  (NOK 123.45 overdue invoice -> NOK 67.90 expected -> verified profit).
