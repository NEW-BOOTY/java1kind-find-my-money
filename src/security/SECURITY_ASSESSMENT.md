# FIND MY MONEY™ — Purple Team Security Assessment

JAVA1KIND™ Adversary-Informed Purple Team Assurance Framework
Assessment date: 2026-10-22 · Target: FIND MY MONEY v1.0.0 → remediated as v1.0.1
Assessor: Muse (agent), at the direction of the system owner.

Copyright © 2026 Devin B. Royal. All Rights Reserved.

---

## 1. EXECUTIVE SECURITY VERDICT

**CONDITIONAL PASS**

The system's critical trust boundaries were identified and dynamically
validated. Of 13 laboratory attack probes, 9 passed on the original build
and 4 failed; all 4 failures (plus 7 static findings) were remediated at
root cause and **regression-verified: the identical probe suite now passes
13/13**, and the fixes are encoded as 21 permanent security regression
tests (39 tests total, all passing). The tamper-evidence claim at the
heart of this product was validated both directions: the audit chain
verifies intact on clean data and **detects a single mutated row**.

The verdict is CONDITIONAL, not a full PASS, for reasons of scope and
deployment rather than open code defects: no P0/P1 finding remains open,
but production use carries operator conditions (TLS + Secure cookie for
internet-facing deployments, backups and monitoring are operator-side,
secrets-at-rest encryption is a roadmap item, and live provider
connections — QuickBooks/Stripe OAuth — are not yet built and therefore
NOT TESTED).

## 2. AUTHORIZED SCOPE

- **Mode A — Static assessment** of the complete delivered source,
  configuration, templates, dependency manifest and deployment scripts.
- **Mode B — Controlled lab validation** against in-process test
  instances on localhost, with synthetic tenants, synthetic users and
  synthetic financial data only. No external infrastructure was touched,
  no real credentials were used, and no destructive action was taken.
- **Not tested:** live provider APIs (no OAuth connections exist yet),
  the production host/OS, TLS termination (operator-provided), load or
  denial-of-service at scale, and any third-party deployment of the code.

## 3. SYSTEM SECURITY MAP

Components: FastAPI web application (server-rendered UI + one JSON API
route) → SQLite database (tenants, connections, source records, entities,
money graph, runs, findings, claimed results, sessions, login attempts,
hash-chained audit log) → connector framework (CSV text; HTTP/JSON pull;
QuickBooks/Stripe/HubSpot payload mappers) → analysis engines
(normalize → graph → detectors/opportunities/predictions → ROI) →
results lifecycle (claim → verify → Verified Profit).

Trust boundaries:
| Path | Identity | AuthN | AuthZ | Control | Telemetry |
|---|---|---|---|---|---|
| Browser → web app | session cookie (hashed token at rest) | PBKDF2 login + throttle | per-org RBAC, CSRF on mutations | autoescaped templates, security headers | audit: login, lockout, authz denials, lifecycle |
| Web app → provider/ledger URL | connector token/api-key (org admin supplied) | n/a (outbound) | admin-only connection management | **SSRF guard (default-deny non-public)**, record caps, retries bounded | audit + connection status/last_error |
| Operator → CLI | local shell (OS account) | OS-level | file perms (DB 0600) | verify-audit chain check | stdout |
| App → database file | process account | filesystem | 0600 | hash-chained audit | verify-audit |

Key assumptions tested: client-supplied org IDs are NOT trusted
(server re-derives membership); authenticated ≠ authorized (role checks
per function); connector URLs are hostile input; audit data is
attacker-mutable (hence the hash chain).

## 4. ATTACK SURFACE INVENTORY

Externally reachable (browser): `/setup` (first-run only), `/login`,
`/logout`, `/dashboard`, `/orgs`, `/connections` (+ sync/delete),
`/run`, `/findings/{id}/claim|dismiss`, `/results` (+ verify/reject),
`/api/orgs/{id}/totals`, `/health`.
Outbound: connector HTTP fetches (admin-configured URLs), the only egress.
Local: CLI (`create-owner`, `seed-demo`, `run`, `verify-audit`), SQLite
file, `.secret_key` file (0600), Docker artifacts (optional path).
No file-upload, no user-controlled file paths, no subprocess/eval/pickle
anywhere in the codebase (verified by static search).

## 5. TELEMETRY COVERAGE MATRIX

| Source | Status | Notes |
|---|---|---|
| Application audit log | AVAILABLE | hash-chained; auth, lockouts, authz denials, connections, runs, claims, verifications |
| Tamper detection | AVAILABLE (manual) | `verify-audit` CLI detects any mutated row (validated PT-009) |
| HTTP access logs | PARTIAL | uvicorn stdout; no structured shipping configured |
| Alerting on auth attacks | MISSING | lockouts are audited, nothing pages the operator (roadmap P3) |
| Host/OS telemetry | UNVERIFIED | operator responsibility in deployment |
| External monitoring/SIEM | MISSING | operator responsibility; detection SQL provided in §9 |

## 6. TOP ATTACK PATHS

1. **Credential brute force → account takeover** (was OPEN): unlimited
   online guesses against `/login`. Now throttled (F-01). Residual: a
   distributed, slow attack under the per-account threshold.
2. **SSRF via connection URL → internal services / cloud metadata**
   (was OPEN for IP literals): an org admin's URL was fetched verbatim.
   Now default-deny (F-02). Residual: DNS names resolving to private
   addresses and redirect-to-private are not re-validated (VALIDATION
   REQUIRED if hosted multi-tenant at scale).
3. **Cross-tenant data access** (tested, BLOCKED): org-parameter
   manipulation, API totals and finding-claim IDOR all fail closed
   (PT-002, PT-003).
4. **Audit tampering by a DB-write attacker** (DETECTED, not prevented):
   any single-row edit breaks chain verification; a fully-privileged
   attacker could recompute the chain — no external anchor exists
   (accepted residual, roadmap P2: periodic external hash anchoring).
5. **Session theft over plaintext HTTP** (deployment-dependent): cookie
   is HttpOnly + SameSite=Lax; `FMM_COOKIE_SECURE=1` + TLS required for
   internet-facing deployments (condition of this verdict).

## 7. FINDINGS REGISTER

| ID | Title | Status | Sev | Evidence | CWE |
|---|---|---|---|---|---|
| F-01 | No login throttling — online password brute force | REMEDIATED · REGRESSION VERIFIED | P1 | PT-006 FAIL→PASS | CWE-307 |
| F-02 | SSRF to loopback/private/link-local via connector URLs | REMEDIATED · REGRESSION VERIFIED | P1 (hosted) / P3 (self-host) | PT-007 FAIL→PASS (loopback hits 1→0) | CWE-918 |
| F-03 | No browser security headers (clickjacking, sniffing) | REMEDIATED · REGRESSION VERIFIED | P3 | PT-011 FAIL→PASS; live response headers captured | CWE-1021 |
| F-04 | Member role could trigger connection sync (missing function-level authorization) | REMEDIATED · REGRESSION VERIFIED | P2 | PT-013 FAIL→PASS | CWE-862 |
| F-05 | Redirect flash text unencoded (query-parameter injection via connector error strings) | REMEDIATED · REGRESSION VERIFIED | P4 | code path + regression test on a URL containing `&` | — |
| F-06 | Dependencies unpinned (supply-chain drift) | REMEDIATED | P3 | requirements.txt now exact pins | — |
| F-07 | Session cookie had no Secure option | REMEDIATED (operator-enabled) | P4 | `FMM_COOKIE_SECURE` wired; default off for local HTTP | — |
| F-08 | Connector secrets stored plaintext in SQLite config | PARTIALLY REMEDIATED | P2 (hosted) | DB file now 0600; envelope encryption roadmap P2 | CWE-312 |
| F-09 | Login timing oracle for account enumeration | REMEDIATED | P4 | dummy-hash verification on unknown accounts | — |
| F-10 | Authorization denials produced no telemetry | REMEDIATED | P3 | `authz.denied` audit events; regression-tested | — |
| F-11 | Unbounded records per fetch (memory/CPU) | REMEDIATED | P3 | 50,000-record cap, both connectors; note: form fields were already incidentally bounded (~1 MB) by the framework parser — now the bound is designed, not accidental | — |
| F-12 | First-run setup race could create two owners | REMEDIATED | P4 | immediate write lock around the owner check | — |
| N-01 | SQL injection | NOT REPRODUCED | — | all queries parameterized (static sweep); PT-001 dynamic probe rejected | CWE-89 |
| N-02 | Stored XSS via org/customer names | NOT REPRODUCED | — | autoescape verified; PT-005 | CWE-79 |
| N-03 | CSRF on mutations | NOT REPRODUCED | — | per-session token, constant-time compare; PT-004 | CWE-352 |
| N-04 | Tenant escape / IDOR | NOT REPRODUCED | — | PT-002, PT-003 | CWE-639 |
| N-05 | Session reuse after logout | NOT REPRODUCED | — | PT-008 | — |
| N-06 | Audit tampering undetected | NOT REPRODUCED (control works) | — | PT-009: chain intact=True before, False after one-row mutation | — |

## 8. PURPLE TEAM VALIDATION MATRIX (material findings)

| Finding | RED (validated) | PREVENT | TELEMETRY | DETECT | CONTAIN | REMEDIATE | RETEST |
|---|---|---|---|---|---|---|---|
| F-01 brute force | 8 failed logins then correct password accepted | per-account window throttle (5/15 min) | `auth.login_failed`, `auth.login_throttled` audit rows | audit query §9 D-1 | account pauses automatically | root cause: no attempt accounting in auth path | PT-006 PASS; tests green |
| F-02 SSRF | loopback listener received the fetch (hits=1) | default-deny non-public hosts at fetch time | connector error on the connection row + audit trail | sync error surfacing | fetch refused before any request | root cause: user-supplied URL trusted | PT-007 PASS (hits=0); unit tests for 8 target classes |
| F-04 member sync | member changed `last_sync_at` | admin role required for sync | `authz.denied` audit row | audit query §9 D-2 | request redirected, no state change | root cause: guard checked login+CSRF only | PT-013 PASS; regression test asserts denial + audit |
| F-03 headers | response had no protective headers | middleware sets headers on every response | n/a (preventive) | header check in probe | n/a | root cause: no header layer existed | PT-011 PASS; live curl capture |

Investigate/Recover for all paths: the audit log identifies actor,
action, org and timestamp for every material event; recovery is session
destruction (logout / DB session purge) and, for credential compromise,
password change by the owner plus audit review.

## 9. DETECTION ENGINEERING PACKAGE

Schema note: these run against the product's own audit schema
(`audit_log(seq, ts, actor, action, detail_json, prev_hash, hash)`),
which exists and is populated today. They are operator queries, not a
shipped alerting pipeline (see §5).

- **D-1 Brute force / lockout storm** (data source: audit_log):
  `SELECT actor, COUNT(*) n FROM audit_log WHERE action IN
  ('auth.login_failed','auth.login_throttled') AND ts > strftime('%s','now')-3600
  GROUP BY actor HAVING n >= 5;` — severity high; expected FP: a user who
  genuinely forgot their password (bounded by the throttle itself).
- **D-2 Authorization probing**:
  `SELECT actor, COUNT(*) n FROM audit_log WHERE action='authz.denied'
  AND ts > strftime('%s','now')-86400 GROUP BY actor HAVING n >= 3;` —
  severity medium; FP: members exploring the UI (rare; sync is an
  admin-visible action).
- **D-3 Audit integrity**: run `python -m app.cli verify-audit` on a
  schedule (cron/systemd timer); non-zero exit = integrity incident,
  severity critical; FP: none known (any mismatch is real mutation or
  corruption).
- **D-4 SSRF policy hits**: connector errors containing "SSRF policy" in
  `connections.last_error` — `SELECT org_id, name, last_error FROM
  connections WHERE last_error LIKE '%SSRF policy%';` severity medium;
  FP: an admin legitimately pointing at a LAN ledger without the opt-in.

Validation procedure for D-1/D-2: reproduce the PT-006/PT-013 probes and
confirm the queries return the actor. MTTD in-app is immediate (events
are written synchronously); organizational MTTD/MTTR depend on the
operator's review cadence — NOT MEASURED, stated plainly.

## 10. INCIDENT RESPONSE GAPS

- No external alerting: a lockout storm is visible only when someone
  reads the audit log or runs D-1. Acceptable for single-operator
  self-hosting; a gap for hosted multi-tenant operation.
- No admin UI for mass session revocation; the procedure is documented
  (delete rows from `sessions`, restart not required) but manual.
- Backups/restore are not automated by the product: the SQLite file +
  `.secret_key` are the whole state; operators must back both up.
- No external audit anchoring: see attack path 4.

Response playbook (critical paths): (1) identify actor/org in the audit
log; (2) revoke sessions (delete `sessions` rows for the user); (3)
rotate the account password (owner via CLI `create-owner`-style reset is
not provided — reset the hash directly or re-run owner setup on a fresh
DB; this limitation is stated, not hidden); (4) for SSRF attempts, review
`connections.last_error` and the org's connection configs; (5) verify
audit integrity with `verify-audit` before and after containment;
(6) preserve the DB file copy as forensic evidence before remediation.

## 11. REMEDIATION ROADMAP

- **P0** — none open.
- **P1** — none open (F-01, F-02 closed and regression-verified).
- **P2** — envelope-encrypt connector secrets at rest (F-08 remainder);
  external audit-hash anchoring; SSRF: resolve DNS names and re-validate
  redirect targets before fetch (multi-tenant hosting prerequisite).
- **P3** — SBOM generation + dependency scanning in CI; alerting hook
  for D-1/D-2 events (webhook/email); structured access-log shipping.
- **P4** — Argon2id password hashing option; CSP tightening if inline
  styles are removed; password-reset flow (also closes the §10 gap).

## 12. AUTOMATED SECURITY REGRESSION PLAN

Permanent gates (all in the repository, all passing):
`tests/test_security.py` (21 tests: throttling, enumeration resistance,
SSRF classes + opt-in, headers, function-level authorization + denial
telemetry, redirect encoding, cookie flags, DB permissions, record cap,
audit chain), `tests/test_find_my_money.py` (18 functional tests), and
`security/purple_probe.py` (the 13 PT probes, exit code = verdict) to be
run on every release. Rule: no release ships with a red probe.

## 13. COMMERCIAL SECURITY GATES

| Gate | Verdict |
|---|---|
| Identity enforcement | PASS |
| Tenant isolation | PASS (dynamically tested) |
| Authorization | PASS (post-remediation, negative tests) |
| Secrets management | PARTIAL (0600 DB; encryption roadmap) |
| Cryptographic key custody | PARTIAL (file-based secret, 0600; no KMS) |
| Auditability | PASS (hash-chained, tamper-evident, verified) |
| Logging | PARTIAL (audit strong; access logs unstructured) |
| Security monitoring | NOT VERIFIED (operator-side; detections provided) |
| Incident response | PARTIAL (playbook documented; no alerting) |
| Backup / recovery | NOT VERIFIED (operator-side) |
| Artifact integrity | PASS (SHA-256 recorded for the deliverable zip) |
| Provenance | PARTIAL (single-author repo; no signed releases yet) |
| Dependency management | PASS (exact pins) |
| CI/CD security | NOT VERIFIED (no CI pipeline in this deliverable) |
| Deployment security | PARTIAL (safe defaults: loopback bind, SSRF guard; TLS operator-side) |
| Secure configuration | PASS |
| Vulnerability management | PARTIAL (this assessment + regression suite; no recurring scan cadence yet) |
| Security regression testing | PASS (39 tests + 13 probes) |

## 14. RESIDUAL RISK

After remediation: DNS-rebinding/redirect SSRF variants (P2 roadmap);
secrets readable to anyone with the DB file and OS access (mitigated by
0600, not eliminated); audit chain recomputable by a fully privileged
attacker (detection holds against row-level tampering only); slow,
distributed password guessing below the throttle threshold (mitigated by
password strength, no MFA exists — stated plainly); single-file SQLite is
a single point of failure without operator backups. None of these create
an unacceptable path for the intended first deployment (owner-operated
or self-hosted by the customer); two of them (SSRF DNS validation,
secrets encryption) are prerequisites before multi-tenant public hosting.

## 15. FINAL RELEASE RECOMMENDATION

**GO WITH CONDITIONS** for v1.0.1, on this evidence: 13/13 dynamic
probes pass post-remediation; 39/39 automated tests pass; tamper
evidence validated both directions; fresh-tree deployment from the
deliverable zip reproduced the demo totals exactly.

Conditions: (1) internet-facing deployments must terminate TLS and set
`FMM_COOKIE_SECURE=1`; (2) `FMM_ALLOW_PRIVATE_CONNECTORS` stays off
unless a trusted local ledger requires it; (3) the operator schedules
`verify-audit` and backs up the database + secret key; (4) multi-tenant
public hosting waits for the P2 items (secrets encryption, DNS-validated
SSRF); (5) live provider connections (QuickBooks/Stripe OAuth), when
built, require their own assessment before this verdict extends to them.

---

*End of report. Probe source: `security/purple_probe.py`. Regression
suite: `tests/test_security.py`. Pre-remediation probe result: 9 PASS /
4 FAIL; post-remediation: 13 PASS / 0 FAIL.*

---

## v1.2.0 Addendum (2026-11-19)

- **F-08 (secrets at rest) — substantially mitigated.** Connector tokens, API
  keys and uploaded CSV data are now encrypted at rest with an authenticated
  construction (`app/crypto_vault.py`); the key lives outside the database
  (env `FMM_ENCRYPTION_KEY` or a 0600 key file in the data directory). The
  database file itself remains access-restricted (0600), not fully encrypted;
  no "encrypted database" claim may be made externally.
- **F-02 (SSRF) — strengthened.** The guard now resolves DNS names and checks
  every resulting address, requires HTTPS for public endpoints, and does not
  follow redirects. Residual: DNS rebinding between check and connect
  (TOCTOU) is not fully eliminated; 198.18.0.0/15 resolver answers are
  exempted (see code note).
- **Authorization:** `POST /run` and billing checkout/portal now require the
  admin role (previously any member). Run access is additionally gated by
  the trial/subscription state when Stripe is configured.
- **Billing data minimization:** webhook storage keeps only event/object
  identifiers, not full Stripe payloads. The metadata-less subscription
  drop bug is fixed.
- **Still open / not claimed:** MFA/SSO, full-database encryption, SOC 2 /
  ISO 27001 (not certified — must not be marketed as such).

Copyright © 2026 Devin B. Royal. All Rights Reserved.
