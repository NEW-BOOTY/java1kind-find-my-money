"""Stripe billing integration for FIND MY MONEY™.

Handles subscription lifecycle: checkout session creation, webhook processing,
subscription status tracking, and customer portal access.

All calls are gated behind config.STRIPE_SECRET_KEY — when unset the module
is safe to import but all API calls raise BillingNotConfigured.

Pilot pricing:
  Product: FIND MY MONEY™ Pilot
  Price:   $128 / month (USD), recurring
  Trial:   14 days free in-app from organization creation, no credit card
           required. After the trial (and after the 90-day pilot window) the
           subscription continues at $128/month unless cancelled; any price
           change is announced at least 30 days in advance. If a customer's
           first run shows less than $128 in actionable findings, their first
           paid month is free (applied as a coupon by the operator).

Transports (v1.2.1):
  1. Connector-helper mode (used on the JAVA1KIND VM): when
     FMM_STRIPE_HELPER points at a connector helper (stripe_api.py), all
     API calls go through it — the secret key never lives in this app's
     environment. Helper responses with livemode=true are refused UNLESS
     FMM_STRIPE_ALLOW_LIVE=1. Since 2026-11-19 the helper is
     custom.stripe-java1kind (consolidated LIVE account
     acct_1UdhL3RaGs0uOYmY) and FMM_STRIPE_ALLOW_LIVE=1 is set in the
     billing env under explicit owner authorization (Stripe
     consolidation). Before 2026-11-19 it was custom.stripe, test-mode.
  2. Direct-key mode (standard hosting): STRIPE_SECRET_KEY is used with
     the stripe SDK as before.

Environment variables:
  FMM_STRIPE_HELPER       path to stripe_api.py (helper transport)
  FMM_STRIPE_ALLOW_LIVE   "1" permits livemode objects via the helper
                          (owner-authorized 2026-11-19; default refuses)
  STRIPE_SECRET_KEY       sk_live_... or sk_test_... (required to process payments)
  STRIPE_WEBHOOK_SECRET   whsec_... (required to verify webhook signatures)
  STRIPE_PRICE_ID         price_... (the $128/mo price object ID in your Stripe account)
  STRIPE_SUCCESS_URL      redirect after successful checkout (default: /billing/success)
  STRIPE_CANCEL_URL       redirect after cancelled checkout  (default: /billing/cancel)

Do not activate live billing without explicit owner authorization.
(Live billing WAS authorized by the owner on 2026-11-19 for the
consolidated account acct_1UdhL3RaGs0uOYmY; see FMM_STRIPE_ALLOW_LIVE.)
Copyright © Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import time
from typing import Optional

from . import config, db as dbmod

logger = logging.getLogger("fmm.billing")

# ---------------------------------------------------------------------------
# Configuration helpers
# ---------------------------------------------------------------------------

def _stripe_key() -> str:
    return os.environ.get("STRIPE_SECRET_KEY", "")


def _webhook_secret() -> str:
    return os.environ.get("STRIPE_WEBHOOK_SECRET", "")


def _price_id() -> str:
    return os.environ.get("STRIPE_PRICE_ID", "")


def _success_url() -> str:
    base = os.environ.get("FMM_BASE_URL", config.APP_BASE_URL)
    return os.environ.get("STRIPE_SUCCESS_URL", f"{base}/billing/success")


def _cancel_url() -> str:
    base = os.environ.get("FMM_BASE_URL", config.APP_BASE_URL)
    return os.environ.get("STRIPE_CANCEL_URL", f"{base}/billing/cancel")


def _helper_path() -> str:
    return os.environ.get("FMM_STRIPE_HELPER", "")


def _helper_mode() -> bool:
    return bool(_helper_path()) and not _stripe_key()


def is_configured() -> bool:
    """True when a Stripe transport and the pilot price are present."""
    return bool(_price_id() and (_stripe_key() or _helper_path()))


class BillingNotConfigured(Exception):
    """Raised when Stripe env vars are not set."""


def _stripe():
    """Return the stripe module, pre-configured with the secret key."""
    if not _stripe_key():
        raise BillingNotConfigured(
            "STRIPE_SECRET_KEY is not set. Add it to your environment to enable billing.")
    import stripe as _s
    _s.api_key = _stripe_key()
    return _s


# ---------------------------------------------------------------------------
# Connector-helper transport (test mode; Sentinel pattern)
# ---------------------------------------------------------------------------

def _live_allowed() -> bool:
    """True only when the owner has explicitly enabled live billing.

    Live billing was authorized by the owner on 2026-11-19 as part of the
    Stripe consolidation to account acct_1UdhL3RaGs0uOYmY. Without
    FMM_STRIPE_ALLOW_LIVE=1 the helper transport stays test-mode only.
    """
    return os.environ.get("FMM_STRIPE_ALLOW_LIVE", "") == "1"


def _assert_test_mode(obj, depth=0):
    """Refuse any Stripe object that is not test-mode (livemode=true),
    unless live billing has been explicitly enabled by the owner."""
    if _live_allowed():
        return
    if depth > 8:
        return
    if isinstance(obj, dict):
        if obj.get("livemode") is True:
            raise RuntimeError(
                "REFUSED: Stripe returned a livemode object via the "
                "connector helper, which is test-mode only.")
        for v in obj.values():
            _assert_test_mode(v, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            _assert_test_mode(v, depth + 1)


def _api(method: str, path: str, params: dict | None = None) -> dict:
    """One Stripe API call via the connector helper. Returns parsed JSON."""
    import json as _json
    import subprocess
    cmd = ["python3", _helper_path(), method.upper(), path] + [
        f"{k}={v}" for k, v in (params or {}).items()]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("Stripe API call timed out.") from exc
    if proc.returncode != 0:
        raise RuntimeError(f"Stripe API error: {(proc.stderr or proc.stdout)[:300]}")
    try:
        data = _json.loads(proc.stdout)
    except ValueError as exc:
        raise RuntimeError("Stripe API returned unparseable output.") from exc
    if isinstance(data, dict) and data.get("error"):
        raise RuntimeError(f"Stripe API error: {str(data['error'])[:300]}")
    _assert_test_mode(data)
    return data


def _verify_webhook_signature(payload: bytes, sig_header: str, secret: str,
                              tolerance: int = 300) -> dict:
    """Stdlib Stripe webhook verification (helper mode has no SDK key).

    Stripe signs f"{timestamp}.{payload}" with HMAC-SHA256 and sends
    "t=<ts>,v1=<hex>" in the Stripe-Signature header.
    """
    import hashlib
    import hmac as _hmac
    import json as _json
    ts, sigs = None, []
    for part in (sig_header or "").split(","):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        if k.strip() == "t":
            ts = v.strip()
        elif k.strip() == "v1":
            sigs.append(v.strip())
    if not ts or not sigs:
        raise ValueError("Webhook signature verification failed: malformed header")
    if abs(time.time() - int(ts)) > tolerance:
        raise ValueError("Webhook signature verification failed: timestamp outside tolerance")
    signed = f"{ts}.".encode() + payload
    expected = _hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    if not any(_hmac.compare_digest(expected, sig) for sig in sigs):
        raise ValueError("Webhook signature verification failed: no matching v1 signature")
    return _json.loads(payload)


# ---------------------------------------------------------------------------
# Schema (added to existing DB on first billing call)
# ---------------------------------------------------------------------------

BILLING_SCHEMA = """
CREATE TABLE IF NOT EXISTS stripe_customers (
    org_id      TEXT PRIMARY KEY REFERENCES organizations(id),
    customer_id TEXT NOT NULL UNIQUE,
    created_at  REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS subscriptions (
    id                  TEXT PRIMARY KEY,         -- Stripe subscription ID
    org_id              TEXT NOT NULL REFERENCES organizations(id),
    customer_id         TEXT NOT NULL,
    status              TEXT NOT NULL,            -- active | past_due | canceled | trialing | ...
    price_id            TEXT NOT NULL,
    current_period_end  REAL,                     -- Unix timestamp
    cancel_at_period_end INTEGER NOT NULL DEFAULT 0,
    created_at          REAL NOT NULL,
    updated_at          REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_subs_org ON subscriptions(org_id, status);
CREATE TABLE IF NOT EXISTS billing_events (
    id          TEXT PRIMARY KEY,                 -- Stripe event ID (idempotency)
    type        TEXT NOT NULL,
    org_id      TEXT,
    data_json   TEXT NOT NULL DEFAULT '{}',
    received_at REAL NOT NULL
);
"""


def ensure_billing_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(BILLING_SCHEMA)
    conn.commit()


# ---------------------------------------------------------------------------
# Customer management
# ---------------------------------------------------------------------------

def get_or_create_customer(conn: sqlite3.Connection, org_id: str,
                            user_email: str, org_name: str) -> str:
    """Return (or create) the Stripe customer ID for this org."""
    ensure_billing_schema(conn)
    row = conn.execute(
        "SELECT customer_id FROM stripe_customers WHERE org_id = ?", (org_id,)
    ).fetchone()
    if row:
        return row["customer_id"]

    if _helper_mode():
        customer = _api("POST", "/v1/customers", {
            "email": user_email,
            "name": org_name,
            "metadata[org_id]": org_id,
            "metadata[source]": "findmoney.java1kind.xyz",
        })
        customer_id = customer["id"]
    else:
        s = _stripe()
        customer = s.Customer.create(
            email=user_email,
            name=org_name,
            metadata={"org_id": org_id, "source": "findmoney.java1kind.xyz"},
        )
        customer_id = customer.id
    conn.execute(
        "INSERT INTO stripe_customers (org_id, customer_id, created_at) VALUES (?,?,?)",
        (org_id, customer_id, time.time()),
    )
    conn.commit()
    logger.info("billing.customer_created", extra={"org_id": org_id, "customer_id": customer_id})
    return customer_id


# ---------------------------------------------------------------------------
# Checkout
# ---------------------------------------------------------------------------

def create_checkout_session(conn: sqlite3.Connection, org_id: str,
                             user_email: str, org_name: str) -> str:
    """Create a Stripe Checkout Session and return its URL."""
    if not is_configured():
        raise BillingNotConfigured("Stripe is not configured.")
    ensure_billing_schema(conn)

    customer_id = get_or_create_customer(conn, org_id, user_email, org_name)
    if _helper_mode():
        session = _api("POST", "/v1/checkout/sessions", {
            "customer": customer_id,
            "line_items[0][price]": _price_id(),
            "line_items[0][quantity]": "1",
            "mode": "subscription",
            "success_url": _success_url() + "?session_id={CHECKOUT_SESSION_ID}",
            "cancel_url": _cancel_url(),
            "metadata[org_id]": org_id,
            "subscription_data[metadata][org_id]": org_id,
            "allow_promotion_codes": "true",
        })
        logger.info("billing.checkout_created",
                    extra={"org_id": org_id, "session_id": session["id"]})
        return session["url"]

    s = _stripe()
    session = s.checkout.Session.create(
        customer=customer_id,
        line_items=[{"price": _price_id(), "quantity": 1}],
        mode="subscription",
        success_url=_success_url() + "?session_id={CHECKOUT_SESSION_ID}",
        cancel_url=_cancel_url(),
        metadata={"org_id": org_id},
        subscription_data={
            "metadata": {"org_id": org_id},
        },
        allow_promotion_codes=True,
    )
    logger.info("billing.checkout_created", extra={"org_id": org_id, "session_id": session.id})
    return session.url


# ---------------------------------------------------------------------------
# Customer portal (self-serve subscription management)
# ---------------------------------------------------------------------------

def create_portal_session(conn: sqlite3.Connection, org_id: str) -> str:
    """Create a Stripe Customer Portal session URL for self-serve management."""
    ensure_billing_schema(conn)
    row = conn.execute(
        "SELECT customer_id FROM stripe_customers WHERE org_id = ?", (org_id,)
    ).fetchone()
    if not row:
        raise BillingNotConfigured("No billing account found for this organization.")

    base = os.environ.get("FMM_BASE_URL", config.APP_BASE_URL)
    if _helper_mode():
        session = _api("POST", "/v1/billing_portal/sessions", {
            "customer": row["customer_id"],
            "return_url": f"{base}/billing",
        })
        return session["url"]
    s = _stripe()
    session = s.billing_portal.Session.create(
        customer=row["customer_id"],
        return_url=f"{base}/billing",
    )
    return session.url


# ---------------------------------------------------------------------------
# Subscription status
# ---------------------------------------------------------------------------

def get_subscription_status(conn: sqlite3.Connection, org_id: str) -> Optional[dict]:
    """Return the most recent subscription record for this org, or None."""
    ensure_billing_schema(conn)
    row = conn.execute(
        "SELECT * FROM subscriptions WHERE org_id = ? ORDER BY created_at DESC LIMIT 1",
        (org_id,),
    ).fetchone()
    if not row:
        return None
    return dict(row)


def has_active_subscription(conn: sqlite3.Connection, org_id: str) -> bool:
    """True if the org has an active or trialing subscription."""
    sub = get_subscription_status(conn, org_id)
    if not sub:
        return False
    return sub["status"] in ("active", "trialing")


TRIAL_DAYS = int(os.environ.get("FMM_TRIAL_DAYS", "14"))


def access_state(conn: sqlite3.Connection, org) -> tuple[bool, str]:
    """Decide whether an org may run FIND MONEY. Returns (allowed, state).

    States: "active" (paid), "trial" (inside the free trial window),
    "expired" (trial over, no subscription — blocked when billing is
    configured), "unconfigured" (Stripe not set up by the operator —
    access allowed, billing page explains; a deployment that sells must
    configure Stripe, at which point the gate is fully enforced).
    """
    if has_active_subscription(conn, org["id"]):
        return True, "active"
    trial_ends = float(org["created_at"]) + TRIAL_DAYS * 86400
    if time.time() < trial_ends:
        return True, "trial"
    if not is_configured():
        return True, "unconfigured"
    return False, "expired"


# ---------------------------------------------------------------------------
# Webhook handler
# ---------------------------------------------------------------------------

def handle_webhook(conn: sqlite3.Connection, payload: bytes, sig_header: str) -> dict:
    """Verify and process a Stripe webhook event. Returns {"status": "ok"} or raises."""
    secret = _webhook_secret()

    if not secret:
        raise BillingNotConfigured("STRIPE_WEBHOOK_SECRET is not set.")

    if _helper_mode():
        event = _verify_webhook_signature(payload, sig_header, secret)
    else:
        s = _stripe()
        try:
            sdk_event = s.Webhook.construct_event(payload, sig_header, secret)
        except s.error.SignatureVerificationError as exc:
            raise ValueError(f"Webhook signature verification failed: {exc}") from exc
        event = sdk_event.to_dict()

    ensure_billing_schema(conn)

    # Idempotency: skip already-processed events.
    existing = conn.execute(
        "SELECT id FROM billing_events WHERE id = ?", (event["id"],)
    ).fetchone()
    if existing:
        return {"status": "ok", "note": "already processed"}

    event_type = event["type"]
    data = event["data"]["object"]
    org_id = (data.get("metadata") or {}).get("org_id") or \
              _org_id_from_customer(conn, data.get("customer"))

    # Store a minimal audit record only (v1.2): event id/type + object id.
    # v1.1 persisted the full Stripe payload, which can carry customer
    # emails and payment details the product does not need at rest.
    import json
    conn.execute(
        "INSERT INTO billing_events (id, type, org_id, data_json, received_at) VALUES (?,?,?,?,?)",
        (event["id"], event_type, org_id,
         json.dumps({"object_id": data.get("id"), "customer": data.get("customer")}, default=str),
         time.time()),
    )

    # Handle subscription lifecycle events.
    if event_type in (
        "customer.subscription.created",
        "customer.subscription.updated",
        "customer.subscription.deleted",
    ):
        _upsert_subscription(conn, org_id, data)

    elif event_type == "invoice.payment_failed":
        _handle_payment_failed(conn, org_id, data)

    elif event_type == "invoice.paid":
        _handle_invoice_paid(conn, org_id, data)

    conn.commit()
    logger.info("billing.webhook_processed",
                extra={"event_id": event["id"], "type": event_type, "org_id": org_id})
    return {"status": "ok"}


def _org_id_from_customer(conn: sqlite3.Connection, customer_id: Optional[str]) -> Optional[str]:
    if not customer_id:
        return None
    row = conn.execute(
        "SELECT org_id FROM stripe_customers WHERE customer_id = ?", (customer_id,)
    ).fetchone()
    return row["org_id"] if row else None


def _upsert_subscription(conn: sqlite3.Connection, org_id: Optional[str], data) -> None:
    # v1.2 fix: v1.1 returned early when org_id was missing from metadata,
    # before the customer->org fallback below could run — metadata-less
    # subscription events were silently dropped.
    if not org_id and data.get("customer"):
        org_id = _org_id_from_customer(conn, data["customer"])
    if not org_id:
        return

    price_id = ""
    items = data.get("items") or {}
    item_data = (items.get("data") or [{}])
    if item_data:
        price_id = (item_data[0].get("price") or {}).get("id", "")

    now = time.time()
    conn.execute(
        "INSERT INTO subscriptions (id, org_id, customer_id, status, price_id, "
        "current_period_end, cancel_at_period_end, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(id) DO UPDATE SET "
        "status=excluded.status, current_period_end=excluded.current_period_end, "
        "cancel_at_period_end=excluded.cancel_at_period_end, updated_at=excluded.updated_at",
        (
            data["id"], org_id, data.get("customer", ""),
            data.get("status", "unknown"), price_id,
            data.get("current_period_end"), int(data.get("cancel_at_period_end") or 0),
            now, now,
        ),
    )
    if org_id:
        dbmod.audit(conn, "stripe.webhook", f"billing.subscription_{data.get('status', 'update')}",
                    {"subscription_id": data["id"], "org_id": org_id})


def _handle_payment_failed(conn: sqlite3.Connection, org_id: Optional[str], data) -> None:
    if not org_id:
        return
    logger.warning("billing.payment_failed",
                   extra={"org_id": org_id, "invoice_id": data.get("id")})
    dbmod.audit(conn, "stripe.webhook", "billing.payment_failed",
                {"org_id": org_id, "invoice_id": data.get("id"),
                 "amount_due": data.get("amount_due")})


def _handle_invoice_paid(conn: sqlite3.Connection, org_id: Optional[str], data) -> None:
    if not org_id:
        return
    dbmod.audit(conn, "stripe.webhook", "billing.invoice_paid",
                {"org_id": org_id, "invoice_id": data.get("id"),
                 "amount_paid": data.get("amount_paid")})
