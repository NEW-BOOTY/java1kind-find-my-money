# FIND MY MONEY™ — Code Audit (v1.1.1)

Scope: `~/workspace/find-my-money-live/src/app` only (excluded `.venv`, `.git`, `data/`, backups; did not read `.secret_key` or any database/user records). Code read, not re-tested. App is ~4,754 LOC Python; 104 test functions counted across 5 test files.
Copyright © 2026 Devin B. Royal. All Rights Reserved.

## 1. What it actually does today (verified from code)

- **Monolith:** One FastAPI app (`app/web/app.py`, 1,286 lines, server-rendered Jinja, 22 templates) + SQLite (WAL, `PRAGMA foreign_keys=ON`). No job queue, scheduler, cache, or separate API service. One JSON endpoint only: `GET /api/orgs/{org_id}/totals`.
- **Pipeline (`engine/orchestrator.py:run_find_money`):** synchronously, in the web request: sync every connection → normalize → delete-and-rebuild Money Graph → reconciliation `backfill()` → run all detectors → ROI rank → supersede all prior *open* findings → insert new findings → totals + hash-chained audit row. Run row is created as `running` first.
- **Detectors — 15 total, all hard-coded rules with hard-coded recovery rates:**
  - 11 leak detectors (`engine/detectors.py`): overdue invoices (0.55), failed payments (0.45), duplicate payments (same counterparty+amount+currency within 30 days of the *first* item, 0.90), vendor price creep (first-month vs last-month average, >8%, 0.60), low-margin customers/products (margin <15%, uplift to 25% target, 0.35), unused SaaS (seats/active, `last_used_days_ago≥60`, or usage <30%, 0.80), duplicate software (same category, keeps most expensive, 0.70), missed leads (stale ≥7d, valued only, 0.20), abandoned quotes (≥21d, 0.30), churn risk (≥3 invoices, none in 90d, annualized revenue at stake, 0.40).
  - 2 opportunity (`engine/opportunities.py`): renewals due in 0–45d (0.50); upsell/cross-sell — picks `candidates[0]`, i.e. the first catalog product in a category the customer has never bought (0.25, confidence low).
  - 2 predictions (`engine/predictions.py`, heuristics, not ML): cashflow risk (overdue ≥40% of open receivables, or overdue >2× avg monthly collections, 0.30); revenue decline (last month ≥15% below prior-3-month average, at stake = shortfall ×3, 0.30).
  - Every detector returns `insufficient_evidence` + reason when inputs are absent — it does not fabricate findings. Expected value = amount at stake × fixed rate, Decimal-rounded in detectors; ROI (`engine/roi.py`) = expected × confidence weight (1.0/0.7/0.45) ÷ effort (1–3); executive summary is a templated Top-5 text block, not an LLM.
- **Connectors (`connectors/`):** Only two real transports. (a) CSV — CSV *text is stored inside the connection's `config_json` in the DB*, one entity kind per connection. (b) Generic HTTP/JSON GET (Bearer / `X-Api-Key`, 3 retries, 30s timeout, dotted `records_path`, 50,000-record cap). QuickBooks/Stripe/HubSpot/Xero/M365 names all route to the same HTTP connector; there is **no OAuth, no pagination, no incremental/cursor sync, no webhook ingest**. Mappers exist only for QuickBooks (Invoice/Bill only — no Payment, despite the docstring), Stripe (charge/payment_intent/subscription), HubSpot (deal→opportunity, with `customer` set to the *deal name*). Xero/M365 have no mapper; `translate()` passes through any record with an `id`, else drops it.
- **Normalize (`normalize.py`):** Verbatim source record stored with SHA-256 content hash (dedupe via `INSERT OR IGNORE`), `financial_period`, `normalization_version=1`; projected to one flat `entities` row (type, amount as float, currency, counterparty string, date/due_date, status, full payload as JSON blob). 10 core kinds + 7 adjustment kinds (refund/chargeback/reversal/failed_settlement/dispute/write_off/correction). `source_updated_at` is always written as `None`. Amount parsing is heuristic (comma/dot locales); unparseable → `0.0` silently.
- **Money Graph (`graph.py`):** Relational, not a graph DB. Full delete + rebuild per run from entities; nodes keyed by lower-cased counterparty name string (`customer:<name>`), edges PAYS/SUPPLIES/GENERATES/COSTS/BELONGS_TO/CONVERTS_TO with summed weights. Only query is `revenue_attribution()` (top-25 PAYS into `company:self`). Detectors do not actually use the graph — they query `entities` directly.
- **Reconciliation (`reconciliation.py`, 691 lines — the most sophisticated module):** Cross-source payment identity into `economic_events`/`economic_aliases`. File sources (csv/http) auto-merge on a content fingerprint (id+currency+amount+period+customer+invoice); Stripe keys on payment-intent; other cross-source matches become human-review candidates (never auto-merged). Adjustments link by shared references, recompute net/state (`SETTLED/PARTIALLY_REVERSED/REVERSED/ON_HOLD/REVIEW_REQUIRED/MERGED`), fail-closed to `REVIEW_REQUIRED, net=0` on inconsistency, append-only revisions/decisions. **But:** no detector or dashboard total consumes `economic_events.net` — reconciliation is a parallel ledger surfaced only on its own page.
- **Results/KPI (`results.py`):** Finding → claim (amount+note) → verify (evidence note required) / reject → only verified amounts count as Verified Profit Created. Well-formed, audited.
- **DB (`db.py`):** All schema is one `CREATE TABLE IF NOT EXISTS` string (~20 tables) run on *every* connection (`init_db` in the `db()` context and in web `conn()`). No migrations/version table. Core columns are typed; most extensibility is `payload_json`/`data_json`/`config_json` text blobs. Hash-chained append-only audit log with `verify_audit_chain()`.
- **Billing (`billing.py`):** Stripe Checkout + Customer Portal + signed webhook (idempotent by event id, stores full event JSON), one hard-coded price ID from env (`STRIPE_PRICE_ID`, docstring: $197/mo pilot), org→customer mapping. **`has_active_subscription()` is defined but never called as a gate** — no route enforces a paid/trial state; billing is effectively optional decoration on a free product.

## 2. Strengths

1. Evidence discipline: findings carry source-record views; insufficient-evidence is a first-class outcome; verified-profit gate prevents estimate inflation.
2. Reconciliation design: conservative auto-merge, human review for cross-source, append-only revisions/decisions, fail-closed netting, Decimal money module (`money.py`, ISO-4217 exponents, Stripe minor-unit handling incl. UGX quirk).
3. Security basics are real: PBKDF2 (240k rounds), dummy-hash timing fix, login throttle (5/15 min), register/reset rate limits, CSRF on mutations, per-org RBAC checks on most mutations, security-headers middleware, SSRF guard + 50k fetch cap, DB file `0600`, hash-chained audit.
4. Simplicity/deployability: stdlib SQLite, no-Docker start, pinned `requirements.lock`, deterministic demo fixtures, broad test coverage on paper (security, reconciliation, registration).
5. Read-only toward source systems by design — low blast radius for a finance product.

## 3. Weaknesses / risks

**Correctness**
- **Multi-currency totals are wrong by construction:** `orchestrator.compute_totals()` sums `expected_value` across currencies with no FX conversion, then labels the sum with the org's base currency. Several detectors also pick `invoices[0].currency` for mixed-currency sets (predictions, churn).
- **Entity identity collision:** entity ID = hash(org|kind|source_record_id) — *connection is not in the key*. The same record ID arriving from two connections (exactly the reconciliation use case) `INSERT OR REPLACE`s one entity over the other, undermining cross-source aliasing.
- **No finding identity across runs:** every run supersedes all open findings and mints new IDs. No dedupe, no "still present / resolved / worsening" trend, and a claim workflow can be orphaned from the recurring underlying issue.
- **Detector brittleness:** thresholds/rates are magic constants (30d duplicate window anchored only to the first item, so chains/clusters are missed; price creep compares only first vs last month and ignores gaps/volume; churn annualizes over a possibly tiny span; upsell recommends an arbitrary first candidate). Status matching depends on free-text lower-cased source statuses with no canonical status mapping per provider.
- **Mapper data loss feeds reconciliation:** Stripe mapper strips `amount_refunded`, refund/chargeback objects, customer identity, and invoice links that `reconciliation.py` later expects in the payload — so Stripe-sourced reversals largely cannot net. QuickBooks mapper has an operator-precedence-sensitive condition (`entity=="Invoice" or "Line" in rec and "CustomerRef" in rec`) and no Payment mapping.
- **Silent data loss in normalize:** unknown kind / missing ID / unparseable amount are counted or zeroed, never surfaced as a data-quality report to the user; changed records from a provider are never timestamped (`source_updated_at=None`).

**Scale / reliability**
- **One detector exception kills the run:** the detector loop in `run_find_money` has no per-detector try/except (only connector sync is guarded). A crash leaves the run permanently `running`, no findings persisted, no error recorded.
- **Everything is synchronous and O(n²)-prone:** sync + graph rebuild + reconciliation in the HTTP request; `_evidence()` does per-row source-record queries (N+1); `reconciliation.register()` re-scans *all* aliases for every entity (quadratic on backfill); graph is fully rebuilt per run. Fine at fixture scale, will stall at tens of thousands of records / the 50k cap.
- **SQLite + per-request `init_db`:** schema script executed on every connection; single-writer WAL will bottleneck concurrent orgs/users; no connection pooling, indexes are minimal (entities by org+type, findings by org+status only).
- No pagination/incremental sync means every run re-fetches full history; CSV connections re-store and re-parse the entire CSV text stored in the DB row each sync.

**Security / compliance**
- **Connector secrets and financial data in plaintext:** HTTP tokens/API keys and entire uploaded CSVs sit in `connections.config_json`; billing webhook `data_json` stores full Stripe event payloads. DB `0600` is the only protection (assessment F-08, "envelope encryption roadmap P2" — still open in code).
- **SSRF guard is incomplete:** it checks only literal IP hosts; a public DNS name resolving to a private address is allowed (assessment itself notes this residual), and `follow_redirects=True` lets a public URL redirect inward. Plain `http://` connector URLs are also accepted, exposing bearer tokens in cleartext.
- **Authorization gaps:** `POST /run` and `POST /billing/checkout` / `/billing/portal` check login+CSRF but no `require_role` — any *member* can trigger full syncs/runs and open billing actions (sync itself was fixed to admin in F-04; run was not).
- No MFA, no session revocation list, no password-reset token reuse check beyond `used_at`, email is optional (SMTP unset → links returned to admins out-of-band). No data-retention, export/delete-per-org (account delete exists; org data erasure/GDPR-style export does not), no SOC 2-style controls — expected gaps, but they block larger customers.
- `requirements.txt` uses `>=` ranges; only `requirements.lock` pins — installs that follow the README path depend on `start.sh` using the lock (verify it does).

**Billing / product**
- Single price, no tiers, seats, trials, usage limits, dunning, tax handling, or entitlement check anywhere. `_upsert_subscription` has dead code: it returns early when `org_id` is falsy before the customer→org fallback that could resolve it, so metadata-less subscription events are silently dropped (invoice paid/failed handlers similarly no-op). Subscription `created_at` is overwritten with `now` on every update.

## 4. Missing capabilities for a business product

- Real integrations: OAuth connect flows (QuickBooks Online, Xero, Stripe, HubSpot, M365/Outlook, Salesforce), bank feeds (Plaid), payroll/expenses, and scheduled/incremental sync with cursors and provider webhooks.
- Action layer: today findings are read-only advice. No one-click actions (send collection email/reminder sequence, retry a failed payment, cancel a subscription, create a task), no integrations with email/Slack/CRM/tasks, no assignment/owner/SLA on a finding.
- Workflow depth: finding comments, owners, due dates, snooze, bulk actions, approval workflows, multi-step verification (verifier ≠ claimer separation of duties is not enforced — same admin can claim and verify).
- Reporting: no exports (CSV/PDF/board pack), no period comparisons, benchmarks, forecasts beyond two heuristics, no alerts/subscriptions, no API keys / public API / webhooks out.
- Onboarding & trust: no guided data-quality report ("we could check X if you connect Y" exists only as insufficient-evidence lines), no sandbox/sample-data mode in-product (demo is CLI-seeded), no audit-log viewer in UI.
- Commercial: trials, plan gating, per-seat pricing, invoicing/tax (Stripe Tax), dunning, entitlement enforcement, usage metering.
- Intelligence: rates/thresholds are global constants — no per-org configuration, no learning from claim/verify outcomes (the verified-results data that could calibrate recovery rates is collected but never fed back), no anomaly detection beyond fixed thresholds, no LLM explanation/action drafting.

## 5. Technical debt

- `app/web/app.py` is a 1,286-line god module: routing, auth, orgs, findings, results, reconciliation UI, account/team, billing, webhooks, and the only API endpoint all in one `create_app()` closure; templates + route logic will resist any API/mobile/second client.
- Schema-by-`CREATE IF NOT EXISTS` with no migrations: any column change to an existing deployment is manual; billing schema is lazily created by a separate `ensure_billing_schema()` on first billing call.
- JSON-blob sprawl (`payload_json`, `data_json`, `evidence_json`, `config_json`, `totals_json`) — unqueryable, unvalidated, no schema versioning per blob; `NORMALIZATION_VERSION` exists but no re-normalization path uses it.
- Floats for money in entities/findings (REAL columns, float sums in detectors) vs Decimal only in reconciliation/detector expected-value — two money regimes in one codebase.
- Graph layer is dead weight as built: rebuilt every run, barely queried, unused by detectors.
- Detector registry is a static list of functions with positional `(conn, org_id, today)` signatures and dict findings — adding/configuring a detector means editing core code; no per-org enable/disable or threshold config.
- README drift: claims "18 tests" and mappers "covered by tests" for providers whose live path is unimplemented; BUILD_SPEC's Phase-5/billing framing is more complete than the code.

## 6. Future-proofing recommendations (concrete)

**P0 — fix before selling broadly**
1. **Migrations + data model v2:** adopt Alembic-style versioned migrations (works on SQLite, eases Postgres move). Add `connection_id` to the entity identity (or a surrogate entity PK with a unique key on org+connection+kind+source_id); add typed columns for the fields detectors actually filter on (status canonical enum, counterparty_id, product_id, category); add `finding_fingerprint` (detector + grouped counterparty + currency) so findings persist, trend, and resolve across runs instead of being superseded wholesale.
2. **Money correctness:** store amounts as integer minor units or Decimal-as-text with currency on every aggregate; make `compute_totals` group by currency and convert only with an explicit FX-rate table + as-of date, otherwise present per-currency totals. Unify on `money.py` Decimal everywhere.
3. **Run resilience:** wrap each detector in try/except → detector_status `error` with reason; always close the run row (`ok`/`partial`/`error`); move `run_find_money` to a background worker (start with a stdlib queue + worker thread/process, graduate to Celery/RQ) with run progress polling.
4. **Enforce billing & roles:** call `has_active_subscription()` (plus trial state) in a FastAPI dependency for `/run` and dashboard data; add `require_role(..., "admin")` to `/run`, checkout, and portal; fix `_upsert_subscription` org resolution order; don't overwrite subscription `created_at`.
5. **Secrets at rest:** envelope-encrypt `connections.config_json` secrets and uploaded CSV text (per-org data key, KMS or at minimum a key outside the DB); stop persisting full Stripe webhook payloads (keep IDs + typed fields). Resolve DNS and re-check the resolved IP (and each redirect hop) in the SSRF guard; require HTTPS for non-local connectors.

**P1 — make it a product businesses standardize on**
6. **Connector platform:** define a versioned connector SDK — `authorize()` (OAuth2 + refresh), `fetch(cursor) → (records, next_cursor)`, `webhooks()`, canonical status enums per provider. Ship QBO and Xero OAuth + incremental sync first, then Stripe (full object set incl. refunds/disputes/invoices, so reconciliation actually nets), HubSpot, Plaid. Keep CSV but accept file *uploads* (object storage / hashed blob), not pasted text in a config row.
7. **Real public API:** extract a service layer out of `web/app.py`; expose `/api/v1` REST (orgs, connections, runs, findings, results, reconciliation) with API-key + OAuth auth, OpenAPI docs, and outbound webhooks (`finding.created`, `result.verified`). The web UI becomes one client of that API.
8. **Use reconciliation outputs:** feed `economic_events.net/state` into duplicate-payment and cashflow detectors and dashboard totals (net, not gross); surface pending candidates as findings with an owner.
9. **Calibrate the engines:** persist per-detector, per-org thresholds/rates in a config table; compute realized recovery rates from `claimed_results` (verified ÷ at-stake) and show estimate-vs-realized per detector; version detector definitions so past runs remain reproducible.
10. **Graph: commit or cut** — either move attribution/root-cause queries into detectors and the UI (customer 360: invoices→payments→adjustments in one view, which reconciliation already half-builds), or drop the rebuild cost until a graph query is actually needed.

**P2 — scale & enterprise readiness**
11. **Storage path:** repository layer over SQL so SQLite → Postgres is a config change; add indexes for detector access patterns; partition/archive `source_records` (append-only evidence grows unboundedly); add org data export + deletion.
12. **Platform:** scheduled syncs/runs, email/Slack alerts on new high-value findings, finding assignment/comments/SLAs, exports/board reports, audit-log viewer, MFA + SSO/SAML, session management.
13. **Quality gates:** run the 104-test suite in CI on every change (plus a golden-file validation harness — `validation/` ground-truth CSVs already exist but are not wired as automated detector benchmarks); add per-detector precision checks against labeled fixtures before tuning thresholds.

**Bottom line:** The core loop (connect → normalize → detect with evidence → claim → verify) and the reconciliation engine are genuinely well-designed for a v1. The blockers to "every business wants this" are not more detectors — they are (a) real OAuth connectors with incremental sync, (b) currency/finding-identity correctness, (c) an enforced billing/entitlement layer, and (d) turning findings into actions. Fix P0, ship P1 items 6–8, and the existing detector set becomes commercially credible.

Copyright © 2026 Devin B. Royal. All Rights Reserved.
