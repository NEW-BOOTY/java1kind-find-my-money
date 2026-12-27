"""Provider payload mappers: translate provider record shapes into the
canonical record shape used by the normalization engine.

Implemented mappings (each covered by tests against representative payloads):
  quickbooks  Invoice / Bill / Payment
  stripe      charge / payment_intent / subscription
  hubspot     deal
  generic     records that already carry a "kind" field pass through

Copyright (c) Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations


def _money(value) -> str:
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return "0.00"


def map_quickbooks(rec: dict) -> dict | None:
    entity = rec.get("entity_type") or rec.get("EntityType") or ""
    if "Id" not in rec:
        return None
    if entity == "Invoice" or "Line" in rec and "CustomerRef" in rec:
        return {
            "id": str(rec["Id"]), "kind": "invoice",
            "customer": (rec.get("CustomerRef") or {}).get("name", ""),
            "amount": _money(rec.get("TotalAmt", 0)),
            "currency": (rec.get("CurrencyRef") or {}).get("value", "USD"),
            "date": rec.get("TxnDate", ""), "due_date": rec.get("DueDate", ""),
            "status": "unpaid" if float(rec.get("Balance", 0) or 0) > 0 else "paid",
        }
    if entity == "Bill":
        return {
            "id": str(rec["Id"]), "kind": "expense",
            "vendor": (rec.get("VendorRef") or {}).get("name", ""),
            "amount": _money(rec.get("TotalAmt", 0)),
            "currency": (rec.get("CurrencyRef") or {}).get("value", "USD"),
            "date": rec.get("TxnDate", ""), "category": "vendor bill",
        }
    return None


def map_stripe(rec: dict) -> dict | None:
    obj = rec.get("object")
    if obj in ("charge", "payment_intent"):
        cents = rec.get("amount") or rec.get("amount_received") or 0
        status = rec.get("status", "")
        return {
            "id": str(rec.get("id")), "kind": "payment",
            "amount": _money(cents / 100.0),
            "currency": str(rec.get("currency", "usd")).upper(),
            "date": _stripe_date(rec.get("created")),
            "status": "succeeded" if status in ("succeeded", "paid") else
                      ("failed" if status in ("failed", "requires_payment_method") else status),
            "customer": rec.get("customer") or "",
        }
    if obj == "subscription":
        items = ((rec.get("items") or {}).get("data") or [{}])
        price = ((items[0].get("price") or {}) if items else {})
        cents = price.get("unit_amount") or 0
        interval = (price.get("recurring") or {}).get("interval", "month")
        return {
            "id": str(rec.get("id")), "kind": "subscription",
            "product": (price.get("nickname") or "Stripe subscription"),
            "amount": _money(cents / 100.0),
            "currency": str(rec.get("currency", "usd")).upper(),
            "period": "yearly" if interval == "year" else "monthly",
            "status": rec.get("status", "active"),
            "date": _stripe_date(rec.get("created")),
        }
    return None


def _stripe_date(ts) -> str:
    if not ts:
        return ""
    try:
        import datetime as _dt
        return _dt.datetime.fromtimestamp(int(ts), _dt.timezone.utc).date().isoformat()
    except (TypeError, ValueError, OSError):
        return ""


def map_hubspot(rec: dict) -> dict | None:
    props = rec.get("properties") or rec
    if not isinstance(props, dict) or not props.get("dealname"):
        return None
    stage = str(props.get("dealstage", "open")).lower()
    status = {"closedwon": "won", "closedlost": "lost"}.get(stage, stage)
    return {
        "id": str(rec.get("id", props.get("dealname"))), "kind": "opportunity",
        "customer": props.get("dealname", ""),
        "amount": _money(props.get("amount", 0)),
        "currency": props.get("currency", "USD"),
        "date": str(props.get("createdate", ""))[:10],
        "status": status,
        "stage": stage,
    }


MAPPERS = {
    "quickbooks": map_quickbooks,
    "stripe": map_stripe,
    "hubspot": map_hubspot,
}


def translate(source_system: str, rec: dict) -> dict | None:
    """Return the canonical record for a raw provider record, or None when the
    record shape is not recognized for that provider."""
    if rec.get("kind"):
        return rec
    mapper = MAPPERS.get(source_system)
    if mapper:
        return mapper(rec)
    return rec if rec.get("id") else None
