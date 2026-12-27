# FIND MY MONEY™ — Build Specification (v1.0 implementation)

Copyright © Devin B. Royal. All Rights Reserved.

## Sources of truth
1. `Find-money.md` (MY-PROJECT™ master vision) — mission, engines, FIND MONEY flow, KPI.
2. Master Blueprint PRD/TRD — product requirements, tenant model, MVP roadmap (Phases 1–5).
3. FIND MONEY Engine Specification — orchestrator pipeline, engines, North Star metric.
4. Full Technical Architecture Blueprint — layers, screens, repository strategy, "Build First".
5. Business Blueprint — business model, FIND MONEY workflow (Connect → Analyze → Detect → Rank → Recommend).
6. Owner screenshot of the running on-drive app (2026-10-21) — ground truth for existing UI,
   data shapes (source-record JSON, content_hash, normalization_version, financial_period),
   detector names, expected-value model, and the missing evidence-verification workflow.

## Product in one line
Connect a business's financial/accounting data → normalize into a universal model and Money
Graph → press FIND MONEY → get ranked, evidence-backed profit findings and recommendations →
record claimed results → verify them with evidence → Verified Profit Created (the KPI).

## Implementation architecture (deployment decision)
- ONE deployable Python application: FastAPI + SQLite (stdlib), server-rendered UI that
  faithfully reproduces the existing app's dashboard design. No-Docker start path is
  first-class (`start.sh` / `start.bat`); Docker is an optional alternative only.
- The blueprint's polyglot microservice estate is the long-term vision; the functional scope
  of PRD Phases 1–4 is implemented here as modules (connector framework, normalization,
  Money Graph as a relational graph layer with traversal queries, profit-leak engine,
  opportunity engine, prediction engine, ROI engine + executive summary). Phase 5
  (autonomous execution of actions) is intentionally out of scope per the blueprint roadmap;
  recommendations carry the data an automation layer would need.
- Live third-party OAuth (QuickBooks/Stripe/HubSpot/M365) requires the operator's own app
  credentials; the connector framework, payload mappers for those providers' record shapes,
  sync/retry/scheduling and audit are implemented and tested against fixtures. Working
  connectors shipped: CSV import and authenticated HTTP/JSON ledger pull. Nothing is
  simulated in the UI: a connector either syncs real data or reports its real error.

## Domain model (universal objects)
Tenant(owner account) → Organization(company) → Connections → SourceRecords (raw, hashed,
deduplicated) → normalized entities: Customer, Vendor, Invoice, Payment, Expense,
Product, Subscription, Lead, Opportunity(quote/deal), Contract, Employee(expense payroll rows).
Money Graph: nodes (company, customer, vendor, product, invoice, …) and edges
(PAYS, SUPPLIES, GENERATES, COSTS, BELONGS_TO, CONVERTS_TO, CAUSED_BY, …) built per run;
queries support revenue attribution and root-cause chains.

## FIND MONEY run (orchestrator, mirrors Engine Spec pipeline)
1. Refresh connections (sync; per-source status ok/error recorded on the run).
2. Normalize new/changed source records (content-hash dedupe; unchanged records skipped).
3. Rebuild Money Graph for the organization.
4. Run detectors → findings (each: category, amount at stake, recovery assumption,
   expected value, confidence, effort 1–3, days-to-value, evidence = source records).
   A detector whose required inputs are absent reports "insufficient evidence" with the
   reason — designed behavior, reproduced from the existing app.
5. ROI engine scores and ranks; Executive Agent produces the Top Five Actions + summary.
6. Persist run, findings, recommendations; dashboard totals update.

## Detectors (profit-leak engine)
- overdue_invoices        (revenue_recovery, recovery 0.55 — verified against live app math)
- failed_payments         (revenue_recovery, 0.45)
- duplicate_payments      (cost_savings, 0.90)
- vendor_price_creep      (cost_savings, 0.60)
- unused_saas             (cost_savings, 0.80)
- duplicate_software      (cost_savings, 0.70)
- low_margin_customers    (pricing, 0.35)
- low_margin_products     (pricing, 0.35)
- missed_leads            (revenue_recovery, 0.20)
- abandoned_quotes        (revenue_recovery, 0.30)
- churn_risk_customers    (pricing/retention, 0.40) [prediction-assisted]

## Opportunity + prediction engines
- upsell_cross_sell: customers with repeat purchases in one category and none in an
  adjacent stocked category → expected revenue from catalog averages.
- renewals: contracts/subscriptions expiring within 45 days → at-risk renewable value.
- cashflow_risk (prediction): overdue concentration + declining collections trend.
- revenue_decline (prediction): period-over-period invoiced revenue trend.

## Results lifecycle (completes the gap named in the current app's footer)
Finding → Record claimed result (amount + note) → status *unverified* →
Evidence verification (owner/admin attaches/confirms evidence) → *verified* → counts into
**Verified Profit Created**. Rejection path with reason. Full audit trail (hash-chained).

## Dashboard (single primary screen, per PRD §2 and the screenshot)
Header (product, owner, Connections, Sign out) · tagline · Organization selector ·
Accounting source selector · FIND MONEY button · Last run line · six tiles
(Money Found expected / Revenue Recovery / Cost Savings / Pricing Opportunities /
Claimed results unverified / Verified Profit Created) · detector status lines ·
accounting source record viewer · Top recommendations (evidence expand/collapse,
record claimed result, dismiss, inspect) · methodology footer (estimates, not guarantees).

## Security
PBKDF2 password hashing, signed session cookies, CSRF tokens on mutations, RBAC
(owner/admin/member), per-tenant data isolation, hash-chained audit log, secrets only via
environment, secure defaults, no external calls except configured connector endpoints.

## Acceptance criteria
- Fresh clone → `./start.sh` → owner setup → seeded demo org reproduces the screenshot
  scenario (overdue invoice NOK 123.45 → expected NOK 67.90) and every detector either
  produces evidence-backed findings or an accurate insufficient-evidence line.
- Full lifecycle works: sync → run → findings → claim → verify → Verified Profit > 0.
- pytest suite green; README documents deploy (no-Docker + Docker), config, and operations.
