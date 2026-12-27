"""Prediction Engine (heuristic models, PRD Phase 3).

Transparent, explainable heuristics - every prediction finding carries the
measured inputs it was derived from in its evidence. No black boxes.

Copyright (c) Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

import sqlite3
from collections import defaultdict
from datetime import date

from .detectors import _d, _entities, _evidence, _finding


def detect_cashflow_risk(conn, org_id, today: date) -> dict:
    invoices = _entities(conn, org_id, "invoice")
    if not invoices:
        return {"findings": [], "status": "insufficient_evidence",
                "reason": "no invoices to model receivables"}
    total_open = 0.0
    overdue = []
    overdue_total = 0.0
    monthly_collections: dict[str, float] = defaultdict(float)
    for r in invoices:
        if (r["status"] or "") in ("unpaid", "partially_paid", "overdue"):
            total_open += r["amount"] or 0
            due = _d(r["due_date"])
            if due and due < today:
                overdue.append(r)
                overdue_total += r["amount"] or 0
        if (r["status"] or "") == "paid" and r["date"]:
            monthly_collections[r["date"][:7]] += r["amount"] or 0
    if total_open <= 0 or not overdue:
        return {"findings": [], "status": "ok", "reason": "receivables are current"}
    overdue_share = overdue_total / total_open if total_open else 0
    avg_collection = (sum(monthly_collections.values()) / len(monthly_collections)
                      if monthly_collections else 0)
    currency = invoices[0]["currency"] or "USD"
    exposed = overdue_total
    trips = overdue_share >= 0.40 or (avg_collection > 0 and overdue_total > 2 * avg_collection)
    if not trips:
        return {"findings": [], "status": "ok", "reason": "overdue share within tolerance"}
    ev = _evidence(conn, overdue, {
        "overdue_total": round(overdue_total, 2),
        "open_receivables": round(total_open, 2),
        "overdue_share_pct": round(overdue_share * 100, 1),
        "avg_monthly_collections": round(avg_collection, 2)})
    return {"findings": [_finding(
        "cashflow_risk", "revenue_recovery",
        "Cashflow risk: overdue receivables are concentrated",
        f"{overdue_share*100:.0f}% of open receivables are past due; collections "
        f"average {currency} {avg_collection:,.2f} per month.",
        currency, exposed, 0.30, "medium", 2, 14, ev)],
        "status": "ok", "reason": ""}


def detect_revenue_decline(conn, org_id, today: date) -> dict:
    invoices = [r for r in _entities(conn, org_id, "invoice") if r["date"]]
    if len(invoices) < 4:
        return {"findings": [], "status": "insufficient_evidence",
                "reason": "not enough invoice history to model a revenue trend"}
    monthly: dict[str, float] = defaultdict(float)
    for r in invoices:
        monthly[r["date"][:7]] += r["amount"] or 0
    months = sorted(monthly)
    if len(months) < 3:
        return {"findings": [], "status": "insufficient_evidence",
                "reason": "fewer than three months of invoicing history"}
    last = monthly[months[-1]]
    baseline_months = months[-4:-1]
    baseline = sum(monthly[m] for m in baseline_months) / len(baseline_months)
    if baseline <= 0:
        return {"findings": [], "status": "ok", "reason": "no positive baseline"}
    decline = (baseline - last) / baseline
    currency = invoices[0]["currency"] or "USD"
    if decline < 0.15:
        return {"findings": [], "status": "ok", "reason": "revenue trend within tolerance"}
    shortfall = (baseline - last) * 3
    ev = _evidence(conn, invoices, {
        "last_month": months[-1], "last_month_revenue": round(last, 2),
        "baseline_avg": round(baseline, 2), "decline_pct": round(decline * 100, 1)})
    return {"findings": [_finding(
        "revenue_decline", "revenue_recovery",
        "Revenue decline trend detected",
        f"Invoiced revenue fell {decline*100:.0f}% versus the prior-quarter monthly average.",
        currency, shortfall, 0.30, "medium", 3, 45, ev)],
        "status": "ok", "reason": ""}


PREDICTION_DETECTORS = [
    ("cashflow_risk", detect_cashflow_risk),
    ("revenue_decline", detect_revenue_decline),
]
