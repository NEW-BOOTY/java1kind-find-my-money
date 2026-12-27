# FIND MY MONEY™ — Vision vs. Built (v1.1.1)

Copyright © 2026 Devin B. Royal. All Rights Reserved.

**Sources read:** Bridge copy of `Find-money.md` (the MY-PROJECT™ master
vision, /Volumes/INTELLECTUAL-PROPERTY/Find-Money/Find-money.md, read live
via bridge_api.py `/files/read`); local v1.1.1 copy at
`~/workspace/find-my-money-live/src/` — `README.md`, `BUILD_SPEC.md`,
`CHANGELOG.md`, `app/__init__.py` (__version__ = "1.1.1"),
`app/engine/detectors.py`, `app/connectors/mappers.py`,
`sales/acquisition_strategy.md`, `validation/ground_truth.json`.
No app code was edited.

## 1. Original vision / blueprint promises

From `Find-money.md`:

- "World's first AI Business Operating System" — not analytics, dashboards
  or reporting: **DISCOVER PROFIT**. One primary action: **[FIND MONEY]**.
  Data → Insights → Dollars → Actions. North-star KPI: **Verified Profit Created**.
- Polyglot microservice estate (24 named services): Next.js/TypeScript/
  Tailwind front end, FastAPI, Go connector layer, Rust high-performance
  services, PyTorch/scikit-learn ML, PostgreSQL + Neo4j + Redis + Kafka +
  Elasticsearch, Azure + Kubernetes, Prometheus/Grafana, GitHub Actions.
- Auth: OAuth2, SSO (Microsoft Entra ID, Google, Okta), RBAC, MFA,
  "enterprise security"; multi-tenant Tenant→Company→Department→User.
- Universal connector framework with OAuth/token/sync/scheduling/retry/
  webhooks/audit per connector — MVP: QuickBooks, Stripe, Microsoft 365,
  HubSpot; Phase 2: Salesforce, Shopify, Slack, Google Workspace, ADP;
  Phase 3: NetSuite, SAP, Oracle, custom ERP.
- Universal data model (17 object types) projected into a **Neo4j Money
  Graph** supporting revenue/profit attribution, causal and root-cause
  analysis, and recommendation generation.
- Four engines: Profit Leak (16 leak types incl. payroll waste, bottlenecks,
  approval delays, low productivity, manual processes), Opportunity
  (incl. market/geographic/product expansion, strategic investments),
  Prediction (revenue, cashflow, churn, burnout, inventory, market risk —
  "continuously learning"), and an Executive Agent collapsing everything
  to a Top Five Actions ranked by impact × confidence × ease × time-to-value.
- Seven collaborating AI agents (Finance, Operations, Growth, Marketing,
  Sales, Risk, Executive); a future Automation Layer that *executes*
  recommendations (send follow-ups, adjust pricing, disable licences,
  launch campaigns, request vendor renegotiation).
- SOC 2 / ISO 27001 architecture, encryption at rest/in transit, threat
  detection; full PRD/TRD/OpenAPI/Terraform/K8s/test/documentation suite.

## 2. What v1.1.1 actually built

Deliberately the opposite architecture, per BUILD_SPEC's own "deployment
decision": **one deployable Python app** — FastAPI + SQLite (stdlib),
server-rendered UI, no-Docker `start.sh`/`start.bat` first-class, Docker
optional. It implements the *functional* scope of PRD Phases 1–4 as modules:

- **Pipeline (real):** Connect → normalize (verbatim source records,
  content-hash dedupe, financial_period + normalization_version) → Money
  Graph as a *relational* graph layer (PAYS, SUPPLIES, GENERATES, COSTS,
  CONVERTS_TO) → FIND MONEY orchestrator → rank → Top Five Actions.
- **Detectors (real, heuristic, transparent):** 11 profit-leak detectors
  in `detectors.py` — overdue_invoices (recovery 0.55), failed_payments
  (0.45), duplicate_payments (0.90), vendor_price_creep (0.60),
  unused_saas (0.80), duplicate_software (0.70), low_margin_customers /
  low_margin_products (0.35), missed_leads (0.20), abandoned_quotes (0.30),
  churn_risk_customers (0.40) — plus Opportunity (renewals within 45 days,
  upsell/cross-sell) and Prediction *heuristics* (cashflow_risk,
  revenue_decline) that carry their measured inputs. A detector with no
  inputs reports "insufficient evidence" — it never invents a finding.
  Expected value = amount at stake × per-detector recovery assumption,
  labelled an estimate, not a guarantee.
- **Results lifecycle (real, and it closes the original app's stated gap):**
  Finding → claim a result → verify with an evidence note → only verified
  amounts count toward **Verified Profit Created**. Hash-chained audit log
  with a `verify-audit` CLI.
- **v1.1.0 addition (CHANGELOG, 2026-11-08):** a reconciliation engine —
  cross-source payment identity, refunds/chargebacks/reversals reducing
  net cash, cross-source matches queued for *human* review (never
  auto-merged), append-only revisions — plus a Decimal/currency-aware
  money module and a `/reconciliation` UI.
- **Connectors (partial):** working CSV import and authenticated HTTP/JSON
  pull only. QuickBooks/Stripe/HubSpot exist only as *payload-shape
  mappers* (`mappers.py`); README/BUILD_SPEC are explicit that live
  third-party OAuth needs the operator's own provider app credentials and
  that nothing in the UI simulates a connection.
- **Security/tenancy (real but SMB-scale):** PBKDF2 passwords, server-side
  sessions + CSRF on mutations, per-org isolation, owner/admin/member
  RBAC, multi-org tenancy. No SSO, no MFA.
- **Validation discipline (real, a genuine asset):** `ground_truth.json`
  is an independently pre-written manifest for a synthetic 12-month US
  agency (Apex Digital LLC, 2025) — 15 expected findings with exact
  amounts (e.g. Stonehaven Media overdue $14,500 → $7,975 expected;
  Harbor Digital renewal $36,000 → $18,000), 4 explicit *NOT-expected*
  false-positive guards (different-vendor same-amount payments, a paid
  invoice, cross-currency pairs, a flat recurring expense), and 3
  reconciliation cases (full/partial refund, chargeback → net $0/$2,400/$0).
- **Go-to-market (in `sales/`):** not "all businesses" — 3 pilot customers
  in 60 days at $197/mo ($591 MRR), priority order bookkeeping firms
  (15–50 clients, multi-client leverage) → fractional CFOs → $500K–$5M
  service/agency SMBs. Core pitch: "$10,000–$100,000 in recoverable value
  sitting undetected," with an explicit no-fabricated-case-studies,
  no-promised-results rule.

## 3. Gaps — vision promised, not built

| Area | Vision | v1.1.1 reality |
|---|---|---|
| Stack | 24 microservices, Neo4j/Kafka/Redis/ES, Azure/K8s, Go/Rust/ML | Single FastAPI + SQLite monolith |
| Connectors | Live OAuth for 4 MVP + 9 later systems | CSV + generic HTTP only; provider *mappers*, no live OAuth |
| Money Graph | Neo4j causal / root-cause analysis | Relational traversal for attribution + detector evidence |
| Prediction | Continuously learning ML (PyTorch) | Two transparent heuristics, no learning |
| AI agents | 7 collaborating agents | No agents; ROI scoring + a "Top Five" distillation labelled Executive Agent |
| Automation | System executes recommendations (Phase 5) | Out of scope — user still chases the invoice / cancels the SaaS themselves |
| Leak coverage | + payroll waste, bottlenecks, approval delays, productivity, manual processes | Not implemented (no source data for them in CSV/HTTP model) |
| Opportunity coverage | + market/geographic/product expansion, strategic investments | Only renewals + upsell/cross-sell |
| Enterprise auth/compliance | SSO/MFA, SOC 2 / ISO 27001 architecture | Password sessions, RBAC; no SSO/MFA, no certification claim supported |
| Continuity | Continuously learning / always-on platform | Manual, user-triggered runs; no scheduled sync/run in the spec |

The commercially material gaps are only three: **(a) no live
QuickBooks/Xero OAuth** — CSV export is the adoption friction the vision
was designed to remove; **(b) no execution help** — findings stop at
advice, so value depends entirely on the customer acting; **(c) no
scheduled/continuous runs** — "press the button" only works if someone
remembers to press it.

## 4. Over-scope ideas that should be cut (not deferred — cut)

- The entire polyglot microservice estate, Neo4j, Kafka, Redis,
  Elasticsearch, Kubernetes/Azure, Go and Rust services. The monolith
  already delivers the full user-visible promise; this stack adds cost
  and failure modes with zero customer-visible benefit at SMB scale.
- Phase 3 enterprise connectors (NetSuite, SAP, Oracle, custom ERP) and
  the enterprise tenant hierarchy (Department level, Entra/Okta SSO,
  SOC 2 positioning) — they target a buyer the sales strategy does not
  pursue and would drag the product into enterprise sales cycles.
- The seven-agent framing, "continuously learning" ML prediction
  (burnout, inventory, market risk), and the Automation Layer's
  autonomous execution (auto-pricing, auto-campaigns, auto-licence
  disabling). Unverifiable, liability-bearing, and they undermine the
  product's one trust asset: every number is evidence-backed.
- Expansion-type opportunities (market/geographic/strategic investment
  advice) — generic consulting output with no source-record evidence
  behind it, unlike every shipped detector.
- "AI Business Operating System" as the headline category. It promises
  a platform replacement; the built product is a focused finder.

## 5. Strongest core promise worth keeping

> **Connect your books, press FIND MONEY, and get a short ranked list of
> specific dollars you are losing — each one proven by the exact source
> records behind it, with an honest expected value — and only count it
> when the recovery is verified.**

That is: (1) the **single-button, single-screen** experience from the
vision, intact in the build; (2) **evidence-or-it-didn't-happen**
findings, including the "insufficient evidence" refusal and the
ground-truth false-positive guards — the differentiator against generic
AI/dashboard advice; (3) **Verified Profit Created** as the KPI, which
turns estimates into a provable track record and is the natural basis
for a case study, a testimonial, and value-based pricing; and (4) the
**multi-client leverage** already in the sales strategy — one bookkeeper
or fractional CFO running it across 15–50 clients is a far stronger
distribution and retention story than selling owner-by-owner. Everything
worth building next (live QuickBooks/Xero OAuth, scheduled runs, a
one-click "act on this finding" assist) should be judged by whether it
removes friction from that one promise.
