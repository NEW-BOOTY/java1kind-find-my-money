"""Opportunity Engine: growth findings (upsell/cross-sell, renewals).

Copyright (c) Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import date

from .detectors import _d, _entities, _evidence, _finding, _payload


def detect_renewals(conn, org_id, today: date) -> dict:
    rows = _entities(conn, org_id, "contract")
    if not rows:
        return {"findings": [], "status": "insufficient_evidence",
                "reason": "no contracts in the connected records"}
    findings = []
    for r in rows:
        if (r["status"] or "active") not in ("active", ""):
            continue
        end = _d(r["due_date"])
        if not end:
            continue
        days_left = (end - today).days
        if 0 <= days_left <= 45:
            customer = r["counterparty"] or "Customer"
            ev = _evidence(conn, [r], {"renews_at": end.isoformat(), "days_left": days_left})
            findings.append(_finding(
                "renewals", "revenue_recovery",
                f"Secure renewal from {customer}",
                f"Contract renews in {days_left} days; an unworked renewal is a churn coin-flip.",
                r["currency"] or "USD", r["amount"] or 0, 0.50, "medium", 1,
                max(days_left, 1), ev))
    if not findings:
        return {"findings": [], "status": "ok", "reason": "no renewals due within 45 days"}
    return {"findings": findings, "status": "ok", "reason": ""}


def detect_upsell_cross_sell(conn, org_id, today: date) -> dict:
    products = _entities(conn, org_id, "product")
    invoices = _entities(conn, org_id, "invoice")
    if not products:
        return {"findings": [], "status": "insufficient_evidence",
                "reason": "no product catalog in the connected records"}
    if not invoices:
        return {"findings": [], "status": "insufficient_evidence",
                "reason": "no invoices to learn buying patterns from"}
    catalog: dict[str, dict] = {}
    for p in products:
        payload = _payload(p)
        name = str(payload.get("name") or p["counterparty"] or "")
        if name:
            catalog[name.lower()] = {
                "name": name,
                "category": str(payload.get("category") or ""),
                "price": p["amount"] or normalize_price(payload),
                "currency": p["currency"] or "USD",
            }
    bought: dict[str, set] = defaultdict(set)
    customer_rows: dict[str, list] = defaultdict(list)
    for inv in invoices:
        payload = _payload(inv)
        product = str(payload.get("product") or "").lower()
        if product and inv["counterparty"]:
            bought[inv["counterparty"]].add(product)
            customer_rows[inv["counterparty"]].append(inv)
    findings = []
    for customer, owned in bought.items():
        if len(owned) < 1:
            continue
        owned_categories = {catalog[o]["category"] for o in owned if o in catalog and catalog[o]["category"]}
        candidates = [c for key, c in catalog.items()
                      if key not in owned and c["category"] and c["category"] not in owned_categories]
        if not candidates:
            continue
        candidate = candidates[0]
        rows = customer_rows[customer]
        ev = _evidence(conn, rows, {
            "owned_products": sorted(owned),
            "candidate_product": candidate["name"],
            "candidate_category": candidate["category"]})
        findings.append(_finding(
            "upsell_cross_sell", "pricing",
            f"Offer {candidate['name']} to {customer}",
            f"{customer} buys {len(owned)} product line(s) but nothing in "
            f"{candidate['category']}, which the catalog already serves.",
            candidate["currency"], candidate["price"], 0.25, "low", 2, 21, ev))
    if not findings:
        return {"findings": [], "status": "ok", "reason": "no cross-sell gaps detected"}
    return {"findings": findings, "status": "ok", "reason": ""}


def normalize_price(payload: dict) -> float:
    from ..normalize import parse_amount
    return parse_amount(payload.get("price"))


OPPORTUNITY_DETECTORS = [
    ("renewals", detect_renewals),
    ("upsell_cross_sell", detect_upsell_cross_sell),
]
