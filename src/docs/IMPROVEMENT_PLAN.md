# FIND MY MONEY™ — Complete Analysis & Improvement Plan

Copyright © 2026 Devin B. Royal. All Rights Reserved.

Prepared 2026-11-19. Basis: every file in `/Volumes/INTELLECTUAL-PROPERTY/Find-Money`
(Find-money.md, 4 blueprint PDFs, One Pager, Complete Guide) and the full v1.1.1 app
in `Find-Money/find-my-money` (code, templates, tests, sales/, security/, validation/),
cross-checked against the live VM copy. Three detailed audits sit alongside this plan:
`vision-vs-built.md`, `code-audit.md`, `ux-product-audit.md`.

---

## 1. The verdict in one paragraph

You do not have a features problem. You have a **friction problem, a follow-through
problem, and a trust-copy problem** — on top of a genuinely good core. The core loop
(connect → press FIND MONEY → ranked, evidence-backed findings → claim → verify →
Verified Profit Created) is well designed, honest (detectors say "insufficient
evidence" instead of inventing numbers), and validated against a pre-written
ground-truth dataset with false-positive guards. Almost everything in the original
blueprint beyond that core — 24 microservices, Neo4j/Kafka, 7 AI agents, ML
predictions, enterprise connectors, an "AI Business Operating System" — should be
**cut permanently, not deferred**. The fastest path to "every business wants to try
it" is: make the first finding arrive in under 5 minutes, make every finding
actionable in one click, run automatically so money is found without anyone
remembering to press the button, and clean up every place the sales copy promises
something the product doesn't do.

## 2. What you actually have (verified, v1.1.1)

- One FastAPI + SQLite app, server-rendered, no-Docker start. ~4,750 lines of app
  code, 104 test functions, 120 tests passing on the VM copy.
- 15 detectors: 11 profit leaks (overdue invoices, failed payments, duplicate
  payments, vendor price creep, low-margin customers/products, unused SaaS,
  duplicate software, missed leads, abandoned quotes, churn risk), 2 opportunities
  (renewals ≤45 days, upsell), 2 transparent prediction heuristics (cashflow risk,
  revenue decline). Expected value = amount at stake × a fixed, stated recovery rate.
- A reconciliation engine (the strongest module): cross-source payment matching,
  human review for ambiguous matches, refunds/chargebacks netting, fail-closed.
- Results lifecycle: claim → verify with evidence → only verified money counts as
  Verified Profit Created. Hash-chained audit log. Solid security basics
  (PBKDF2, CSRF, RBAC, login throttling, SSRF guard).
- Connectors: **CSV paste and generic HTTP only.** QuickBooks/Stripe/HubSpot are
  payload-shape mappers — there is no live OAuth anywhere.
- Billing: Stripe checkout/portal/webhook exist, but **nothing enforces a
  subscription** — the product is effectively free to anyone who registers.
- Commercial reality: $0 revenue, 0 customers, $197/mo pilot price on the live
  homepage, outreach waves sent with no replies yet.

## 3. The one promise to keep (and put everywhere)

> **Connect your books, press FIND MONEY, and get a short ranked list of specific
> dollars you are losing — each one proven by the exact records behind it, with an
> honest expected value — and only count it when the recovery is verified.**

Drop "AI Business Operating System" as the headline. A business owner doesn't want
another operating system; they want the $14,500 a customer owes them. Sell the
finding, not the platform.

## 4. Make it SIMPLER — the 5-minute first finding

Today the path is ~10 steps across 3 apps (register → read a long guide → export
CSVs elsewhere → paste up to 10 files into textareas, choosing among 10 record
kinds → different page → pick org + source → run → act offline → claim → verify on
another page). Fixes, in order:

1. **3-step wizard with a progress bar:** 1) Add your first file → 2) Check it
   looks right → 3) Find money. Team, Billing, Reconciliation and extra orgs stay
   hidden until after the first run.
2. **Real file upload (drag-and-drop), not paste-a-textarea.** Auto-detect the
   record kind, show a column-mapping preview ("Amount ✓, Due date ✓ — 214
   invoices, Jan 2024–Dec 2025. Look right?"), plain fix-it errors, downloadable
   templates per accounting app. Paste stays as an advanced fallback.
3. **Invoices first.** Start with one file type. After the first run, unlock cards:
   "Add payments to catch duplicates · Add subscriptions to find wasted software."
4. **Run ALL connections by default.** Remove the dashboard "Accounting source"
   picker that silently runs only one connection and produces confusing
   "insufficient evidence" results.
5. **Sample-data demo inside the product** ("See it work with example numbers"),
   and make the landing page's "Try the demo" go there — today it dead-ends at a
   bare login page.
6. **Drop the hand-typed 3-letter base-currency field at signup** (dropdown or
   infer from data). Rename in owner language: Connections → *Your data*,
   Record claimed result → *"I did this"*, Verify → *"Money received ✓"*,
   Results → *Money recovered*.
7. **Three tiles, not six:** Found (estimated) · In progress · Actually recovered.
8. **Human evidence by default:** a table (customer, invoice #, due date, amount,
   days overdue) — raw JSON moves behind a "Technical details" toggle.
9. **Shorten the Guide** to a 1-page checklist embedded at each step ("How do I
   export from QuickBooks?" inside the upload step). Keep the PDF as reference.

## 5. Make it BETTER — from findings to recovered money

A finding the owner can't act on is a report, not a result. This is the biggest
commercial gap: today every finding ends in advice and the user acts offline.

1. **"Your top 3" first-value screen** after the first run: total found in plain
   words, easiest win first, one primary button per finding.
2. **Do-it-now helpers on every top finding:** a pre-written payment-reminder email
   filled from the evidence (copy/send), a subscription-cancellation checklist, a
   vendor credit-request draft, a call script. This one change converts insight
   into recovered cash — and into testimonials.
3. **Finding workflow:** owner, due date, snooze, "still present / resolved /
   worsening" across runs. Today every run deletes the identity of prior findings
   (all open findings are superseded), so no trend or follow-up is possible.
4. **Use the reconciliation engine's output:** feed its net (after refunds/
   chargebacks) figures into the duplicate-payment and cashflow detectors and the
   dashboard totals. Today it's a parallel ledger nobody's totals consume.
5. **Calibrate the detectors with real outcomes:** verified ÷ at-stake per detector
   gives a *realized* recovery rate per business. Show "we estimated $7,975,
   you recovered $8,200" — that honesty loop is a moat no generic AI dashboard has.
6. **Scheduled automatic runs + alerts:** weekly auto-run, email/Slack alert on a
   new high-value finding ("We found $3,240 while you weren't looking"). This is
   what makes it a subscription instead of a one-time report.
7. **Move Reconciliation out of the main nav** into an "Accountant tools" area;
   hide it until a user has 2+ payment sources.

## 6. Make it FUTURE-PROOF — without over-building

Keep the monolith. Future-proofing here means clean seams, not more services.

**P0 — fix before selling broadly (correctness & safety):**
- Versioned DB migrations; add connection to the entity key (same record from two
  sources currently overwrites itself — breaks the reconciliation use case);
  finding fingerprints so findings persist across runs.
- Money correctness: Decimal/integer minor units everywhere; **totals currently
  sum different currencies with no FX and label the sum as base currency** — group
  by currency or convert with a stated rate/date.
- Per-detector error isolation + background runs (one detector crash currently
  kills the whole run and leaves it stuck "running"; runs execute synchronously
  in the web request).
- Enforce billing and roles: gate `/run` on an active subscription/trial; admin
  role required for run/billing actions (currently any member can trigger them);
  fix the subscription-webhook bug that silently drops events without org metadata.
- Encrypt connector secrets and uploaded CSVs at rest (today: plaintext in the DB);
  fix the SSRF guard to check resolved DNS IPs and redirect hops; HTTPS-only connectors.

**P1 — the product businesses standardize on:**
- **Connector platform:** a small versioned connector SDK (OAuth authorize →
  incremental fetch with cursor → webhooks, canonical status mapping). Ship
  **QuickBooks Online and Xero OAuth first**, then Stripe with the full object set
  (refunds/disputes included, so reconciliation can actually net), then HubSpot,
  then Plaid bank feeds. CSV upload remains the free on-ramp.
- **Public API:** extract a service layer out of the 1,286-line `web/app.py`;
  expose `/api/v1` + outbound webhooks (`finding.created`, `result.verified`).
  Bookkeepers and tools integrate; the web UI becomes one client.
- Per-org detector settings (thresholds, on/off) stored in config, detector
  definitions versioned so past runs stay reproducible.
- Wire the existing `validation/` ground truth into CI as a golden detector
  benchmark — precision is your sales claim, so measure it on every change.

**P2 — scale, only when customers demand it:**
- Postgres via a repository layer (SQLite stays the default), scheduled syncs,
  exports/board reports, audit-log viewer, org data export + deletion, MFA/SSO.

**Cut permanently:** microservices/Neo4j/Kafka/Kubernetes, the 7-agent framing,
"continuously learning" ML claims, autonomous execution (auto-pricing,
auto-campaigns), expansion/strategy advice with no evidence behind it, Phase-3
enterprise connectors (NetSuite/SAP/Oracle) and SOC 2 positioning for a buyer
you are not pursuing. Also decide the Money Graph's fate: either use it for a
customer-360 view or stop rebuilding it every run — detectors don't use it today.

## 7. Make EVERY business want to TRY it — the offer

Trying must be free, fast, and riskless; paying must be obviously worth it.

1. **Free first scan, no card:** "Upload one invoices file — see what you're
   losing in 5 minutes." The scan is the marketing. (Requires the §4 wizard +
   upload; the current paste flow cannot carry a free-trial promise.)
2. **A guarantee you can actually honour, written the same way everywhere:**
   e.g. "If your first run doesn't show at least $197 in actionable findings,
   the pilot month is free" — then put the remedy in the Pilot Agreement and
   Terms. Today that line exists in pitches with no remedy behind it.
3. **Fix the packaging contradictions (decide once, align everywhere):**
   - Trial: length or none — currently "free trial" with no length and no paywall.
   - After the 90-day pilot: a named standard price or "pilot access ends" —
     currently two different stories.
   - **Bookkeeper plan:** the bookkeeping pitch promises unlimited client orgs at
     the same $197 while the landing/billing say one org, and the Pilot Agreement
     §4.4 *forbids* the resale the pitch encourages ($500–$1,500/client or
     10–20% of recoveries). This channel is your best distribution — one firm =
     15–50 clients — so make it a real, priced, contract-supported plan.
   - Cancellation path and a Billing section in the in-app Terms (currently absent).
4. **Trust clean-up (copy-only, do this week):**
   - Remove the published placeholder testimonial section until a real quote exists.
   - Label every synthetic example "**Example — sample data**" in the headline;
     fix the SMB pitch table whose rows don't sum to its $145,122 total; use one
     precision figure (92% vs 92.3% currently disagree).
   - One accurate security/data page, matched across Privacy, FAQ, README and
     pitches: data *is* stored (not "session-only"), records are kept verbatim,
     Stripe and the email provider are named as third parties, and only claim
     encryption that is actually implemented. (The "encrypted database" claim is
     currently unsupported by the code — do not use it externally until §6 P0 lands.)
   - Reconcile the export/deletion promises: the Pilot Agreement promises
     post-termination export, but the app has no export feature. Build the export
     (it's also a P2 item) or remove the promise.
5. **Lead with the channel, not the crowd:** "every business" is reached through
   bookkeepers and fractional CFOs (already your Wave 1–3 outreach lists) running
   a free scan *for* their clients. One scan that finds real money in a client's
   books sells both the firm and the client.

## 8. Roadmap — sequenced, no new builds beyond this list

**Week 1 — Trust & truth (copy/config only, no features):**
§7.4 clean-up, §7.3 decisions written into landing/billing/pitches/agreement/Terms,
hide testimonial placeholder, fix demo dead-end (point to sample data or remove).

**Weeks 2–3 — Simplicity sprint:**
3-step wizard, drag-and-drop upload with auto kind-detection + column preview,
invoices-first flow, run-all-connections default, human evidence tables,
3 tiles, plain-language renames, "Your top 3" screen with reminder-email helper.

**Weeks 4–5 — Correctness & billing (P0):**
Migrations + entity/finding identity, per-currency totals, per-detector error
isolation + background runs, subscription/role enforcement, secrets encryption,
SSRF fix.

**Weeks 6–9 — The unlock (P1):**
QuickBooks Online OAuth + incremental sync, then Xero; scheduled weekly runs +
new-finding alerts; reconciliation net feeding totals; realized-rate calibration
display; data export.

**Then:** Stripe full-object sync, HubSpot, bookkeeper multi-client plan launch,
/api/v1 + webhooks. Postgres/SSO only on a paying customer's demand.

## 9. What success looks like

- Signup → first finding in **< 5 minutes, one file, no guide required**.
- First run shows **≥ $197 in actionable findings** for a typical services SMB —
  or the product says honestly that it didn't, and why.
- **Verified Profit Created per customer** becomes the headline metric, the
  testimonial source, and the renewal argument — replacing estimates in marketing
  with recovered, verified dollars.
- One bookkeeper running it across their client base is worth more than 20
  owner-by-owner sales. Build and price for that.

Copyright © 2026 Devin B. Royal. All Rights Reserved.
