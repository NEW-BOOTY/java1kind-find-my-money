"""Profit Leak Engine detectors.

Each detector inspects the normalized entities of one organization and either
returns evidence-backed findings or reports *insufficient evidence* with the
reason (the behavior the original app shows on its dashboard). A finding's
expected value = amount at stake x the detector's recovery assumption.

Copyright (c) Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Optional

from .. import normalize


def money(value: float) -> float:
    return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def expected(at_stake: float, rate: float) -> float:
    return float((Decimal(str(at_stake)) * Decimal(str(rate))).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP))


def _entities(conn: sqlite3.Connection, org_id: str, kind: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM entities WHERE org_id = ? AND entity_type = ? ORDER BY date",
        (org_id, kind),
    ).fetchall()


def _payload(row: sqlite3.Row) -> dict:
    return json.loads(row["payload_json"])


def _source_view(conn: sqlite3.Connection, entity_row: sqlite3.Row) -> Optional[dict]:
    row = conn.execute(
        "SELECT * FROM source_records WHERE id = ?", (entity_row["source_record_id"],)
    ).fetchone()
    return normalize.source_record_view(row) if row else None


def _evidence(conn: sqlite3.Connection, rows: list[sqlite3.Row], extra: Optional[dict] = None) -> dict:
    ev: dict = {"source_records": []}
    ids = []
    for row in rows:
        view = _source_view(conn, row)
        if view:
            ev["source_records"].append(view)
            ids.append(
                f"{normalize.connection_key_for(view and _conn_of(conn, row) or '')}"
                f":{_payload(row).get('kind', row['entity_type'])}:{_payload(row).get('id', '')}"
            )
    ev["record_ids"] = ids
    if extra:
        ev.update(extra)
    return ev


def _conn_of(conn: sqlite3.Connection, entity_row: sqlite3.Row) -> str:
    row = conn.execute(
        "SELECT connection_id FROM source_records WHERE id = ?", (entity_row["source_record_id"],)
    ).fetchone()
    return row["connection_id"] if row else ""


def _finding(detector, category, title, description, currency, at_stake, rate,
             confidence, effort, days, evidence) -> dict:
    return {
        "detector": detector, "category": category, "title": title,
        "description": description, "currency": currency or "USD",
        "amount_at_stake": money(at_stake), "recovery_rate": rate,
        "expected_value": expected(at_stake, rate), "confidence": confidence,
        "effort": effort, "days_to_value": days, "evidence": evidence,
    }


def _d(text: Optional[str]) -> Optional[date]:
    if not text:
        return None
    try:
        return datetime.strptime(text[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


# --------------------------------------------------------------------------
# Revenue recovery
# --------------------------------------------------------------------------

def detect_overdue_invoices(conn, org_id, today: date) -> dict:
    rows = [r for r in _entities(conn, org_id, "invoice")
            if (r["status"] or "") in ("unpaid", "partially_paid", "overdue")]
    if not rows:
        return {"findings": [], "status": "insufficient_evidence",
                "reason": "no unpaid invoices in the connected records"}
    groups: dict[tuple, list] = defaultdict(list)
    for r in rows:
        due = _d(r["due_date"])
        if due and due < today:
            groups[(r["counterparty"] or "Unknown customer", r["currency"] or "USD")].append(r)
    findings = []
    for (customer, currency), items in groups.items():
        at_stake = sum(r["amount"] or 0 for r in items)
        oldest = max((today - _d(r["due_date"])).days for r in items)
        ev = _evidence(conn, items, {
            "invoice_ids": [f"{_payload(r).get('id')}" for r in items],
            "oldest_days_overdue": oldest, "currency": currency,
            "exact_amounts": {"estimated": f"{at_stake:.2f}",
                              "expected": f"{expected(at_stake, 0.55):.2f}"},
        })
        findings.append(_finding(
            "overdue_invoices", "revenue_recovery",
            f"Collect overdue invoices from {customer}",
            f"{len(items)} unpaid invoice(s), oldest {oldest} days past due.",
            currency, at_stake, 0.55, "high" if oldest >= 30 else "medium", 1, 14, ev))
    if not findings:
        return {"findings": [], "status": "ok", "reason": "no invoices past due"}
    return {"findings": findings, "status": "ok", "reason": ""}


def detect_failed_payments(conn, org_id, today: date) -> dict:
    rows = [r for r in _entities(conn, org_id, "payment") if (r["status"] or "") == "failed"]
    if not rows:
        return {"findings": [], "status": "insufficient_evidence",
                "reason": "Required records or measured inputs are unavailable"}
    groups: dict[tuple, list] = defaultdict(list)
    for r in rows:
        groups[(r["counterparty"] or "Unknown customer", r["currency"] or "USD")].append(r)
    findings = []
    for (customer, currency), items in groups.items():
        at_stake = sum(r["amount"] or 0 for r in items)
        ev = _evidence(conn, items, {"failed_count": len(items), "currency": currency})
        findings.append(_finding(
            "failed_payments", "revenue_recovery",
            f"Recover failed payments from {customer}",
            f"{len(items)} failed payment(s) never retried to completion.",
            currency, at_stake, 0.45, "medium", 1, 7, ev))
    return {"findings": findings, "status": "ok", "reason": ""}


def detect_duplicate_payments(conn, org_id, today: date) -> dict:
    candidates = []
    for kind in ("payment", "expense"):
        for r in _entities(conn, org_id, kind):
            if kind == "payment" and (r["status"] or "") not in ("succeeded", "paid", ""):
                continue
            candidates.append(r)
    if not candidates:
        return {"findings": [], "status": "insufficient_evidence",
                "reason": "Required records or measured inputs are unavailable"}
    groups: dict[tuple, list] = defaultdict(list)
    for r in candidates:
        key = ((r["counterparty"] or "").lower(), round(r["amount"] or 0, 2), r["currency"] or "USD")
        groups[key].append(r)
    findings = []
    for (party, amount, currency), items in groups.items():
        if len(items) < 2 or amount <= 0:
            continue
        dated = sorted(items, key=lambda r: r["date"] or "")
        first = dated[0]
        dups = []
        for r in dated[1:]:
            d1, d2 = _d(first["date"]), _d(r["date"])
            if d1 and d2 and abs((d2 - d1).days) <= 30:
                dups.append(r)
        if not dups:
            continue
        at_stake = sum(r["amount"] or 0 for r in dups)
        ev = _evidence(conn, [first] + dups, {
            "duplicate_count": len(dups), "currency": currency,
            "note": "Same counterparty and amount within 30 days.",
        })
        findings.append(_finding(
            "duplicate_payments", "cost_savings",
            f"Recover duplicate payments to {party.title() if party else 'vendor'}",
            f"{len(dups)} duplicate payment(s) of {currency} {amount:.2f} detected.",
            currency, at_stake, 0.90, "high", 1, 10, ev))
    return {"findings": findings, "status": "ok" if findings else "ok",
            "reason": "" if findings else "no duplicates detected"}


# --------------------------------------------------------------------------
# Cost savings
# --------------------------------------------------------------------------

def detect_vendor_price_creep(conn, org_id, today: date) -> dict:
    rows = _entities(conn, org_id, "expense")
    if not rows:
        return {"findings": [], "status": "insufficient_evidence",
                "reason": "Required records or measured inputs are unavailable"}
    series: dict[tuple, list] = defaultdict(list)
    for r in rows:
        p = _payload(r)
        item = str(p.get("product") or p.get("description") or p.get("category") or "spend")
        series[(r["counterparty"] or "vendor", item)].append(r)
    findings = []
    for (vendor, item), items in series.items():
        by_month: dict[str, list] = defaultdict(list)
        for r in items:
            if r["date"]:
                by_month[r["date"][:7]].append(r["amount"] or 0)
        months = sorted(by_month)
        if len(months) < 2:
            continue
        first_avg = sum(by_month[months[0]]) / len(by_month[months[0]])
        last_month = months[-1]
        last_avg = sum(by_month[last_month]) / len(by_month[last_month])
        if first_avg <= 0 or last_avg <= first_avg * 1.08:
            continue
        excess = (last_avg - first_avg) * len(by_month[last_month])
        currency = items[0]["currency"] or "USD"
        ev = _evidence(conn, items, {
            "first_period": months[0], "first_avg": round(first_avg, 2),
            "last_period": last_month, "last_avg": round(last_avg, 2),
            "increase_pct": round((last_avg / first_avg - 1) * 100, 1),
        })
        findings.append(_finding(
            "vendor_price_creep", "cost_savings",
            f"Renegotiate {item} pricing with {vendor}",
            f"Average charge rose {ev['increase_pct']}% between {months[0]} and {last_month}.",
            currency, excess, 0.60, "medium", 2, 30, ev))
    if not findings:
        return {"findings": [], "status": "insufficient_evidence",
                "reason": "no vendor shows comparable charges across two or more periods"}
    return {"findings": findings, "status": "ok", "reason": ""}


def _monthly_cost(row) -> float:
    p = _payload(row)
    amount = row["amount"] or 0
    period = str(p.get("period") or "monthly").lower()
    return amount / 12.0 if period in ("yearly", "annual", "year") else amount


def detect_unused_saas(conn, org_id, today: date) -> dict:
    rows = [r for r in _entities(conn, org_id, "subscription")
            if (r["status"] or "active") in ("active", "")]
    if not rows:
        return {"findings": [], "status": "insufficient_evidence",
                "reason": "Required records or measured inputs are unavailable"}
    findings = []
    for r in rows:
        p = _payload(r)
        seats = p.get("seats")
        active = p.get("active_users")
        last_used = p.get("last_used_days_ago")
        usage_pct = p.get("usage_percent")
        unused_fraction = None
        signal = ""
        if seats and active is not None:
            try:
                seats_f, active_f = float(seats), float(active)
                if seats_f > 0 and active_f < seats_f:
                    unused_fraction = (seats_f - active_f) / seats_f
                    signal = f"{int(active_f)} of {int(seats_f)} seats active"
            except (TypeError, ValueError):
                pass
        if unused_fraction is None and last_used is not None:
            try:
                if float(last_used) >= 60:
                    unused_fraction = 1.0
                    signal = f"unused for {int(float(last_used))} days"
            except (TypeError, ValueError):
                pass
        if unused_fraction is None and usage_pct is not None:
            try:
                if float(usage_pct) < 30:
                    unused_fraction = 1 - float(usage_pct) / 100.0
                    signal = f"usage at {float(usage_pct):.0f}%"
            except (TypeError, ValueError):
                pass
        if not unused_fraction:
            continue
        annual_waste = _monthly_cost(r) * 12 * unused_fraction
        product = str(p.get("product") or r["counterparty"] or "Subscription")
        ev = _evidence(conn, [r], {"signal": signal, "unused_fraction": round(unused_fraction, 2)})
        findings.append(_finding(
            "unused_saas", "cost_savings",
            f"Cut unused subscription: {product}",
            f"{product} shows {signal}; the unused share costs money every cycle.",
            r["currency"] or "USD", annual_waste, 0.80,
            "high" if last_used is not None else "medium", 1, 7, ev))
    if not findings:
        return {"findings": [], "status": "insufficient_evidence",
                "reason": "subscriptions exist but carry no usage signals (seats/active users/last used)"}
    return {"findings": findings, "status": "ok", "reason": ""}


def detect_duplicate_software(conn, org_id, today: date) -> dict:
    rows = [r for r in _entities(conn, org_id, "subscription")
            if (r["status"] or "active") in ("active", "")]
    if len(rows) < 2:
        return {"findings": [], "status": "insufficient_evidence",
                "reason": "fewer than two active subscriptions to compare"}
    by_category: dict[str, list] = defaultdict(list)
    for r in rows:
        p = _payload(r)
        category = str(p.get("category") or p.get("product") or "").strip().lower()
        if category:
            by_category[category].append(r)
    findings = []
    for category, items in by_category.items():
        if len(items) < 2:
            continue
        items_sorted = sorted(items, key=_monthly_cost)
        redundant = items_sorted[:-1]  # keep the most expensive (presumed primary)
        at_stake = sum(_monthly_cost(r) * 12 for r in redundant)
        names = ", ".join(str(_payload(r).get("product") or "tool") for r in items)
        ev = _evidence(conn, items, {"category": category, "tools": names})
        findings.append(_finding(
            "duplicate_software", "cost_savings",
            f"Consolidate duplicate {category} tools",
            f"{len(items)} active subscriptions cover {category}: {names}.",
            items[0]["currency"] or "USD", at_stake, 0.70, "medium", 2, 21, ev))
    if not findings:
        return {"findings": [], "status": "insufficient_evidence",
                "reason": "no overlapping subscription categories detected"}
    return {"findings": findings, "status": "ok", "reason": ""}


# --------------------------------------------------------------------------
# Pricing
# --------------------------------------------------------------------------

def _margin_groups(conn, org_id, group_field: str):
    rows = _entities(conn, org_id, "invoice")
    with_cost = [r for r in rows if _payload(r).get("cost_amount") is not None
                 or _payload(r).get("cost") is not None]
    if not with_cost:
        return None, rows
    groups: dict[tuple, dict] = {}
    for r in with_cost:
        p = _payload(r)
        key_value = (r["counterparty"] if group_field == "customer"
                     else str(p.get("product") or "Unspecified product"))
        key = (key_value or "Unknown", r["currency"] or "USD")
        g = groups.setdefault(key, {"revenue": 0.0, "cost": 0.0, "rows": []})
        g["revenue"] += r["amount"] or 0
        g["cost"] += normalize.parse_amount(p.get("cost_amount", p.get("cost")))
        g["rows"].append(r)
    return groups, rows


def detect_low_margin_customers(conn, org_id, today: date) -> dict:
    groups, _ = _margin_groups(conn, org_id, "customer")
    if groups is None:
        return {"findings": [], "status": "insufficient_evidence",
                "reason": "Required records or measured inputs are unavailable"}
    findings = []
    target = 0.25
    for (customer, currency), g in groups.items():
        if g["revenue"] <= 0:
            continue
        margin = (g["revenue"] - g["cost"]) / g["revenue"]
        if margin >= 0.15:
            continue
        uplift = g["revenue"] * (target - margin)
        ev = _evidence(conn, g["rows"], {
            "margin_pct": round(margin * 100, 1), "target_margin_pct": target * 100,
            "revenue": round(g["revenue"], 2), "cost": round(g["cost"], 2)})
        findings.append(_finding(
            "low_margin_customers", "pricing",
            f"Reprice work for {customer}",
            f"Gross margin is {margin*100:.1f}% against a {target*100:.0f}% target.",
            currency, uplift, 0.35, "medium", 2, 30, ev))
    if not findings:
        return {"findings": [], "status": "insufficient_evidence",
                "reason": "no customer sits below the 15% margin floor"}
    return {"findings": findings, "status": "ok", "reason": ""}


def detect_low_margin_products(conn, org_id, today: date) -> dict:
    groups, _ = _margin_groups(conn, org_id, "product")
    if groups is None:
        return {"findings": [], "status": "insufficient_evidence",
                "reason": "invoices carry no cost data to compute product margins"}
    findings = []
    target = 0.25
    for (product, currency), g in groups.items():
        if g["revenue"] <= 0:
            continue
        margin = (g["revenue"] - g["cost"]) / g["revenue"]
        if margin >= 0.15:
            continue
        uplift = g["revenue"] * (target - margin)
        ev = _evidence(conn, g["rows"], {
            "margin_pct": round(margin * 100, 1), "target_margin_pct": target * 100,
            "revenue": round(g["revenue"], 2), "cost": round(g["cost"], 2)})
        findings.append(_finding(
            "low_margin_products", "pricing",
            f"Fix pricing on {product}",
            f"Product margin is {margin*100:.1f}% against a {target*100:.0f}% target.",
            currency, uplift, 0.35, "medium", 2, 30, ev))
    if not findings:
        return {"findings": [], "status": "insufficient_evidence",
                "reason": "no product sits below the 15% margin floor"}
    return {"findings": findings, "status": "ok", "reason": ""}


# --------------------------------------------------------------------------
# Pipeline: leads, quotes, churn
# --------------------------------------------------------------------------

def detect_missed_leads(conn, org_id, today: date) -> dict:
    rows = _entities(conn, org_id, "lead")
    if not rows:
        return {"findings": [], "status": "insufficient_evidence",
                "reason": "no leads in the connected records"}
    stale = []
    for r in rows:
        p = _payload(r)
        status = (r["status"] or "").lower()
        last_touch = _d(p.get("last_touch_date") or r["date"])
        if status in ("converted", "lost", "won"):
            continue
        if status in ("new", "unanswered") or (last_touch and (today - last_touch).days >= 7):
            stale.append(r)
    if not stale:
        return {"findings": [], "status": "ok", "reason": "no unanswered leads"}
    groups: dict[str, list] = defaultdict(list)
    for r in stale:
        groups[r["currency"] or "USD"].append(r)
    findings = []
    for currency, items in groups.items():
        valued = [r for r in items if (r["amount"] or 0) > 0]
        if not valued:
            continue
        at_stake = sum(r["amount"] or 0 for r in valued)
        ev = _evidence(conn, valued, {"lead_count": len(valued)})
        findings.append(_finding(
            "missed_leads", "revenue_recovery",
            f"Follow up {len(valued)} unanswered lead(s)",
            "Leads with no response inside 7 days convert at a fraction of answered ones.",
            currency, at_stake, 0.20, "low", 1, 7, ev))
    if not findings:
        return {"findings": [], "status": "insufficient_evidence",
                "reason": "stale leads exist but carry no estimated value"}
    return {"findings": findings, "status": "ok", "reason": ""}


def detect_abandoned_quotes(conn, org_id, today: date) -> dict:
    rows = _entities(conn, org_id, "opportunity")
    if not rows:
        return {"findings": [], "status": "insufficient_evidence",
                "reason": "no opportunities/quotes in the connected records"}
    stale = []
    for r in rows:
        status = (r["status"] or "").lower()
        created = _d(r["date"])
        if status in ("quote_sent", "quoted", "open", "proposal") and created \
                and (today - created).days >= 21:
            stale.append(r)
    if not stale:
        return {"findings": [], "status": "ok", "reason": "no abandoned quotes"}
    groups: dict[tuple, list] = defaultdict(list)
    for r in stale:
        groups[(r["counterparty"] or "Unknown customer", r["currency"] or "USD")].append(r)
    findings = []
    for (customer, currency), items in groups.items():
        at_stake = sum(r["amount"] or 0 for r in items)
        ev = _evidence(conn, items, {"quote_count": len(items)})
        findings.append(_finding(
            "abandoned_quotes", "revenue_recovery",
            f"Revive abandoned quotes for {customer}",
            f"{len(items)} quote(s) open for more than 21 days without a decision.",
            currency, at_stake, 0.30, "medium", 1, 10, ev))
    return {"findings": findings, "status": "ok", "reason": ""}


def detect_churn_risk(conn, org_id, today: date) -> dict:
    rows = _entities(conn, org_id, "invoice")
    if not rows:
        return {"findings": [], "status": "insufficient_evidence",
                "reason": "no invoice history to model customer activity"}
    by_customer: dict[str, list] = defaultdict(list)
    for r in rows:
        if r["counterparty"]:
            by_customer[r["counterparty"]].append(r)
    findings = []
    for customer, items in by_customer.items():
        dated = [r for r in items if _d(r["date"])]
        if len(dated) < 3:
            continue
        last = max(_d(r["date"]) for r in dated)
        if (today - last).days < 90:
            continue
        span_days = max((max(_d(r["date"]) for r in dated) - min(_d(r["date"]) for r in dated)).days, 30)
        annual = sum(r["amount"] or 0 for r in dated) / span_days * 365
        currency = items[0]["currency"] or "USD"
        ev = _evidence(conn, dated, {
            "last_invoice_date": last.isoformat(),
            "days_since_last": (today - last).days,
            "annualized_revenue": round(annual, 2)})
        findings.append(_finding(
            "churn_risk_customers", "revenue_recovery",
            f"Win back {customer} before they churn",
            f"No invoice in {(today - last).days} days after {len(dated)} historical invoices.",
            currency, annual, 0.40, "medium", 2, 21, ev))
    if not findings:
        return {"findings": [], "status": "ok", "reason": "no dormant high-value customers"}
    return {"findings": findings, "status": "ok", "reason": ""}


DETECTORS = [
    ("overdue_invoices", detect_overdue_invoices),
    ("failed_payments", detect_failed_payments),
    ("duplicate_payments", detect_duplicate_payments),
    ("vendor_price_creep", detect_vendor_price_creep),
    ("low_margin_customers", detect_low_margin_customers),
    ("low_margin_products", detect_low_margin_products),
    ("unused_saas", detect_unused_saas),
    ("duplicate_software", detect_duplicate_software),
    ("missed_leads", detect_missed_leads),
    ("abandoned_quotes", detect_abandoned_quotes),
    ("churn_risk_customers", detect_churn_risk),
]

DETECTOR_LABELS = {
    "overdue_invoices": "overdue invoices",
    "failed_payments": "failed payments",
    "duplicate_payments": "duplicate payments",
    "vendor_price_creep": "vendor price creep",
    "low_margin_customers": "low margin customers",
    "low_margin_products": "low margin products",
    "unused_saas": "unused saas",
    "duplicate_software": "duplicate software",
    "missed_leads": "missed leads",
    "abandoned_quotes": "abandoned quotes",
    "churn_risk_customers": "churn risk customers",
    "upsell_cross_sell": "upsell and cross-sell",
    "renewals": "renewals",
    "cashflow_risk": "cashflow risk",
    "revenue_decline": "revenue decline",
}
