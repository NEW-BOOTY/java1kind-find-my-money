"""FIND MONEY Orchestrator: the one-button pipeline.

Refresh connections -> synchronize -> normalize -> update Money Graph ->
run leak/opportunity/prediction engines -> ROI ranking -> executive summary
-> persist run + findings. Mirrors the Engine Specification pipeline and the
12-step FIND MONEY flow of the master blueprint.

Copyright (c) Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

import json
import sqlite3
import time
from datetime import date
from typing import Optional

from .. import crypto_vault, db as dbmod
from .. import graph, normalize, reconciliation
from ..connectors.base import ConnectorError, get_connector
from . import detectors as leak
from . import opportunities, predictions, roi


def sync_connection(conn: sqlite3.Connection, org: sqlite3.Row, connection: sqlite3.Row,
                    actor: str) -> dict:
    """Fetch + normalize one connection. Returns per-source status."""
    cfg = crypto_vault.decrypt_config(json.loads(connection["config_json"] or "{}"))
    try:
        connector = get_connector(connection["source_system"], cfg)
        raw = connector.fetch()
        stats = normalize.ingest_records(conn, org["id"], connection, raw)
        conn.execute(
            "UPDATE connections SET status = 'ok', last_sync_at = ?, last_error = NULL WHERE id = ?",
            (time.time(), connection["id"]),
        )
        dbmod.audit(conn, actor, "connection.sync", {
            "connection_id": connection["id"], "org_id": org["id"], **stats})
        return {"status": "ok", **stats}
    except ConnectorError as exc:
        conn.execute(
            "UPDATE connections SET status = 'error', last_sync_at = ?, last_error = ? WHERE id = ?",
            (time.time(), str(exc), connection["id"]),
        )
        dbmod.audit(conn, actor, "connection.sync_error", {
            "connection_id": connection["id"], "org_id": org["id"], "error": str(exc)})
        return {"status": "error", "error": str(exc)}


def run_find_money(conn: sqlite3.Connection, org: sqlite3.Row, actor: str,
                   today: Optional[date] = None, only_connection_id: Optional[str] = None) -> sqlite3.Row:
    today = today or date.today()
    run_id = dbmod.new_id("run_")
    started = time.time()
    conn.execute(
        "INSERT INTO runs (id, org_id, started_at, status) VALUES (?,?,?,'running')",
        (run_id, org["id"], started),
    )
    conn.commit()

    # 1-3. Refresh + sync + normalize
    connections = conn.execute(
        "SELECT * FROM connections WHERE org_id = ? ORDER BY created_at", (org["id"],)
    ).fetchall()
    sources: dict[str, str] = {}
    for connection in connections:
        if only_connection_id and connection["id"] != only_connection_id:
            continue
        result = sync_connection(conn, org, connection, actor)
        sources[connection["source_system"]] = result["status"]
    conn.commit()

    # 4. Money Graph (v1.2: a graph failure must not kill the run)
    try:
        graph_stats = graph.rebuild_graph(conn, org["id"], org["name"])
    except Exception as exc:  # noqa: BLE001
        graph_stats = {"status": "error", "error": str(exc)[:300]}
    conn.commit()

    # 5. Reconciliation (cross-source payment identity + net projections)
    try:
        recon_stats = reconciliation.backfill(conn, org["id"])
    except Exception as exc:  # noqa: BLE001
        recon_stats = {"status": "error", "error": str(exc)[:300]}
    conn.commit()

    # 6-9. Engines — v1.2: each detector is isolated. One detector failing
    # must never kill the run or lose the other detectors' findings.
    all_detectors = leak.DETECTORS + opportunities.OPPORTUNITY_DETECTORS + predictions.PREDICTION_DETECTORS
    raw_findings: list[dict] = []
    detector_status: dict[str, dict] = {}
    detector_errors = 0
    for name, fn in all_detectors:
        try:
            result = fn(conn, org["id"], today)
            detector_status[name] = {"status": result["status"], "reason": result.get("reason", "")}
            raw_findings.extend(result["findings"])
        except Exception as exc:  # noqa: BLE001 - isolation is the point
            detector_errors += 1
            detector_status[name] = {"status": "error", "reason": str(exc)[:300]}

    # 9-11. ROI ranking + executive summary
    ranked = roi.rank(raw_findings)
    base_currency = org["base_currency"]
    summary = roi.executive_summary(ranked, base_currency)

    # Persist findings with stable fingerprints (v1.2): a finding whose
    # underlying records are unchanged keeps its id across runs, so claims,
    # notes and trends survive a re-run. Open findings that no longer appear
    # are superseded; claimed/dismissed ones are history and stay.
    existing = {
        r["fingerprint"]: r["id"]
        for r in conn.execute(
            "SELECT id, fingerprint FROM findings WHERE org_id = ? AND status = 'open' "
            "AND fingerprint IS NOT NULL", (org["id"],)).fetchall()
    }
    seen: set[str] = set()
    for f in ranked:
        fp = finding_fingerprint(f)
        f["_fingerprint"] = fp
        seen.add(fp)
        if fp in existing:
            # run_id intentionally NOT updated: it records the run that
            # first detected the finding; the finding's identity persists.
            conn.execute(
                "UPDATE findings SET title = ?, description = ?, "
                "amount_at_stake = ?, recovery_rate = ?, expected_value = ?, "
                "confidence = ?, effort = ?, days_to_value = ?, evidence_json = ? "
                "WHERE id = ?",
                (
                    f["title"], f["description"], f["amount_at_stake"],
                    f["recovery_rate"], f["expected_value"], f["confidence"],
                    f["effort"], f["days_to_value"],
                    json.dumps(f["evidence"], default=str), existing[fp],
                ),
            )
        else:
            conn.execute(
                "INSERT INTO findings (id, run_id, org_id, detector, category, title, description, "
                "currency, amount_at_stake, recovery_rate, expected_value, confidence, effort, "
                "days_to_value, evidence_json, fingerprint, status, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, 'open', ?)",
                (
                    dbmod.new_id("find_"), run_id, org["id"], f["detector"], f["category"],
                    f["title"], f["description"], f["currency"], f["amount_at_stake"],
                    f["recovery_rate"], f["expected_value"], f["confidence"], f["effort"],
                    f["days_to_value"], json.dumps(f["evidence"], default=str), fp, time.time(),
                ),
            )
    for fp, fid in existing.items():
        if fp not in seen:
            conn.execute("UPDATE findings SET status = 'superseded' WHERE id = ?", (fid,))
    # Legacy open findings with no fingerprint (pre-v1.2) are superseded.
    conn.execute(
        "UPDATE findings SET status = 'superseded' WHERE org_id = ? AND status = 'open' "
        "AND fingerprint IS NULL AND run_id != ?",
        (org["id"], run_id),
    )

    totals = compute_totals(conn, org["id"], base_currency)
    totals["graph"] = graph_stats
    totals["reconciliation"] = recon_stats
    run_status = "partial" if detector_errors else "ok"
    conn.execute(
        "UPDATE runs SET finished_at = ?, status = ?, sources_json = ?, "
        "detector_status_json = ?, totals_json = ?, summary = ? WHERE id = ?",
        (time.time(), run_status, json.dumps(sources), json.dumps(detector_status),
         json.dumps(totals), summary, run_id),
    )
    dbmod.audit(conn, actor, "find_money.run", {
        "run_id": run_id, "org_id": org["id"], "findings": len(ranked),
        "sources": sources, "graph": graph_stats})
    conn.commit()
    return conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()


def finding_fingerprint(f: dict) -> str:
    """Stable identity for a finding across runs.

    Built from the detector, currency, category and the sorted ids of the
    source records in its evidence — the same underlying records produce the
    same fingerprint, so the finding (and anything attached to it) persists.
    Falls back to the normalized title when no source records are attached.
    """
    import hashlib

    evidence = f.get("evidence") or {}
    record_ids = []
    if isinstance(evidence, dict):
        for sr in evidence.get("source_records") or []:
            if isinstance(sr, dict) and sr.get("id"):
                record_ids.append(str(sr["id"]))
    basis = "|".join(sorted(record_ids)) if record_ids else (f.get("title") or "").strip().lower()
    raw = f"{f.get('detector')}|{f.get('category')}|{f.get('currency')}|{basis}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def compute_totals(conn: sqlite3.Connection, org_id: str,
                   base_currency: Optional[str] = None) -> dict:
    """Dashboard totals, per currency (v1.2).

    v1.1 summed expected values across currencies and labelled the sum with
    the base currency — wrong by construction. v1.2 never mixes currencies:
    top-level keys report the BASE currency only, and `by_currency` carries
    every currency separately for display.
    """
    from decimal import Decimal

    if base_currency is None:
        row = conn.execute(
            "SELECT base_currency FROM organizations WHERE id = ?", (org_id,)).fetchone()
        base_currency = row["base_currency"] if row else "USD"

    def _blank() -> dict:
        return {"money_found_expected": 0.0, "revenue_recovery": 0.0,
                "cost_savings": 0.0, "pricing_opportunities": 0.0,
                "claimed_unverified": 0.0, "verified_profit": 0.0,
                "in_progress": 0.0}

    by_currency: dict[str, dict] = {}
    rows = conn.execute(
        "SELECT category, currency, SUM(expected_value) AS total FROM findings "
        "WHERE org_id = ? AND status = 'open' GROUP BY category, currency",
        (org_id,),
    ).fetchall()
    cat_map = {"revenue_recovery": "revenue_recovery", "cost_savings": "cost_savings",
               "pricing": "pricing_opportunities"}
    for r in rows:
        cur = (r["currency"] or base_currency).upper()
        bucket = by_currency.setdefault(cur, _blank())
        key = cat_map.get(r["category"])
        if key:
            bucket[key] = float(Decimal(str(bucket[key])) + Decimal(str(r["total"] or 0)))
        bucket["money_found_expected"] = float(
            Decimal(str(bucket["money_found_expected"])) + Decimal(str(r["total"] or 0)))
    claimed = conn.execute(
        "SELECT status, currency, SUM(amount) AS total FROM claimed_results "
        "WHERE org_id = ? GROUP BY status, currency",
        (org_id,),
    ).fetchall()
    for r in claimed:
        cur = (r["currency"] or base_currency).upper()
        bucket = by_currency.setdefault(cur, _blank())
        if r["status"] == "unverified":
            bucket["claimed_unverified"] = float(
                Decimal(str(bucket["claimed_unverified"])) + Decimal(str(r["total"] or 0)))
        elif r["status"] == "verified":
            bucket["verified_profit"] = float(
                Decimal(str(bucket["verified_profit"])) + Decimal(str(r["total"] or 0)))
    for bucket in by_currency.values():
        bucket["in_progress"] = bucket["claimed_unverified"]
        for k, v in bucket.items():
            bucket[k] = round(v, 2)

    base = by_currency.get(base_currency.upper(), _blank())
    result = dict(base)
    result["by_currency"] = by_currency
    result["base_currency"] = base_currency.upper()
    result["other_currencies"] = {
        cur: vals for cur, vals in by_currency.items() if cur != base_currency.upper()}
    return result
