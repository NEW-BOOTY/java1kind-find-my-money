"""FIND MY MONEY web application (FastAPI).

Single primary screen (dashboard) per the PRD, plus Connections, Results
(evidence verification), Reconciliation, and organization management.
Server-rendered HTML, session-cookie auth, CSRF on every mutation, RBAC.

Security hardening (Purple Team assessment v1.0.1):
  F-01 - Login throttling (brute force prevention).
  F-03 - Security headers middleware (clickjacking, sniffing).
  F-04 - Function-level authorization on sync (admin only).
  F-05 - URL-encoded flash messages (no query-parameter injection).
  F-07 - COOKIE_SECURE flag for HTTPS deployments.
  F-09 - Timing-safe login (DUMMY_HASH for unknown accounts).
  F-10 - authz.denied audit events on function-level denials.
  F-12 - BEGIN IMMEDIATE on first-run setup (no double-owner race).

Copyright (c) Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from urllib.parse import quote

from fastapi import FastAPI, Form, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse

# Structured application logger — emits JSON lines in production.
logger = logging.getLogger("fmm.web")
from jinja2 import Environment, FileSystemLoader, select_autoescape
from starlette.middleware.base import BaseHTTPMiddleware

from .. import __version__, config, crypto_vault, db as dbmod
from .. import reconciliation as recon
from .. import results as results_mod, security
from ..engine import orchestrator, roi
from ..engine.detectors import DETECTOR_LABELS

TEMPLATES_DIR = Path(__file__).parent / "templates"
env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)),
                  autoescape=select_autoescape(["html"]))


# F-03: baseline browser hardening on every response.
class _SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        response = await call_next(request)
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; form-action 'self'; "
            "frame-ancestors 'none'; base-uri 'self'")
        return response


def _money(value) -> str:
    try:
        return f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return "0.00"


def _fmt_ts(value) -> str:
    if not value:
        return ""
    try:
        dt = datetime.fromtimestamp(float(value), timezone.utc).astimezone()
        return dt.strftime("%m/%d/%Y, %-I:%M:%S %p")
    except (TypeError, ValueError, OSError):
        return str(value)


def _pretty_json(value) -> str:
    return json.dumps(value, indent=2, default=str)


def _from_json(value) -> dict:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except Exception:
            return {}
    return value if isinstance(value, dict) else {}




_CSV_KIND_HINTS = [
    ("subscription", {"seats", "last_used_days_ago", "usage_percent", "plan"}),
    ("invoice", {"due_date", "invoice_number", "invoice_no"}),
    ("payment", {"payment_method", "paid_at", "invoice_id"}),
    ("contract", {"renewal_date", "renews_at", "end_date", "term_months"}),
    ("opportunity", {"stage", "probability", "close_date"}),
    ("lead", {"company", "source", "lead_status"}),
    ("product", {"sku", "price", "cost", "margin"}),
    ("expense", {"vendor", "category", "expense_date"}),
    ("customer", {"email", "phone", "customer_since"}),
    ("vendor", {"vendor_since", "contact_email"}),
]


def _detect_csv_kind(headers: list, filename: str = "") -> str:
    """Best-effort record-kind detection for an uploaded CSV (v1.2).

    Filename wins (invoices.csv -> invoice), then distinctive headers.
    Falls back to invoice — the recommended starting point.
    """
    name = (filename or "").lower()
    for kind in ("invoice", "payment", "expense", "subscription", "contract",
                 "opportunity", "lead", "product", "customer", "vendor"):
        if kind in name:
            return kind
    cols = {str(h).strip().lower() for h in headers or []}
    for kind, hints in _CSV_KIND_HINTS:
        if cols & hints:
            return kind
    if "amount" in cols or "value" in cols:
        return "invoice"
    return "invoice"


def _evidence_rows(evidence) -> list:
    """Human-readable evidence rows for a finding (v1.2).

    The default view a business owner sees — who, what, when, how much —
    instead of raw JSON (which stays available under Technical details).
    """
    rows = []
    if not isinstance(evidence, dict):
        return rows
    for sr in evidence.get("source_records") or []:
        if not isinstance(sr, dict):
            continue
        rec = sr.get("record") or {}
        rows.append({
            "ref": sr.get("source_record_id") or rec.get("id") or "",
            "kind": sr.get("entity") or rec.get("kind") or "",
            "who": rec.get("customer") or rec.get("vendor") or rec.get("name")
                   or rec.get("counterparty") or rec.get("company") or "",
            "amount": rec.get("amount") if rec.get("amount") is not None else rec.get("value"),
            "currency": rec.get("currency") or "",
            "date": rec.get("date") or rec.get("created") or "",
            "due_date": rec.get("due_date") or "",
            "status": rec.get("status") or rec.get("stage") or "",
        })
    return rows


def _reminder_draft(finding: dict, rows: list, org_name: str) -> str:
    """A ready-to-send payment reminder for overdue-invoice findings."""
    lines = []
    total = 0.0
    for r in rows:
        try:
            total += float(r.get("amount") or 0)
        except (TypeError, ValueError):
            pass
        lines.append(f"- Invoice {r.get('ref') or ''}: {r.get('currency') or finding.get('currency') or ''} "
                     f"{r.get('amount') or ''} (due {r.get('due_date') or r.get('date') or 'n/a'})")
    body = "\n".join(lines)
    return (
        f"Subject: Friendly reminder — outstanding invoice(s) from {org_name}\n\n"
        f"Hello,\n\nI hope you're well. Our records show the following invoice(s) "
        f"still outstanding:\n\n{body}\n\n"
        f"Total outstanding: {finding.get('currency') or ''} {total:,.2f}\n\n"
        f"If payment has already been sent, thank you — please disregard this note. "
        f"Otherwise we'd appreciate payment at your earliest convenience, and I'm "
        f"happy to resend any invoice copy you need.\n\nThank you,\n{org_name}"
    )

env.filters["money"] = _money
env.filters["fmt_ts"] = _fmt_ts
env.filters["pretty_json"] = _pretty_json
env.filters["from_json"] = _from_json

COOKIE = "fmm_session"


def render(name: str, **ctx) -> HTMLResponse:
    return HTMLResponse(env.get_template(name).render(**ctx))


def _flash_redirect(url: str, msg: str) -> RedirectResponse:
    """F-05: URL-encode flash text so connector error strings can't inject
    extra query parameters into the redirect location."""
    sep = "&" if "?" in url else "?"
    return RedirectResponse(f"{url}{sep}flash={quote(msg, safe='')}", status_code=303)


def create_app(db_path: Optional[Path] = None) -> FastAPI:
    app = FastAPI(title="FIND MY MONEY", version=__version__)
    app.add_middleware(_SecurityHeadersMiddleware)

    # Structured startup log — confirms config at launch time.
    logger.info("fmm.startup", extra={"version": __version__, "db": str(db_path or config.DB_PATH)})

    def conn() -> sqlite3.Connection:
        return dbmod.init_db(db_path)

    def current_user(request: Request, c: sqlite3.Connection):
        return security.get_session_user(c, request.cookies.get(COOKIE))

    def orgs_for(c: sqlite3.Connection, user_id: str):
        return c.execute(
            "SELECT o.* FROM organizations o JOIN memberships m ON m.org_id = o.id "
            "WHERE m.user_id = ? ORDER BY o.created_at", (user_id,)
        ).fetchall()

    def pick_org(c: sqlite3.Connection, user, org_id: Optional[str]):
        orgs = orgs_for(c, user["id"])
        if not orgs:
            return None, []
        for o in orgs:
            if o["id"] == org_id:
                return o, orgs
        return orgs[0], orgs

    def guard(request: Request, form: dict, c: sqlite3.Connection):
        user = current_user(request, c)
        if not user:
            return None
        if not security.check_csrf(user, form.get("csrf")):
            return None
        return user

    # -- meta --------------------------------------------------------------
    @app.get("/health")
    def health():
        return {"status": "healthy", "version": __version__,
                "copyright": "Copyright © Devin B. Royal. All Rights Reserved."}

    @app.get("/")
    def root(request: Request):
        with conn() as c:
            # Authenticated users go straight to the dashboard.
            if current_user(request, c):
                return RedirectResponse("/dashboard", status_code=303)
        # Everyone else sees the marketing landing page.
        return render("landing.html")

    # -- auth --------------------------------------------------------------
    @app.get("/setup", response_class=HTMLResponse)
    def setup_page():
        with conn() as c:
            if c.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"] > 0:
                return RedirectResponse("/login", status_code=303)
        return render("setup.html", error=None)

    @app.post("/setup")
    def setup(display_name: str = Form(...), email: str = Form(...),
              password: str = Form(...), org_name: str = Form(...),
              base_currency: str = Form("USD")):
        with conn() as c:
            # F-12: serialize first-run setup — prevents two concurrent
            # requests both seeing zero users and creating two owners.
            c.execute("BEGIN IMMEDIATE")
            if c.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"] > 0:
                return RedirectResponse("/login", status_code=303)
            if len(password) < 10:
                return render("setup.html", error="Password must be at least 10 characters.")
            user_id = dbmod.new_id("user_")
            org_id = dbmod.new_id("org_")
            c.execute(
                "INSERT INTO users (id, email, display_name, password_hash, is_owner, created_at) "
                "VALUES (?,?,?,?,1,?)",
                (user_id, email.strip().lower(), display_name.strip(),
                 security.hash_password(password), time.time()))
            c.execute(
                "INSERT INTO organizations (id, name, base_currency, owner_id, created_at) "
                "VALUES (?,?,?,?,?)",
                (org_id, org_name.strip(),
                 base_currency.strip().upper()[:3] or "USD", user_id, time.time()))
            c.execute("INSERT INTO memberships (user_id, org_id, role) VALUES (?,?,'owner')",
                      (user_id, org_id))
            dbmod.audit(c, email, "owner.setup", {"org_id": org_id})
            token, _ = security.create_session(c, user_id)
            c.commit()
        resp = RedirectResponse("/dashboard", status_code=303)
        resp.set_cookie(COOKIE, token, httponly=True, samesite="lax",
                        secure=config.COOKIE_SECURE,
                        max_age=config.SESSION_TTL_HOURS * 3600)
        return resp

    @app.get("/login", response_class=HTMLResponse)
    def login_page():
        return render("login.html", error=None)

    @app.post("/login")
    def login(request: Request, email: str = Form(...), password: str = Form(...)):
        email = email.strip().lower()
        with conn() as c:
            # F-01: throttle after MAX_LOGIN_FAILURES inside the window.
            if security.recent_login_failures(c, email) >= security.MAX_LOGIN_FAILURES:
                dbmod.audit(c, email, "auth.login_throttled", {})
                c.commit()
                return render("login.html",
                              error="Too many failed attempts. Please wait a few minutes.")
            user = c.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
            # F-09: always run PBKDF2 — use DUMMY_HASH for unknown accounts.
            stored = user["password_hash"] if user else security.DUMMY_HASH
            ok = security.verify_password(password, stored) and user is not None
            if not ok:
                security.record_login_failure(c, email)
                dbmod.audit(c, email, "auth.login_failed", {})
                c.commit()
                return render("login.html", error="Invalid email or password.")
            security.clear_login_failures(c, email)
            token, _ = security.create_session(c, user["id"])
            dbmod.audit(c, user["email"], "auth.login", {})
            c.commit()
        resp = RedirectResponse("/dashboard", status_code=303)
        resp.set_cookie(COOKIE, token, httponly=True, samesite="lax",
                        secure=config.COOKIE_SECURE,
                        max_age=config.SESSION_TTL_HOURS * 3600)
        return resp

    @app.get("/register", response_class=HTMLResponse)
    def register_page(request: Request):
        # Already logged in — go straight to the dashboard.
        with conn() as c:
            if current_user(request, c):
                return RedirectResponse("/dashboard", status_code=303)
        return render("register.html", error=None)

    @app.post("/register")
    def register(request: Request, display_name: str = Form(...), email: str = Form(...),
                 password: str = Form(...), org_name: str = Form(...),
                 base_currency: str = Form("USD")):
        """Self-serve customer registration.

        Creates a new user account, a new organization, and an owner membership,
        then logs the user in.  Each customer gets their own isolated tenant;
        financial data is never shared across organizations.
        """
        import hashlib
        email = email.strip().lower()
        display_name = display_name.strip()
        org_name = org_name.strip()
        base_currency = base_currency.strip().upper()[:3] or "USD"

        if len(password) < 10:
            return render("register.html",
                          error="Password must be at least 10 characters.")
        if not display_name:
            return render("register.html", error="Name is required.")
        if not org_name:
            return render("register.html", error="Organization name is required.")

        # Rate-limit registrations per IP to prevent account-creation spam.
        client_ip = request.client.host if request.client else "unknown"
        ip_key = hashlib.sha256(f"reg_ip:{client_ip}".encode()).hexdigest()
        with conn() as c:
            recent = c.execute(
                "SELECT COUNT(*) AS n FROM register_attempts WHERE key=? AND ts>?",
                (ip_key, time.time() - config.REGISTER_WINDOW_SECONDS)
            ).fetchone()["n"]
            if recent >= config.REGISTER_MAX_PER_WINDOW:
                return render("register.html",
                              error="Too many registrations from this location. "
                                    "Please try again later.")
            c.execute("INSERT INTO register_attempts (key, ts) VALUES (?,?)",
                      (ip_key, time.time()))

            # Duplicate email check — friendly message instead of a 500.
            existing = c.execute(
                "SELECT id FROM users WHERE email = ?", (email,)
            ).fetchone()
            if existing:
                return render("register.html",
                              error="An account with that email already exists. "
                                    "Please sign in or use a different email.")

            user_id = dbmod.new_id("user_")
            org_id = dbmod.new_id("org_")
            c.execute(
                "INSERT INTO users (id, email, display_name, password_hash, is_owner, created_at) "
                "VALUES (?,?,?,?,0,?)",
                (user_id, email, display_name,
                 security.hash_password(password), time.time()))
            c.execute(
                "INSERT INTO organizations (id, name, base_currency, owner_id, created_at) "
                "VALUES (?,?,?,?,?)",
                (org_id, org_name, base_currency, user_id, time.time()))
            c.execute(
                "INSERT INTO memberships (user_id, org_id, role) VALUES (?,?,'owner')",
                (user_id, org_id))
            dbmod.audit(c, email, "user.register", {"org_id": org_id})
            token, _ = security.create_session(c, user_id)
            c.commit()

        resp = RedirectResponse("/dashboard", status_code=303)
        resp.set_cookie(COOKIE, token, httponly=True, samesite="lax",
                        secure=config.COOKIE_SECURE,
                        max_age=config.SESSION_TTL_HOURS * 3600)
        return resp

    @app.post("/logout")
    async def logout(request: Request):
        form = dict(await request.form())
        with conn() as c:
            user = current_user(request, c)
            if user and security.check_csrf(user, form.get("csrf")):
                security.destroy_session(c, request.cookies.get(COOKIE))
                dbmod.audit(c, user["email"], "auth.logout", {})
                c.commit()
        resp = RedirectResponse("/login", status_code=303)
        resp.delete_cookie(COOKIE)
        return resp

    # -- organizations -----------------------------------------------------
    @app.get("/orgs/new", response_class=HTMLResponse)
    def org_new(request: Request):
        with conn() as c:
            user = current_user(request, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            return render("org_new.html", user=user, csrf=user["csrf_token"], error=None)

    @app.post("/orgs")
    async def org_create(request: Request):
        form = dict(await request.form())
        with conn() as c:
            user = guard(request, form, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            org_id = dbmod.new_id("org_")
            c.execute(
                "INSERT INTO organizations (id, name, base_currency, owner_id, created_at) "
                "VALUES (?,?,?,?,?)",
                (org_id, str(form.get("name", "")).strip(),
                 str(form.get("base_currency", "USD")).strip().upper()[:3] or "USD",
                 user["id"], time.time()))
            c.execute("INSERT INTO memberships (user_id, org_id, role) VALUES (?,?,'owner')",
                      (user["id"], org_id))
            dbmod.audit(c, user["email"], "org.create", {"org_id": org_id})
            c.commit()
        return RedirectResponse(f"/dashboard?org={org_id}", status_code=303)

    # -- dashboard ---------------------------------------------------------
    @app.get("/dashboard", response_class=HTMLResponse)
    def dashboard(request: Request, org: Optional[str] = None,
                  source: Optional[str] = None, record: Optional[str] = None,
                  flash: Optional[str] = None, error: Optional[str] = None):
        with conn() as c:
            user = current_user(request, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, orgs = pick_org(c, user, org)
            if not current_org:
                return RedirectResponse("/orgs/new", status_code=303)
            connections = c.execute(
                "SELECT * FROM connections WHERE org_id = ? ORDER BY created_at",
                (current_org["id"],)).fetchall()
            selected = next((x for x in connections if x["id"] == source), None)
            if selected is None and connections:
                selected = connections[0]
            totals = orchestrator.compute_totals(c, current_org["id"])
            last_run = c.execute(
                "SELECT * FROM runs WHERE org_id = ? ORDER BY started_at DESC LIMIT 1",
                (current_org["id"],)).fetchone()
            findings_rows = c.execute(
                "SELECT * FROM findings WHERE org_id = ? AND status = 'open'",
                (current_org["id"],)).fetchall()
            findings = []
            for row in findings_rows:
                item = dict(row)
                item["evidence"] = json.loads(row["evidence_json"])
                item["priority_score"] = roi.priority_score(item)
                item["evidence_rows"] = _evidence_rows(item["evidence"])
                item["reminder"] = (
                    _reminder_draft(item, item["evidence_rows"], current_org["name"])
                    if item["detector"] == "overdue_invoices" else "")
                findings.append(item)
            findings.sort(key=lambda x: x["priority_score"], reverse=True)
            detector_lines = []
            last_run_sources = {}
            if last_run:
                last_run_sources = json.loads(last_run["sources_json"] or "{}")
                status_map = json.loads(last_run["detector_status_json"] or "{}")
                for name, info in status_map.items():
                    if info.get("status") == "insufficient_evidence":
                        label = DETECTOR_LABELS.get(name, name.replace("_", " "))
                        reason = (info.get("reason") or
                                  "Required records or measured inputs are unavailable").strip()
                        detector_lines.append(f"{label}: insufficient evidence. {reason[0].upper() + reason[1:]}")
            record_view = None
            if record:
                srow = c.execute(
                    "SELECT * FROM source_records WHERE id = ? AND org_id = ?",
                    (record, current_org["id"])).fetchone()
                if srow:
                    from .. import normalize as norm
                    record_view = norm.source_record_view(srow)
            return render("dashboard.html", user=user, csrf=user["csrf_token"],
                          org=current_org, orgs=orgs, connections=connections,
                          selected_connection=selected, totals=totals,
                          last_run=last_run, last_run_sources=last_run_sources,
                          findings=findings, detector_lines=detector_lines,
                          record_view=record_view, flash=flash, error=error)

    @app.post("/run")
    async def run(request: Request):
        form = dict(await request.form())
        with conn() as c:
            user = guard(request, form, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, form.get("org"))
            if not current_org:
                return RedirectResponse("/orgs/new", status_code=303)
            if not security.require_role(c, user["id"], current_org["id"], "admin"):
                return _flash_redirect(
                    f"/dashboard?org={current_org['id']}",
                    "Only an organization admin can run FIND MONEY.")
            from .. import billing as billingmod
            allowed, state = billingmod.access_state(c, current_org)
            if not allowed:
                return _flash_redirect(
                    f"/billing?org={current_org['id']}",
                    "Your free trial has ended. Subscribe to run FIND MONEY again — "
                    "your data and past findings are unchanged.")
            # v1.2: a run always syncs ALL connections. v1.1 silently ran
            # only the dashboard-selected one, producing partial findings.
            run_row = orchestrator.run_find_money(
                c, current_org, actor=user["email"])
            totals = json.loads(run_row["totals_json"])
            logger.info("fmm.run_complete", extra={
                "org_id": current_org["id"], "run_id": run_row["id"],
                "findings": totals.get("money_found_expected", 0),
                "actor": user["email"]})
            msg = (f"Run complete: expected {current_org['base_currency']} "
                   f"{totals['money_found_expected']:,.2f} across findings.")
            others = totals.get("other_currencies") or {}
            if others:
                extra = "; ".join(
                    f"{cur} {vals['money_found_expected']:,.2f}"
                    for cur, vals in sorted(others.items()))
                msg += f" Plus {extra} in other currencies."
        return _flash_redirect(f"/dashboard?org={current_org['id']}", msg)

    # -- connections -------------------------------------------------------
    @app.get("/connections", response_class=HTMLResponse)
    def connections_page(request: Request, org: Optional[str] = None,
                         flash: Optional[str] = None, error: Optional[str] = None):
        with conn() as c:
            user = current_user(request, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, org)
            if not current_org:
                return RedirectResponse("/orgs/new", status_code=303)
            rows = c.execute(
                "SELECT * FROM connections WHERE org_id = ? ORDER BY created_at",
                (current_org["id"],)).fetchall()
            return render("connections.html", user=user, csrf=user["csrf_token"],
                          org=current_org, connections=rows, flash=flash, error=error)

    @app.post("/connections")
    async def connection_create(request: Request):
        form = dict(await request.form())
        with conn() as c:
            user = guard(request, form, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, form.get("org"))
            if not current_org or not security.require_role(
                    c, user["id"], current_org["id"], "admin"):
                return RedirectResponse("/dashboard", status_code=303)
            system = str(form.get("source_system", "csv"))
            cfg: dict = {}
            upload_name = ""
            if system == "csv":
                csv_text = str(form.get("csv_text", "") or "")
                upload = form.get("csv_file")
                if upload is not None and hasattr(upload, "file"):
                    raw = upload.file.read()
                    if raw:
                        csv_text = raw.decode("utf-8-sig", errors="replace")
                        upload_name = getattr(upload, "filename", "") or ""
                entity = str(form.get("entity", "") or "").strip().lower()
                if not entity or entity == "auto":
                    import csv as _csv, io as _io
                    try:
                        header = next(_csv.reader(_io.StringIO(csv_text)), [])
                    except Exception:
                        header = []
                    entity = _detect_csv_kind(header, upload_name)
                cfg = {"entity": entity, "csv_text": csv_text}
            else:
                cfg = {k: v for k, v in {
                    "url": str(form.get("url", "")),
                    "entity": str(form.get("entity", "")),
                    "records_path": str(form.get("records_path", "")),
                    "token": str(form.get("token", "")),
                    "api_key": str(form.get("api_key", "")),
                }.items() if v}
            cid = dbmod.new_id("conn_")
            c.execute(
                "INSERT INTO connections (id, org_id, name, source_system, kind, "
                "config_json, status, created_at) VALUES (?,?,?,?,'accounting',?,'never',?)",
                (cid, current_org["id"],
                 str(form.get("name", "")).strip() or upload_name or "Source",
                 system, json.dumps(crypto_vault.encrypt_config(cfg)), time.time()))
            dbmod.audit(c, user["email"], "connection.create",
                        {"connection_id": cid, "system": system})
            c.commit()
        return RedirectResponse(
            f"/connections?org={current_org['id']}&flash=Connection+added.", status_code=303)

    @app.post("/connections/{connection_id}/sync")
    async def connection_sync(request: Request, connection_id: str):
        form = dict(await request.form())
        with conn() as c:
            user = guard(request, form, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, form.get("org"))
            # F-04/F-10: sync is admin-only; denials are audited.
            if not security.require_role(c, user["id"], current_org["id"], "admin"):
                dbmod.audit(c, user["email"], "authz.denied",
                            {"action": "connection.sync", "org_id": current_org["id"]})
                c.commit()
                return RedirectResponse("/dashboard", status_code=303)
            row = c.execute(
                "SELECT * FROM connections WHERE id = ? AND org_id = ?",
                (connection_id, current_org["id"])).fetchone()
            if row:
                result = orchestrator.sync_connection(c, current_org, row, actor=user["email"])
                c.commit()
                msg = ("Sync ok." if result["status"] == "ok"
                       else f"Sync error: {result.get('error')}")
            else:
                msg = "Connection not found."
        return _flash_redirect(f"/connections?org={current_org['id']}", msg)

    @app.post("/connections/{connection_id}/delete")
    async def connection_delete(request: Request, connection_id: str):
        form = dict(await request.form())
        with conn() as c:
            user = guard(request, form, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, form.get("org"))
            if not security.require_role(c, user["id"], current_org["id"], "admin"):
                return RedirectResponse("/dashboard", status_code=303)
            c.execute("DELETE FROM connections WHERE id = ? AND org_id = ?",
                      (connection_id, current_org["id"]))
            dbmod.audit(c, user["email"], "connection.delete",
                        {"connection_id": connection_id})
            c.commit()
        return RedirectResponse(
            f"/connections?org={current_org['id']}&flash=Connection+deleted.", status_code=303)

    # -- findings + results ------------------------------------------------
    @app.post("/findings/{finding_id}/dismiss")
    async def finding_dismiss(request: Request, finding_id: str):
        form = dict(await request.form())
        with conn() as c:
            user = guard(request, form, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, form.get("org"))
            try:
                results_mod.dismiss_finding(c, finding_id, current_org["id"],
                                            actor=user["email"])
                c.commit()
                msg = "Recommendation dismissed."
            except results_mod.ResultError as exc:
                msg = str(exc)
        return _flash_redirect(f"/dashboard?org={current_org['id']}", msg)

    @app.post("/findings/{finding_id}/claim")
    async def finding_claim(request: Request, finding_id: str):
        form = dict(await request.form())
        with conn() as c:
            user = guard(request, form, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, form.get("org"))
            try:
                amount = float(form.get("amount", 0))
                results_mod.record_claim(c, finding_id, current_org["id"], amount,
                                         str(form.get("note", "")), actor=user["email"])
                c.commit()
                msg = "Claimed result recorded (unverified until evidence verification)."
            except (ValueError, results_mod.ResultError) as exc:
                msg = f"Could not record claim: {exc}"
        return _flash_redirect(f"/dashboard?org={current_org['id']}", msg)

    @app.get("/results", response_class=HTMLResponse)
    def results_page(request: Request, org: Optional[str] = None,
                     flash: Optional[str] = None, error: Optional[str] = None):
        with conn() as c:
            user = current_user(request, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, org)
            if not current_org:
                return RedirectResponse("/orgs/new", status_code=303)
            rows = c.execute(
                "SELECT r.*, f.title AS finding_title FROM claimed_results r "
                "JOIN findings f ON f.id = r.finding_id WHERE r.org_id = ? "
                "ORDER BY r.recorded_at DESC", (current_org["id"],)).fetchall()
            can_verify = bool(security.require_role(
                c, user["id"], current_org["id"], "admin"))
            return render("results.html", user=user, csrf=user["csrf_token"],
                          org=current_org, results=rows, can_verify=can_verify,
                          flash=flash, error=error)

    @app.post("/results/{result_id}/verify")
    async def result_verify(request: Request, result_id: str):
        form = dict(await request.form())
        with conn() as c:
            user = guard(request, form, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, form.get("org"))
            if not security.require_role(c, user["id"], current_org["id"], "admin"):
                return RedirectResponse("/dashboard", status_code=303)
            try:
                results_mod.verify_result(c, result_id, current_org["id"],
                                          str(form.get("evidence_note", "")),
                                          actor=user["email"])
                c.commit()
                msg = "Result verified. It now counts toward Verified Profit Created."
            except results_mod.ResultError as exc:
                msg = str(exc)
        return _flash_redirect(f"/results?org={current_org['id']}", msg)

    @app.post("/results/{result_id}/reject")
    async def result_reject(request: Request, result_id: str):
        form = dict(await request.form())
        with conn() as c:
            user = guard(request, form, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, form.get("org"))
            if not security.require_role(c, user["id"], current_org["id"], "admin"):
                return RedirectResponse("/dashboard", status_code=303)
            try:
                results_mod.reject_result(c, result_id, current_org["id"],
                                          str(form.get("reason", "")), actor=user["email"])
                c.commit()
                msg = "Result rejected."
            except results_mod.ResultError as exc:
                msg = str(exc)
        return _flash_redirect(f"/results?org={current_org['id']}", msg)

    # -- reconciliation ----------------------------------------------------
    @app.get("/reconciliation", response_class=HTMLResponse)
    def reconciliation_page(request: Request, org: Optional[str] = None,
                            flash: Optional[str] = None, error: Optional[str] = None):
        with conn() as c:
            user = current_user(request, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, org)
            if not current_org:
                return RedirectResponse("/orgs/new", status_code=303)
            data = recon.overview(c, current_org["id"])
            can_decide = bool(security.require_role(
                c, user["id"], current_org["id"], "admin"))
            return render("reconciliation.html", user=user, csrf=user["csrf_token"],
                          org=current_org, recon=data, can_decide=can_decide,
                          flash=flash, error=error)

    @app.post("/reconciliation/candidates/{candidate_id}/decision")
    async def reconciliation_decide(request: Request, candidate_id: str):
        form = dict(await request.form())
        with conn() as c:
            user = guard(request, form, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, form.get("org"))
            if not security.require_role(c, user["id"], current_org["id"], "admin"):
                return RedirectResponse("/dashboard", status_code=303)
            approve = form.get("decision") == "approve"
            reason = str(form.get("reason", "")).strip()
            if len(reason) < 12:
                msg = "Reason must be at least 12 characters."
            else:
                try:
                    recon.decide(c, current_org["id"], candidate_id, user["email"],
                                 approve, reason)
                    c.commit()
                    msg = ("Marked as matched." if approve else "Marked as distinct.")
                except recon.ReconciliationError as exc:
                    msg = str(exc)
        return _flash_redirect(f"/reconciliation?org={current_org['id']}", msg)

    # -- JSON API ----------------------------------------------------------
    @app.get("/api/orgs/{org_id}/totals")
    def api_totals(request: Request, org_id: str):
        with conn() as c:
            user = current_user(request, c)
            if not user:
                return JSONResponse({"error": "unauthorized"}, status_code=401)
            if not security.require_role(c, user["id"], org_id, "member"):
                return JSONResponse({"error": "forbidden"}, status_code=403)
            return orchestrator.compute_totals(c, org_id)

    # -- password reset ----------------------------------------------------
    @app.get("/forgot-password", response_class=HTMLResponse)
    def forgot_password_page():
        return render("forgot_password.html", sent=False, error=None)

    @app.post("/forgot-password")
    def forgot_password(email: str = Form(...)):
        from .. import email as emailmod
        import hashlib, secrets as _sec
        email = email.strip().lower()
        with conn() as c:
            # Rate-limit: at most RESET_MAX_PER_WINDOW requests per email per window.
            key = hashlib.sha256(f"reset:{email}".encode()).hexdigest()
            attempts = c.execute(
                "SELECT COUNT(*) AS n FROM password_reset_tokens WHERE "
                "user_id IN (SELECT id FROM users WHERE email=?) AND created_at > ?",
                (email, time.time() - config.RESET_WINDOW_SECONDS)
            ).fetchone()["n"]
            if attempts >= config.RESET_MAX_PER_WINDOW:
                # Return the same "sent" page to avoid leaking rate-limit info.
                return render("forgot_password.html", sent=True, error=None)
            user = c.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
            if user:
                raw_token = _sec.token_urlsafe(32)
                tok_hash = hashlib.sha256(raw_token.encode()).hexdigest()
                now = time.time()
                c.execute(
                    "INSERT INTO password_reset_tokens (token_hash, user_id, created_at, expires_at) "
                    "VALUES (?,?,?,?)",
                    (tok_hash, user["id"], now, now + config.RESET_TOKEN_TTL))
                dbmod.audit(c, email, "auth.reset_requested", {})
                c.commit()
                emailmod.send_password_reset(email, raw_token)
            else:
                c.commit()  # no-op but keeps timing consistent
        # Always show "sent" — never confirm whether email exists.
        return render("forgot_password.html", sent=True, error=None)

    @app.get("/reset-password", response_class=HTMLResponse)
    def reset_password_page(token: Optional[str] = None):
        if not token:
            return RedirectResponse("/forgot-password", status_code=303)
        import hashlib
        with conn() as c:
            tok_hash = hashlib.sha256(token.encode()).hexdigest()
            row = c.execute(
                "SELECT * FROM password_reset_tokens WHERE token_hash=? AND used_at IS NULL "
                "AND expires_at > ?", (tok_hash, time.time())
            ).fetchone()
            if not row:
                return render("forgot_password.html", sent=False,
                              error="This reset link is invalid or has expired. Request a new one.")
        return render("reset_password.html", token=token, error=None)

    @app.post("/reset-password")
    def reset_password(token: str = Form(...), password: str = Form(...),
                       confirm_password: str = Form(...)):
        import hashlib
        if len(password) < 10:
            return render("reset_password.html", token=token,
                          error="Password must be at least 10 characters.")
        if password != confirm_password:
            return render("reset_password.html", token=token,
                          error="Passwords do not match.")
        tok_hash = hashlib.sha256(token.encode()).hexdigest()
        with conn() as c:
            row = c.execute(
                "SELECT * FROM password_reset_tokens WHERE token_hash=? AND used_at IS NULL "
                "AND expires_at > ?", (tok_hash, time.time())
            ).fetchone()
            if not row:
                return render("forgot_password.html", sent=False,
                              error="This reset link is invalid or has expired. Request a new one.")
            new_hash = security.hash_password(password)
            c.execute("UPDATE users SET password_hash=? WHERE id=?",
                      (new_hash, row["user_id"]))
            c.execute("UPDATE password_reset_tokens SET used_at=? WHERE token_hash=?",
                      (time.time(), tok_hash))
            # Invalidate all active sessions for this user (security: forces re-login).
            c.execute("DELETE FROM sessions WHERE user_id=?", (row["user_id"],))
            user_row = c.execute("SELECT email FROM users WHERE id=?",
                                 (row["user_id"],)).fetchone()
            dbmod.audit(c, user_row["email"], "auth.password_reset", {})
            c.commit()
        resp = RedirectResponse("/login", status_code=303)
        return _flash_redirect("/login", "Password updated. Please sign in with your new password.")

    # -- account settings --------------------------------------------------
    @app.get("/account", response_class=HTMLResponse)
    def account_page(request: Request, org: Optional[str] = None,
                     flash: Optional[str] = None, error: Optional[str] = None):
        with conn() as c:
            user = current_user(request, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, org)
            if not current_org:
                return RedirectResponse("/orgs/new", status_code=303)
            return render("account.html", user=user, csrf=user["csrf_token"],
                          org=current_org, flash=flash, error=error)

    @app.post("/account/profile")
    async def account_profile(request: Request):
        form = dict(await request.form())
        with conn() as c:
            user = guard(request, form, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, form.get("org"))
            new_name = str(form.get("display_name", "")).strip()
            new_email = str(form.get("email", "")).strip().lower()
            if not new_name:
                return render("account.html", user=user, csrf=user["csrf_token"],
                              org=current_org, flash=None, error="Name cannot be empty.")
            if not new_email:
                return render("account.html", user=user, csrf=user["csrf_token"],
                              org=current_org, flash=None, error="Email cannot be empty.")
            # Check email uniqueness if changed.
            if new_email != user["email"]:
                existing = c.execute(
                    "SELECT id FROM users WHERE email=? AND id!=?",
                    (new_email, user["id"])).fetchone()
                if existing:
                    return render("account.html", user=user, csrf=user["csrf_token"],
                                  org=current_org, flash=None,
                                  error="That email is already in use.")
            c.execute("UPDATE users SET display_name=?, email=? WHERE id=?",
                      (new_name, new_email, user["id"]))
            dbmod.audit(c, user["email"], "user.profile_updated",
                        {"new_email": new_email, "new_name": new_name})
            c.commit()
        return _flash_redirect(f"/account?org={current_org['id']}", "Profile updated.")

    @app.post("/account/password")
    async def account_change_password(request: Request):
        form = dict(await request.form())
        with conn() as c:
            user = guard(request, form, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, form.get("org"))
            cur_pw = str(form.get("current_password", ""))
            new_pw = str(form.get("new_password", ""))
            conf_pw = str(form.get("confirm_password", ""))
            full_user = c.execute("SELECT * FROM users WHERE id=?", (user["id"],)).fetchone()
            if not security.verify_password(cur_pw, full_user["password_hash"]):
                return render("account.html", user=user, csrf=user["csrf_token"],
                              org=current_org, flash=None, error="Current password is incorrect.")
            if len(new_pw) < 10:
                return render("account.html", user=user, csrf=user["csrf_token"],
                              org=current_org, flash=None,
                              error="New password must be at least 10 characters.")
            if new_pw != conf_pw:
                return render("account.html", user=user, csrf=user["csrf_token"],
                              org=current_org, flash=None, error="Passwords do not match.")
            c.execute("UPDATE users SET password_hash=? WHERE id=?",
                      (security.hash_password(new_pw), user["id"]))
            # Invalidate all other sessions (keeps current session alive).
            c.execute("DELETE FROM sessions WHERE user_id=? AND csrf_token!=?",
                      (user["id"], user["csrf_token"]))
            dbmod.audit(c, user["email"], "auth.password_changed", {})
            c.commit()
        return _flash_redirect(f"/account?org={current_org['id']}", "Password changed.")

    @app.post("/account/delete")
    async def account_delete(request: Request):
        """Permanently delete the account and all owned organizations/data."""
        form = dict(await request.form())
        with conn() as c:
            user = guard(request, form, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            confirm_email = str(form.get("confirm_email", "")).strip().lower()
            if confirm_email != user["email"]:
                current_org, _ = pick_org(c, user, form.get("org"))
                return render("account.html", user=user, csrf=user["csrf_token"],
                              org=current_org, flash=None,
                              error="Email did not match. Account not deleted.")
            # Delete all orgs this user owns, cascading related data.
            owned_orgs = c.execute(
                "SELECT id FROM organizations WHERE owner_id=?", (user["id"],)
            ).fetchall()
            for org_row in owned_orgs:
                oid = org_row["id"]
                # Delete in dependency order.
                # claimed_results → findings → runs → source_records → entities
                # → graph → connections → memberships → organization
                for finding in c.execute(
                        "SELECT id FROM findings WHERE org_id=?", (oid,)).fetchall():
                    c.execute("DELETE FROM claimed_results WHERE finding_id=?", (finding["id"],))
                c.execute("DELETE FROM findings WHERE org_id=?", (oid,))
                c.execute("DELETE FROM runs WHERE org_id=?", (oid,))
                c.execute("DELETE FROM entities WHERE org_id=?", (oid,))
                c.execute("DELETE FROM source_records WHERE org_id=?", (oid,))
                c.execute("DELETE FROM graph_nodes WHERE org_id=?", (oid,))
                c.execute("DELETE FROM graph_edges WHERE org_id=?", (oid,))
                c.execute("DELETE FROM economic_events WHERE org_id=?", (oid,))
                c.execute("DELETE FROM economic_aliases WHERE org_id=?", (oid,))
                c.execute("DELETE FROM reconciliation_candidates WHERE org_id=?", (oid,))
                c.execute("DELETE FROM economic_revisions WHERE org_id=?", (oid,))
                c.execute("DELETE FROM reconciliation_decisions WHERE org_id=?", (oid,))
                c.execute("DELETE FROM invitations WHERE org_id=?", (oid,))
                for conn_row in c.execute(
                        "SELECT id FROM connections WHERE org_id=?", (oid,)).fetchall():
                    c.execute("DELETE FROM connections WHERE id=?", (conn_row["id"],))
                c.execute("DELETE FROM memberships WHERE org_id=?", (oid,))
                c.execute("DELETE FROM organizations WHERE id=?", (oid,))
            # Also remove this user from orgs they're a member of (but don't own).
            c.execute("DELETE FROM memberships WHERE user_id=?", (user["id"],))
            c.execute("DELETE FROM sessions WHERE user_id=?", (user["id"],))
            c.execute("DELETE FROM password_reset_tokens WHERE user_id=?", (user["id"],))
            dbmod.audit(c, user["email"], "user.deleted", {"user_id": user["id"]})
            c.execute("DELETE FROM users WHERE id=?", (user["id"],))
            c.commit()
        resp = RedirectResponse("/login", status_code=303)
        resp.delete_cookie(COOKIE)
        return resp

    # -- team / invitations ------------------------------------------------
    @app.get("/team", response_class=HTMLResponse)
    def team_page(request: Request, org: Optional[str] = None,
                  flash: Optional[str] = None, error: Optional[str] = None):
        with conn() as c:
            user = current_user(request, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, org)
            if not current_org:
                return RedirectResponse("/orgs/new", status_code=303)
            members = c.execute(
                "SELECT u.id AS user_id, u.email, u.display_name, u.created_at, m.role "
                "FROM memberships m JOIN users u ON u.id = m.user_id "
                "WHERE m.org_id=? ORDER BY m.role DESC, u.created_at",
                (current_org["id"],)
            ).fetchall()
            can_manage = bool(security.require_role(
                c, user["id"], current_org["id"], "admin"))
            pending = []
            if can_manage:
                pending = c.execute(
                    "SELECT token_hash, email, role, expires_at FROM invitations "
                    "WHERE org_id=? AND accepted_at IS NULL AND expires_at>? ORDER BY email",
                    (current_org["id"], time.time())
                ).fetchall()
            return render("team.html", user=user, csrf=user["csrf_token"],
                          org=current_org, members=members,
                          can_manage=can_manage, pending=pending,
                          flash=flash, error=error)

    @app.post("/team/invite")
    async def team_invite(request: Request):
        from .. import email as emailmod
        import hashlib, secrets as _sec
        form = dict(await request.form())
        with conn() as c:
            user = guard(request, form, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, form.get("org"))
            if not security.require_role(c, user["id"], current_org["id"], "admin"):
                return RedirectResponse("/dashboard", status_code=303)
            invite_email = str(form.get("email", "")).strip().lower()
            role = str(form.get("role", "member"))
            if role not in ("member", "admin"):
                role = "member"
            if not invite_email:
                return _flash_redirect(f"/team?org={current_org['id']}", "Email is required.")
            # Already a member?
            already = c.execute(
                "SELECT m.role FROM memberships m JOIN users u ON u.id=m.user_id "
                "WHERE m.org_id=? AND u.email=?", (current_org["id"], invite_email)
            ).fetchone()
            if already:
                return _flash_redirect(f"/team?org={current_org['id']}",
                                       f"{invite_email} is already a team member.")
            # Revoke any existing pending invite for this email+org.
            c.execute("DELETE FROM invitations WHERE org_id=? AND email=? AND accepted_at IS NULL",
                      (current_org["id"], invite_email))
            raw_token = _sec.token_urlsafe(32)
            tok_hash = hashlib.sha256(raw_token.encode()).hexdigest()
            now = time.time()
            c.execute(
                "INSERT INTO invitations (token_hash, org_id, invited_by, email, role, "
                "created_at, expires_at) VALUES (?,?,?,?,?,?,?)",
                (tok_hash, current_org["id"], user["email"], invite_email, role,
                 now, now + 7 * 86400))
            dbmod.audit(c, user["email"], "team.invited",
                        {"email": invite_email, "role": role, "org_id": current_org["id"]})
            c.commit()
        sent, link = emailmod.send_invitation(
            invite_email, user["email"], current_org["name"], raw_token)
        if sent:
            msg = f"Invitation sent to {invite_email}."
        else:
            msg = f"Invitation created. Share this link: {link}"
        return _flash_redirect(f"/team?org={current_org['id']}", msg)

    @app.post("/team/{user_id}/remove")
    async def team_remove(request: Request, user_id: str):
        form = dict(await request.form())
        with conn() as c:
            user = guard(request, form, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, form.get("org"))
            if not security.require_role(c, user["id"], current_org["id"], "admin"):
                return RedirectResponse("/dashboard", status_code=303)
            if user_id == user["id"]:
                return _flash_redirect(f"/team?org={current_org['id']}",
                                       "You cannot remove yourself.")
            removed = c.execute("SELECT email FROM users WHERE id=?", (user_id,)).fetchone()
            c.execute("DELETE FROM memberships WHERE user_id=? AND org_id=?",
                      (user_id, current_org["id"]))
            dbmod.audit(c, user["email"], "team.removed",
                        {"removed_user_id": user_id,
                         "removed_email": removed["email"] if removed else ""})
            c.commit()
        return _flash_redirect(f"/team?org={current_org['id']}", "Member removed.")

    @app.post("/team/invite/{token_prefix}/revoke")
    async def team_invite_revoke(request: Request, token_prefix: str):
        form = dict(await request.form())
        with conn() as c:
            user = guard(request, form, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, form.get("org"))
            if not security.require_role(c, user["id"], current_org["id"], "admin"):
                return RedirectResponse("/dashboard", status_code=303)
            c.execute(
                "DELETE FROM invitations WHERE org_id=? AND token_hash LIKE ? AND accepted_at IS NULL",
                (current_org["id"], token_prefix + "%"))
            dbmod.audit(c, user["email"], "team.invite_revoked", {"token_prefix": token_prefix})
            c.commit()
        return _flash_redirect(f"/team?org={current_org['id']}", "Invitation revoked.")

    @app.get("/accept-invite", response_class=HTMLResponse)
    def accept_invite_page(token: Optional[str] = None):
        import hashlib
        if not token:
            return RedirectResponse("/login", status_code=303)
        tok_hash = hashlib.sha256(token.encode()).hexdigest()
        with conn() as c:
            inv = c.execute(
                "SELECT i.*, o.name AS org_name FROM invitations i "
                "JOIN organizations o ON o.id=i.org_id "
                "WHERE i.token_hash=? AND i.accepted_at IS NULL AND i.expires_at>?",
                (tok_hash, time.time())
            ).fetchone()
            if not inv:
                return render("accept_invite.html", error="This invitation link is invalid or has expired.",
                              token=token, org_name="", invite_email="", existing_user=False)
            existing = c.execute("SELECT id FROM users WHERE email=?",
                                 (inv["email"],)).fetchone()
        return render("accept_invite.html", error=None, token=token,
                      org_name=inv["org_name"], invite_email=inv["email"],
                      existing_user=bool(existing))

    @app.post("/accept-invite")
    async def accept_invite(request: Request):
        import hashlib
        form = dict(await request.form())
        token = str(form.get("token", ""))
        password = str(form.get("password", ""))
        display_name = str(form.get("display_name", "")).strip()
        email_in = str(form.get("email", "")).strip().lower()
        if not token:
            return RedirectResponse("/login", status_code=303)
        tok_hash = hashlib.sha256(token.encode()).hexdigest()
        with conn() as c:
            inv = c.execute(
                "SELECT i.*, o.name AS org_name FROM invitations i "
                "JOIN organizations o ON o.id=i.org_id "
                "WHERE i.token_hash=? AND i.accepted_at IS NULL AND i.expires_at>?",
                (tok_hash, time.time())
            ).fetchone()
            if not inv:
                return render("accept_invite.html",
                              error="This invitation link is invalid or has expired.",
                              token=token, org_name="", invite_email="", existing_user=False)
            existing_user = c.execute("SELECT * FROM users WHERE email=?",
                                      (inv["email"],)).fetchone()
            if existing_user:
                # Existing user: verify password to authenticate.
                stored = existing_user["password_hash"]
                if not security.verify_password(password, stored):
                    return render("accept_invite.html", error="Incorrect password.",
                                  token=token, org_name=inv["org_name"],
                                  invite_email=inv["email"], existing_user=True)
                user_id = existing_user["id"]
            else:
                # New user: create account.
                if len(password) < 10:
                    return render("accept_invite.html",
                                  error="Password must be at least 10 characters.",
                                  token=token, org_name=inv["org_name"],
                                  invite_email=inv["email"], existing_user=False)
                if not display_name:
                    return render("accept_invite.html", error="Name is required.",
                                  token=token, org_name=inv["org_name"],
                                  invite_email=inv["email"], existing_user=False)
                user_id = dbmod.new_id("user_")
                c.execute(
                    "INSERT INTO users (id, email, display_name, password_hash, is_owner, created_at) "
                    "VALUES (?,?,?,?,0,?)",
                    (user_id, inv["email"], display_name,
                     security.hash_password(password), time.time()))
            # Add membership (idempotent: ignore if already a member).
            existing_mem = c.execute(
                "SELECT role FROM memberships WHERE user_id=? AND org_id=?",
                (user_id, inv["org_id"])
            ).fetchone()
            if not existing_mem:
                c.execute("INSERT INTO memberships (user_id, org_id, role) VALUES (?,?,?)",
                          (user_id, inv["org_id"], inv["role"]))
            c.execute("UPDATE invitations SET accepted_at=? WHERE token_hash=?",
                      (time.time(), tok_hash))
            dbmod.audit(c, inv["email"], "team.invite_accepted",
                        {"org_id": inv["org_id"], "role": inv["role"]})
            token_val, _ = security.create_session(c, user_id)
            c.commit()
        resp = RedirectResponse(f"/dashboard?org={inv['org_id']}", status_code=303)
        resp.set_cookie(COOKIE, token_val, httponly=True, samesite="lax",
                        secure=config.COOKIE_SECURE,
                        max_age=config.SESSION_TTL_HOURS * 3600)
        return resp

    # -- static legal pages ------------------------------------------------
    @app.get("/terms", response_class=HTMLResponse)
    def terms():
        return render("terms.html")

    @app.get("/privacy", response_class=HTMLResponse)
    def privacy():
        return render("privacy.html")

    # -- how-to guide (post-signup) ---------------------------------------
    @app.get("/guide", response_class=HTMLResponse)
    def guide_page(request: Request, org: Optional[str] = None,
                   flash: Optional[str] = None, error: Optional[str] = None):
        with conn() as c:
            user = current_user(request, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, org)
            if not current_org:
                return RedirectResponse("/orgs/new", status_code=303)
            return render("guide.html", user=user, csrf=user["csrf_token"],
                          org=current_org, flash=flash, error=error)

    @app.get("/guide/pdf")
    def guide_pdf(request: Request):
        with conn() as c:
            user = current_user(request, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
        pdf_path = Path(__file__).parent / "FIND_MY_MONEY_Complete_Guide.pdf"
        if not pdf_path.exists():
            return RedirectResponse("/guide", status_code=303)
        return FileResponse(
            str(pdf_path), media_type="application/pdf",
            filename="How_to_Use_FIND_MY_MONEY_Complete_Guide.pdf")


    # -- sample data (v1.2) -------------------------------------------------
    @app.post("/connections/sample")
    async def connection_sample(request: Request):
        form = dict(await request.form())
        with conn() as c:
            user = guard(request, form, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, form.get("org"))
            if not current_org or not security.require_role(
                    c, user["id"], current_org["id"], "admin"):
                return RedirectResponse("/dashboard", status_code=303)
            existing = c.execute(
                "SELECT COUNT(*) AS n FROM connections WHERE org_id = ? AND name LIKE 'Sample %'",
                (current_org["id"],)).fetchone()["n"]
            if existing:
                return _flash_redirect(
                    f"/connections?org={current_org['id']}",
                    "Sample data is already loaded for this organization.")
            from pathlib import Path as _P
            fixtures = _P(__file__).resolve().parent.parent.parent / "fixtures"
            added = 0
            for entity in ("invoice", "payment", "expense", "subscription",
                           "lead", "opportunity", "contract", "product"):
                path = fixtures / ({"opportunity": "opportunities"}.get(entity, entity + "s") + ".csv")
                if not path.exists():
                    continue
                cid = dbmod.new_id("conn_")
                cfg = {"entity": entity,
                       "csv_text": path.read_text(encoding="utf-8")}
                c.execute(
                    "INSERT INTO connections (id, org_id, name, source_system, kind, "
                    "config_json, status, created_at) VALUES (?,?,?, 'csv', 'accounting', ?, 'never', ?)",
                    (cid, current_org["id"], f"Sample · {path.stem}",
                     json.dumps(crypto_vault.encrypt_config(cfg)), time.time()))
                added += 1
            dbmod.audit(c, user["email"], "connection.sample_load",
                        {"org_id": current_org["id"], "connections": added})
            c.commit()
        return _flash_redirect(
            f"/dashboard?org={current_org['id']}",
            f"Sample data loaded ({added} files). Press FIND MONEY to see it work.")

    # -- data export (v1.2) ---------------------------------------------------
    @app.get("/orgs/{org_id}/export")
    def org_export(request: Request, org_id: str):
        with conn() as c:
            user = current_user(request, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            if not security.require_role(c, user["id"], org_id, "member"):
                return RedirectResponse("/dashboard", status_code=303)
            org = c.execute("SELECT * FROM organizations WHERE id = ?",
                            (org_id,)).fetchone()
            if not org:
                return RedirectResponse("/dashboard", status_code=303)

            def rows(sql, args=(org_id,)):
                return [dict(r) for r in c.execute(sql, args).fetchall()]

            conns = rows("SELECT id, name, source_system, kind, status, "
                         "last_sync_at, created_at FROM connections WHERE org_id = ?")
            payload = {
                "exported_at": datetime.now(timezone.utc).isoformat(),
                "organization": dict(org),
                "connections": conns,
                "entities": rows("SELECT * FROM entities WHERE org_id = ?"),
                "findings": rows("SELECT * FROM findings WHERE org_id = ?"),
                "claimed_results": rows("SELECT * FROM claimed_results WHERE org_id = ?"),
                "runs": rows("SELECT id, started_at, finished_at, status, totals_json, "
                             "summary FROM runs WHERE org_id = ?"),
            }
            dbmod.audit(c, user["email"], "org.export", {"org_id": org_id})
            c.commit()
        from fastapi.responses import Response as _Resp
        return _Resp(
            json.dumps(payload, indent=2, default=str),
            media_type="application/json",
            headers={"Content-Disposition":
                     f'attachment; filename="find-my-money-export-{org_id}.json"'})

    # -- billing -----------------------------------------------------------
    @app.get("/billing", response_class=HTMLResponse)
    def billing_page(request: Request, org: Optional[str] = None,
                     flash: Optional[str] = None, error: Optional[str] = None):
        with conn() as c:
            user = current_user(request, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, org)
            if not current_org:
                return RedirectResponse("/orgs/new", status_code=303)
            from .. import billing as billingmod
            billingmod.ensure_billing_schema(c)
            sub = billingmod.get_subscription_status(c, current_org["id"])
            configured = billingmod.is_configured()
            return render("billing.html", user=user, csrf=user["csrf_token"],
                          org=current_org, sub=sub, configured=configured,
                          flash=flash, error=error)

    @app.post("/billing/checkout")
    async def billing_checkout(request: Request):
        form = dict(await request.form())
        with conn() as c:
            user = guard(request, form, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, form.get("org"))
            if not current_org:
                return RedirectResponse("/orgs/new", status_code=303)
            if not security.require_role(c, user["id"], current_org["id"], "admin"):
                return _flash_redirect(
                    f"/billing?org={current_org['id']}",
                    "Only an organization admin can manage billing.")
            from .. import billing as billingmod
            if not billingmod.is_configured():
                return _flash_redirect(
                    f"/billing?org={current_org['id']}",
                    "Billing is not yet configured. Contact hello@java1kind.xyz to subscribe.")
            try:
                url = billingmod.create_checkout_session(
                    c, current_org["id"], user["email"],
                    current_org["name"])
                c.commit()
            except Exception as exc:
                logger.exception("billing.checkout_error: %s", exc)
                return _flash_redirect(
                    f"/billing?org={current_org['id']}",
                    "Could not start checkout — please try again or contact hello@java1kind.xyz")
        return RedirectResponse(url, status_code=303)

    @app.post("/billing/portal")
    async def billing_portal(request: Request):
        form = dict(await request.form())
        with conn() as c:
            user = guard(request, form, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, form.get("org"))
            if not current_org or not security.require_role(
                    c, user["id"], current_org["id"], "admin"):
                return _flash_redirect(
                    f"/billing?org={current_org['id'] if current_org else ''}",
                    "Only an organization admin can manage billing.")
            from .. import billing as billingmod
            try:
                url = billingmod.create_portal_session(c, current_org["id"])
            except Exception as exc:
                logger.exception("billing.portal_error: %s", exc)
                return _flash_redirect(
                    f"/billing?org={current_org['id']}",
                    "Could not open the billing portal — please try again or contact hello@java1kind.xyz")
        return RedirectResponse(url, status_code=303)

    @app.get("/billing/success", response_class=HTMLResponse)
    def billing_success(request: Request, org: Optional[str] = None,
                        session_id: Optional[str] = None):
        with conn() as c:
            user = current_user(request, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, org)
            return render("billing_success.html", user=user, csrf=user["csrf_token"],
                          org=current_org)

    @app.get("/billing/cancel", response_class=HTMLResponse)
    def billing_cancel(request: Request, org: Optional[str] = None):
        with conn() as c:
            user = current_user(request, c)
            if not user:
                return RedirectResponse("/login", status_code=303)
            current_org, _ = pick_org(c, user, org)
            return _flash_redirect(
                f"/billing?org={current_org['id'] if current_org else ''}",
                "Checkout was cancelled. No charge was made.")

    @app.post("/webhooks/stripe")
    async def stripe_webhook(request: Request):
        """Stripe webhook endpoint — verify signature, process event."""
        payload = await request.body()
        sig = request.headers.get("stripe-signature", "")
        with conn() as c:
            from .. import billing as billingmod
            try:
                result = billingmod.handle_webhook(c, payload, sig)
                c.commit()
                return JSONResponse(result)
            except ValueError as exc:
                logger.warning("billing.webhook_bad_sig", extra={"error": str(exc)})
                return JSONResponse({"error": "invalid signature"}, status_code=400)
            except billingmod.BillingNotConfigured as exc:
                return JSONResponse({"error": str(exc)}, status_code=503)

    # -- error handlers ----------------------------------------------------
    @app.exception_handler(404)
    async def not_found(request: Request, exc):
        return HTMLResponse(env.get_template("404.html").render(), status_code=404)

    @app.exception_handler(500)
    async def server_error(request: Request, exc):
        logger.error("fmm.500", extra={"path": str(request.url), "error": str(exc)})
        return HTMLResponse(env.get_template("500.html").render(), status_code=500)

    # -- JSON API ----------------------------------------------------------
    @app.get("/api/orgs/{org_id}/totals")
    def api_totals(request: Request, org_id: str):
        with conn() as c:
            user = current_user(request, c)
            if not user:
                return JSONResponse({"error": "unauthorized"}, status_code=401)
            if not security.require_role(c, user["id"], org_id, "member"):
                return JSONResponse({"error": "forbidden"}, status_code=403)
            return orchestrator.compute_totals(c, org_id)


    return app


app = create_app()


def main() -> None:
    import uvicorn
    uvicorn.run("app.web.app:app", host=config.HOST, port=config.PORT, reload=False)


if __name__ == "__main__":
    main()
