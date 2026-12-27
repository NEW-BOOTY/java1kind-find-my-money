# FIND MY MONEY™

**Find where your business is leaving money on the table.**

FIND MY MONEY™ (JAVA1KIND™) finds the money a business is losing: connect
the books, press **FIND MONEY**, and get a short, ranked list of specific
dollars you're losing — overdue invoices, duplicate payments, wasted
software, price creep — each one proven by the exact records behind it,
with an honest expected value. Results you act on are claimed, verified
against evidence, and counted in the North Star metric:
**Verified Profit Created**.

New in v1.2.0 (commercial release): drag-and-drop file upload with
automatic record-kind detection, one-click sample data, human-readable
evidence with a ready-to-send payment reminder, per-currency totals
(currencies are never mixed), findings that keep their identity across
runs, encrypted connector credentials at rest, a 14-day free trial with
subscription enforcement, and one-click data export. See CHANGELOG.md.

Copyright © Devin B. Royal. All Rights Reserved.

---

## Quick start (no Docker — the primary path)

Requirements: Python 3.11+.

```bash
./start.sh            # macOS/Linux  (creates .venv, installs deps, serves on :3000)
start.bat             # Windows
```

Open http://127.0.0.1:3000 — the first visit walks you through owner-account
setup and your first organization.

### Try the demo scenario

```bash
.venv/bin/python -m app.cli seed-demo     # demo owner + fixture organization + a full run
.venv/bin/python -m app.cli verify-audit  # check the hash-chained audit log
```

Demo login: `demo@java1kind.local` / `demo-password-123` (change or delete
this account before any real deployment). The seeded organization reproduces
the reference scenario: an overdue NOK 123.45 invoice producing a NOK 67.90
expected recovery, plus failed/duplicate payments, vendor price creep,
unused and duplicate SaaS, stale leads, an abandoned quote, a low-margin
customer, churn risk, and a renewal.

## Docker (optional alternative — never required)

```bash
docker compose up --build    # serves on :3000, data in the fmm-data volume
```

## How it works

1. **Connect** — add sources under *Your data*: upload CSV exports (invoices,
   payments, expenses, subscriptions, leads, opportunities, contracts,
   products) or HTTP/JSON ledgers. Provider systems (QuickBooks, Stripe,
   HubSpot, Microsoft 365, Xero) ride the same HTTP transport, and built-in
   mappers translate their payload shapes into the universal model.
2. **Normalize** — every record is stored verbatim as a source record
   (content-hash deduplicated, with financial period and normalization
   version) and projected into universal entities: Customer, Vendor,
   Invoice, Payment, Expense, Product, Subscription, Lead, Opportunity,
   Contract.
3. **Money Graph** — entities are linked into a relationship graph
   (PAYS, SUPPLIES, GENERATES, COSTS, CONVERTS_TO) used for revenue
   attribution and detector evidence.
4. **FIND MONEY** — the orchestrator refreshes connections, normalizes,
   rebuilds the graph, and runs three engines:
   - *Profit Leak Engine* — overdue invoices, failed payments, duplicate
     payments, vendor price creep, low-margin customers, low-margin
     products, unused SaaS, duplicate software, missed leads, abandoned
     quotes, churn-risk customers.
   - *Opportunity Engine* — renewals due, upsell/cross-sell gaps.
   - *Prediction Engine* — cashflow risk and revenue-decline heuristics
     (transparent models; every prediction carries its measured inputs).
   A detector whose inputs are absent reports **insufficient evidence** with
   the reason — it never invents findings.
5. **Rank & recommend** — the ROI Engine scores findings (expected value ×
   confidence ÷ effort) and the Executive Agent distills the Top Five
   Actions. Every recommendation shows its evidence: the exact source
   records behind it.
6. **Claim → verify → profit** — record a claimed result on a finding, then
   verify it on the *Results* page with an evidence note. Only verified
   amounts count toward **Verified Profit Created**. Every step lands in a
   hash-chained audit log.

Expected value = amount at stake × a per-detector recovery assumption
(overdue invoices 55%, duplicate payments 90%, unused SaaS 80%, …). These
are starting estimates, not guarantees — the footer on the dashboard says
so, and the verification workflow is what turns estimates into profit.

## Configuration

Environment variables (see `.env.example`): `FMM_HOST`, `FMM_PORT` (3000),
`FMM_DATA_DIR`, `FMM_DB_PATH`, `FMM_SECRET_KEY` (auto-generated and stored
under the data dir when unset), `FMM_SESSION_TTL_HOURS`.

Data lives in one SQLite database (default `data/find_my_money.db`).
Back it up by copying that file. Multi-tenant by design: one deployment
serves many owner accounts, each with organizations and role-based
memberships (owner/admin/member).

## Security

PBKDF2-hashed passwords, server-side sessions with CSRF tokens on every
mutation, per-organization data isolation enforced by role checks,
hash-chained tamper-evident audit log, connector tokens stored only in the
server-side connection configuration, no outbound calls except to the
connector endpoints you configure. Read-only by design toward source
systems: FIND MY MONEY never writes back to a connected ledger.

## Architecture (blueprint mapping)

The master blueprints describe a polyglot microservice estate as the
long-term vision. This deployable v1.0 implements the full functional scope
of PRD Phases 1–4 as one coherent Python application:

| Blueprint layer | Here |
|---|---|
| Presentation (Next.js) | Server-rendered UI (`app/web`), single primary screen per PRD §2 |
| API gateway / auth service | FastAPI app, sessions, RBAC (`app/web/app.py`, `app/security.py`) |
| Connector platform | `app/connectors` — framework, CSV + HTTP transports, provider mappers |
| Normalization service | `app/normalize.py` — universal model, content-hash evidence store |
| Money Graph (Neo4j) | `app/graph.py` — relational graph layer with traversal queries |
| Profit Leak / Opportunity / Prediction engines | `app/engine/detectors.py`, `opportunities.py`, `predictions.py` |
| ROI Engine + Executive Agent | `app/engine/roi.py` |
| Orchestrator | `app/engine/orchestrator.py` — the FIND MONEY pipeline |
| Audit service | Hash-chained `audit_log` (`app/db.py`), `verify-audit` CLI |
| Billing / autonomous execution | Roadmap (PRD Phase 5); recommendations carry the data an automation layer needs |

Live third-party OAuth connections (e.g. a production QuickBooks app)
require the operator's own provider app credentials; configure the
provider's API endpoint as an HTTP connection and the built-in mapper
handles its payload shape. Nothing in the UI simulates a connection:
a source either syncs real data or shows its real error.

## Development

```bash
.venv/bin/python -m pytest tests/ -q     # 18 tests: money math, connectors,
                                         # mappers, normalization, detectors,
                                         # orchestrator, results lifecycle, web
```

Project layout: `app/` (config, db, security, connectors, normalize, graph,
engine, results, web, cli), `fixtures/` (demo + test CSVs), `tests/`,
`BUILD_SPEC.md` (the specification this build implements).

## License

Proprietary. Copyright © Devin B. Royal. All Rights Reserved.
See `LICENSE`.
