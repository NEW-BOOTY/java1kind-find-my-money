# FIND MY MONEY™ — UX / Product Audit

Scope (read only, no code changed): `app/web/app.py` (all routes), every template in
`app/web/templates/`, `README.md`, and sales/ `onboarding_guide.md`, `demo_script.md`,
`landing_page_content.md`, `one_pager.md`, `smb_pitch.md`, `bookkeeping_pitch.md`,
`pilot_agreement.md`, `feedback_questionnaire.md` (plus `landing.html` / `billing.html`,
which carry the live pricing copy). Prices below are only what those files state.

## 1. Current user journey, step by step

1. **Landing (`/`, `landing.html`)** — Hero "Find where your business is leaving money
   on the table", problem cards, "Three steps. Under 15 minutes", 15 detectors,
   validation stats, pricing card, FAQ. CTAs: "Start free trial" / "Start finding
   money →" → `/register`; "Try the demo" → `/login` (see §4 — no demo login is given there).
2. **Register (`/register`)** — Name, work email, password (min 10 chars), company /
   organization name, and **base currency as a free-text 3-letter field** (default USD).
   Creates user + organization + owner membership, logs in. (`/setup` is a near-duplicate
   first-run variant that only works when zero users exist.)
3. **Dashboard, empty (`/dashboard`)** — Six tiles all showing 0, "No open
   recommendations", plus — only if there are no connections — a "New here? Start with
   the guide" banner. No checklist, no progress state.
4. **Guide (`/guide`, ~238 lines, or PDF)** — 5 steps, per-system export instructions,
   detector tables, claim/verify explanation, FAQ. This is where almost all plain-English
   explanation lives; it is a long document to read *before* getting any value.
5. **Export outside the product** — User leaves, finds Reports → Export CSV in
   QuickBooks / Xero / FreshBooks / Wave, saves a file per record type.
6. **Connections (`/connections`)** — For each file: type a source name, pick a
   **"Record kind" from 10 options** (invoice, payment, expense, customer, vendor,
   product, subscription, lead, opportunity, contract), open the CSV in a text editor,
   Select-All / Copy, **paste the raw CSV into a textarea**, "Add CSV source".
   New source shows status `never` (synced). Repeat per record type.
   A second card, "Add an HTTP / provider source", asks for URL, system
   (http/quickbooks/stripe/hubspot/m365/xero), optional entity, **"Records path"
   (e.g. `data.items`), bearer token and API key — both as plain text inputs**.
7. **Run (`POST /run` from the dashboard)** — First pick Organization and "Accounting
   source" from two auto-submitting dropdowns; the FIND MONEY form posts a *single*
   `connection` id (the selected one). Synchronous — no progress indicator — then a
   flash: "Run complete: expected [currency] X across findings."
8. **Findings (same dashboard)** — Six tiles (Money Found (expected), Revenue Recovery,
   Cost Savings, Pricing Opportunities, Claimed results (unverified), Verified Profit
   Created), a duplicate totals sentence under the tiles, "insufficient evidence"
   detector notes, optional Executive summary card, then "Top recommendations":
   title + expected value, description, chips (At stake / Evidence confidence /
   Effort n/3 / ~days to value), **"Show evidence" = raw pretty-printed JSON**, with
   "Inspect" links that open another raw-JSON source-record view.
9. **Act — offline.** The product gives no draft email, export, or hand-off; the user
   calls/emails/cancels in the real world themselves.
10. **Claim (dashboard, per finding)** — Inline form prefilled with the expected amount
    + a "What was done?" note → "Record claimed result" (unverified).
11. **Verify (`/results`)** — Claimed results table; an **admin** must enter a free-text
    "Evidence (required)" note and Verify, or a reason and Reject. Only then does the
    amount count toward Verified Profit Created.
12. **Side paths** — Reconciliation (`/reconciliation`: cross-source payment-match
    candidates, approve/reject with a reason of ≥12 chars; "Economic events" and
    "Recent revisions (append-only)" tables with truncated IDs), Team (invite by email,
    member/admin roles), Account (profile / password / delete account), Billing
    (`/billing`: Stripe checkout/portal if configured, otherwise "email
    hello@java1kind.xyz — we'll send a Stripe payment link"). **Nothing in the routes
    gates Dashboard/Run/Connections on a subscription** — Billing is a separate,
    optional-feeling page.

## 2. Where it is confusing / complex

- **Two-step value, ten-step path.** The promise is "connect, press one button"; the
  reality is register → read a long guide → export in another app → paste up to 10
  separate CSVs → return to a different page → select org + source → run → act offline
  → claim → wait → verify on a third page.
- **Run-scope trap:** onboarding/guide say a run "syncs your connections" and runs all
  15 detectors, but the dashboard FIND MONEY form submits one selected connection.
  A first-time user who connected invoices + payments can easily run only one and get
  partial / "insufficient evidence" results with no explanation of why.
- **Navigation is hand-duplicated and inconsistent per template:** dashboard shows 9
  links (Connections, Results, Reconciliation, Team, Account, Billing, New
  organization, Guide, Sign out); Connections shows only Dashboard/Results/Guide;
  Results omits Billing; Reconciliation shows 4. No active state, no grouping, and
  every link carries an `?org=` parameter the user must not think about.
- **Vocabulary is the system's, not the user's:** connections, source system, record
  kind / entity, records_path, normalization, money graph, detectors, economic events,
  reconciliation candidates, append-only revisions, hash-chained audit log. The Guide
  translates much of it, the product itself mostly does not.
- **Evidence — the core trust feature — is raw JSON.** `{{ evidence | pretty_json }}`
  and the source-record view are developer-readable, not owner-readable. There is no
  human table of "Invoice #, customer, due date, amount, days overdue" as the default.
- **Tiles mix three different kinds of number** (estimates, claimed-unverified,
  verified) side by side, then repeat two of them in a sentence underneath. Easy to
  misread "Money Found (expected)" as money recovered. Chips (Effort 1–3, confidence,
  days-to-value) have no inline explanation on the dashboard.
- **Dead/awkward states:** FIND MONEY is pressable with zero connections; empty
  Results/Reconciliation pages explain themselves in system terms ("No claimed
  results yet. Record one from a recommendation…"); sync errors surface raw connector
  error strings; detector "insufficient evidence" lines name the missing inputs in
  detector language.
- **Sales docs describe a different product in places:** onboarding says "Click Add
  connection… Paste your CSV content **or upload the file**… Click Save" — the UI has
  no file upload, no "Add connection" button, and the button is "Add CSV source".
  `landing_page_content.md` promises **PDF export of findings reports** (only a Guide
  PDF exists), a **progress indicator** ("findings are displayed as soon as the
  analysis completes" — the run is a blocking POST), vendor-consolidation and
  anomaly/outlier capabilities and a "configurable" duplicate window that do not
  appear as UI/detector surfaces, and analysis times of "under 3 minutes / 5–10 for
  large files" vs. "30 seconds" (onboarding/SMB), "under 60 seconds" (landing,
  bookkeeping) elsewhere.

## 3. What a non-technical small-business owner would struggle with

- **"Base currency" at signup** — a 3-letter code typed by hand before they have seen
  any value; ditto "organization" (they think "my business").
- **Knowing what a CSV is and producing a correct one.** The only column guidance in
  the product is one placeholder: `id,customer,amount,currency,date,due_date,status`.
  No downloadable template, no column-mapping step, no preview ("we found 214 invoices,
  2024–2025"), no plain-language fix-it error if headers differ. Pasting a large file
  into a textarea (open in Notepad/TextEdit, Ctrl+A, Ctrl+C) is fragile and
  effectively impossible on a phone/tablet.
- **Choosing among 10 record kinds**, several near-synonymous to a layperson
  (payment vs. expense, lead vs. opportunity, customer vs. vendor), with no
  "not sure? start with invoices" default inside the form itself.
- **The HTTP/provider card** — URL, records path (`data.items`), bearer token, API key
  — is a developer form presented on the same page, implying "connect QuickBooks"
  works there. There is no OAuth "Connect QuickBooks" button anywhere, despite the
  landing FAQ saying direct API connections "are available for those who want them".
- **Claim → verify.** Two records for one real-world event, on two pages, with
  "unverified / evidence note / reject" language, and verify/reject silently
  restricted to admins. A solo owner does not know they are the admin, or why they
  must "verify" money they already received. The feedback questionnaire itself
  anticipates this ("No — I don't understand how it works" is a pre-printed answer).
- **Reconciliation** is unusable without explanation for this audience: truncated
  candidate/event IDs, rule names, confidence values, Gross/Net/State columns, and a
  mandatory ≥12-character reason to say "same payment / not the same payment".
- **No next-action help.** A finding says what is wrong; it does not give the owner the
  reminder email, the call script (the Guide suggests one), or a shareable report for
  their bookkeeper — so momentum dies at the exact moment of insight.

## 4. Trust / credibility gaps

- **A placeholder is published as social proof.** `landing.html`: "What our pilot
  customers say — *Pilot customers: This is where your testimonial will appear…*"
  There are no named customers, logos, or case studies anywhere; the section should be
  hidden until a real quote exists.
- **Synthetic numbers are framed inconsistently.** The same validation run is
  "$145,122" (guide/one-pager/pitches), "$145K" (landing), "real findings" /
  "A Real Example" (landing problem cards, `smb_pitch.md`) *and* footnoted as a
  synthetic dataset. `smb_pitch.md`'s example table lists 5 findings summing to far
  less than its "**Total expected $145,122**" row with no "top findings shown" note.
  One-pager calls self-run synthetic testing "Independent Validation Results".
  Precision is quoted as both 92% (demo script) and 92.3% (elsewhere).
- **Security claims do not line up across files — verify before reusing any of them.**
  Privacy §4 and sales FAQs claim an "**encrypted** (SQLite) database" / "encrypted in
  transit and at rest"; README's Security section describes hashed passwords, sessions,
  CSRF, org isolation and a hash-chained audit log, with **no database-encryption
  mechanism described**. `landing_page_content.md` FAQ goes further: "We do not store
  raw transaction data beyond the analysis session unless you explicitly save a
  session" — contradicted by the product itself, which stores source records verbatim
  and the pasted CSV text in the connection config (README: "every record is stored
  verbatim as a source record"). Privacy §7 names only Cloudflare as a third party,
  while Billing sends users to Stripe and the app sends password-reset/invite email.
- **"Try the demo" is a dead end.** It links to `/login`; no demo credentials appear
  on the login page or landing (they exist only in the internal README:
  `demo@java1kind.local`). A prospect's first click fails.
- **Thin company surface:** sole contact is `hello@java1kind.xyz`; pilot agreement
  names the provider as an individual ("Devin B. Royal / JAVA1KIND™"); support timing
  is stated only on the Billing page ("within one business day"); Terms (in-app) have
  **no pricing, billing, cancellation, refund, or data-export section at all**;
  "AI Business Operating System" (hero badge, README) sits oddly against README's own
  honest description of transparent heuristic detectors.
- **Deletion/export promises conflict:** Pilot Agreement §3.5/§6.3 — delete via
  Account Settings, data "accessible for 30 days post-termination **for export**, then
  deleted", provider processes deletion "within 30 days"; Privacy §5 — deletion is
  "permanent and irreversible" from Account Settings; the app has **no data-export
  feature** in any route/template, and account deletion in Account is immediate.

## 5. Pricing / packaging — what the files say, and the inconsistencies

Consistent headline everywhere: **Founding/Pilot — $197/month**, one organization,
unlimited connections and runs, all 15 detectors, evidence workflow, audit trail,
email support, "cancel anytime". Beyond that headline, the files disagree:

| # | Inconsistency | Where |
|---|---|---|
| 1 | **Free vs. paid is undefined.** "Start free trial", "Create your free account", "No credit card required for signup" — but no trial length anywhere, no paywall in the app routes, and Pilot Agreement §2.2 says "No payment is due until Customer confirms intent to proceed beyond account creation". A user cannot tell when, or whether, they start paying or lose access. | `landing.html`, `pilot_agreement.md` §2.2, `app.py` (no subscription check on `/run`, `/dashboard`, `/connections`) |
| 2 | **What happens after the 90-day pilot is three different stories:** "we'll discuss continued terms together" / mutual agreement, **no automatic renewal** — vs. "pricing will move to standard tier" (a tier that is never named or priced). | `landing.html`, `pilot_agreement.md` §2.3 vs. `landing_page_content.md` Pilot Offer |
| 3 | **One org vs. unlimited client orgs at the same $197.** Landing/billing/one-pager: "One organization". Bookkeeping pitch pilot offer: "**Run analyses for as many client organizations as you add**" — the highest-value segment gets the loosest scope at the same price. | `landing.html`, `billing.html`, `one_pager.md` vs. `bookkeeping_pitch.md` |
| 4 | **Bookkeeper resale model vs. the contract.** The pitch tells firms to charge clients $500–$1,500/month or take 10–20% of verified recoveries; Pilot Agreement §4.4 forbids reselling, sublicensing, or providing Service access to third parties without written consent, and §1.3 scopes the service to one organization. | `bookkeeping_pitch.md` vs. `pilot_agreement.md` §§1.3, 4.4 |
| 5 | **Guarantee-like close with no guarantee behind it.** "If FIND MY MONEY doesn't show you at least $197 in actionable findings in your first run, it's not working" (demo close; similar in SMB pitch) — no refund/remedy for that outcome appears in the Pilot Agreement or Terms. | `demo_script.md`, `smb_pitch.md` vs. `pilot_agreement.md`, `terms.html` |
| 6 | **Cancellation path differs:** Pilot Agreement §6.1 "cancel… via Account Settings" (Account only offers *delete account*); actual subscription management is Billing → Stripe portal; Terms say nothing about billing/cancellation. Agreement also has a signature block while §"by creating an account… Customer agrees" — unclear which act binds. | `pilot_agreement.md` §6.1, `account.html`, `billing.html`, `terms.html` |
| 7 | **Effort/time claims drift:** get started in 10 min (SMB) vs. under 15 min (landing, onboarding, guide) vs. 15–30 min *per client* (bookkeeping); run in 30 sec vs. <60 sec vs. <3 min. Minor, but they set the first-run expectation the product must meet. | `smb_pitch.md`, `landing.html`, `onboarding_guide.md`, `bookkeeping_pitch.md`, `landing_page_content.md` |

No other price was found in the audited files — do not quote a post-pilot / standard
price, a trial length, or a bookkeeper multi-client price until one is decided and
written into all of: landing, billing, one-pager, both pitches, pilot agreement, Terms.

## 6. Concrete simplification ideas

**Onboarding in minutes (target: signup → first finding in <5 minutes, one file)**
1. Replace the nav-first dashboard with a **3-step wizard with a progress bar**:
   1) Add your first file → 2) Check it looks right → 3) Find money. Everything else
   (Team, Billing, Reconciliation, extra orgs) appears only after the first run.
2. **Real file upload (drag-and-drop) instead of paste-a-textarea**, with automatic
   record-kind detection, a **column-mapping preview** ("Amount → `amount` ✓,
   Due date → `due_date` ✓, 214 invoices, Jan 2024–Dec 2025 — look right?"), and a
   plain fix-it error when a column is missing. Offer downloadable sample templates
   per accounting app. Keep paste as an advanced fallback.
3. **One-click sample data inside the product** ("See it work with example numbers")
   so the first-value moment does not depend on the user's export succeeding; make
   the landing "Try the demo" land on that, not a bare login form.
4. **Default to invoices only.** Ask for more data afterwards as unlock cards:
   "Add payments to catch duplicates · Add subscriptions to find wasted software".
   Drop the base-currency free-text field (infer from data / a short dropdown),
   and run **all** connections by default — remove the Accounting-source picker
   from the dashboard (leave it as an advanced filter).

**First-value moment**
5. End the first run on a **"Your top 3" screen**, not the full dashboard: total
   found in plain words, the single easiest win first ("Effort 1" in the Guide's own
   advice), one primary button per finding. The six tiles, full list, and executive
   summary come after — or on the second visit.
6. Give each top finding a **do-it-now helper**: a pre-written payment-reminder email
   using the evidence ("Invoice INV-… for $…, due …, … days overdue — copy / send"),
   a "cancel this subscription" checklist, a vendor-credit request draft. Action
   inside the product is what turns a report into recovered money.
7. Show run progress honestly ("Reading invoices… Checking for duplicates…") —
   the copy already promises this; a short progress state also covers the wait.

**Plain-language findings**
8. Default evidence = a **human table** (customer/vendor, invoice #, date due,
   amount, days overdue); keep the JSON behind a "Technical details" toggle for
   bookkeepers/developers. Same for source-record "Inspect".
9. Rename the workflow in owner language: Connections → **Your data**;
   Record claimed result → **"I did this"**; Results → **Money recovered**;
   Verify → **"Money received ✓"**; tiles cut from six to three —
   **Found (estimated) · In progress · Actually recovered**. Write findings as one
   sentence + one action: "Beta LLC owes you $14,500 from 2 invoices, 98 days
   overdue. Send a reminder — owners typically recover about $7,975 of this."
   Confidence/effort as words (Very likely · Quick win / A phone call / A negotiation).
10. **Move Reconciliation out of the main nav** (under an "Accountant tools" area),
    with a one-line plain header when it has nothing pending; hide it entirely
    until a user has 2+ payment sources.

**Trust & packaging clean-up (copy-only, high leverage)**
11. Hide the testimonial section until a real, verified quote exists; label every
    synthetic example "**Example — sample data**" in the headline, not a footnote,
    and show "top findings" subtotals that add up.
12. Publish one short, accurate security/data page and make Privacy, FAQ, README and
    pitches all match it: where data is stored, that records are kept (not
    session-only), who can access them, Stripe + email provider named, a working
    **Export my data** and **Delete my data** — and only claim encryption that is
    actually implemented and described.
13. Decide and write down the commercial model once (trial length or none; post-pilot
    price or "pilot access ends"; one-org vs. a named Bookkeeper plan for multiple
    client orgs; what the $197-first-run line actually promises), then align
    landing, billing, one-pager, both pitches, pilot agreement, and add a
    Billing/Pricing section to the in-app Terms.
14. Shorten the Guide to a 1-page in-app checklist linked at each step ("How do I
    export from QuickBooks?" *inside* the upload step); keep the long guide/PDF as
    reference. Replace the 10-section paper feedback questionnaire's workflow
    questions with a 2-question in-app prompt after the first claim and first verify —
    those are the two moments the current design is most likely to lose people.
