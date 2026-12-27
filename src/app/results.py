"""Results lifecycle: claim -> verify -> Verified Profit Created.

Completes the workflow the original app's footer defers ("Recorded results
remain unverified until an evidence verification workflow is implemented").
Only verified amounts count toward the Verified Profit Created KPI, and every
transition is written to the hash-chained audit log.

Copyright (c) Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

import sqlite3
import time

from . import db as dbmod


class ResultError(Exception):
    pass


def record_claim(conn: sqlite3.Connection, finding_id: str, org_id: str, amount: float,
                 note: str, actor: str) -> sqlite3.Row:
    finding = conn.execute(
        "SELECT * FROM findings WHERE id = ? AND org_id = ?", (finding_id, org_id)
    ).fetchone()
    if not finding:
        raise ResultError("finding not found")
    if finding["status"] not in ("open", "claimed"):
        raise ResultError(f"finding is {finding['status']} and cannot be claimed")
    if amount <= 0:
        raise ResultError("claimed amount must be positive")
    result_id = dbmod.new_id("res_")
    conn.execute(
        "INSERT INTO claimed_results (id, finding_id, org_id, amount, currency, note, status, "
        "recorded_by, recorded_at) VALUES (?,?,?,?,?,?, 'unverified', ?, ?)",
        (result_id, finding_id, org_id, amount, finding["currency"], note, actor, time.time()),
    )
    conn.execute("UPDATE findings SET status = 'claimed' WHERE id = ?", (finding_id,))
    dbmod.audit(conn, actor, "result.claim", {
        "result_id": result_id, "finding_id": finding_id, "amount": amount,
        "currency": finding["currency"]})
    return conn.execute("SELECT * FROM claimed_results WHERE id = ?", (result_id,)).fetchone()


def verify_result(conn: sqlite3.Connection, result_id: str, org_id: str,
                  evidence_note: str, actor: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM claimed_results WHERE id = ? AND org_id = ?", (result_id, org_id)
    ).fetchone()
    if not row:
        raise ResultError("result not found")
    if row["status"] != "unverified":
        raise ResultError(f"result is already {row['status']}")
    if not evidence_note.strip():
        raise ResultError("verification requires an evidence note")
    conn.execute(
        "UPDATE claimed_results SET status = 'verified', evidence_note = ?, verified_by = ?, "
        "verified_at = ? WHERE id = ?",
        (evidence_note, actor, time.time(), result_id),
    )
    dbmod.audit(conn, actor, "result.verify", {"result_id": result_id, "amount": row["amount"]})
    return conn.execute("SELECT * FROM claimed_results WHERE id = ?", (result_id,)).fetchone()


def reject_result(conn: sqlite3.Connection, result_id: str, org_id: str,
                  reason: str, actor: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM claimed_results WHERE id = ? AND org_id = ?", (result_id, org_id)
    ).fetchone()
    if not row:
        raise ResultError("result not found")
    if row["status"] != "unverified":
        raise ResultError(f"result is already {row['status']}")
    conn.execute(
        "UPDATE claimed_results SET status = 'rejected', reject_reason = ?, verified_by = ?, "
        "verified_at = ? WHERE id = ?",
        (reason, actor, time.time(), result_id),
    )
    dbmod.audit(conn, actor, "result.reject", {"result_id": result_id, "reason": reason})
    return conn.execute("SELECT * FROM claimed_results WHERE id = ?", (result_id,)).fetchone()


def dismiss_finding(conn: sqlite3.Connection, finding_id: str, org_id: str, actor: str) -> None:
    cur = conn.execute(
        "UPDATE findings SET status = 'dismissed' WHERE id = ? AND org_id = ? AND status = 'open'",
        (finding_id, org_id),
    )
    if cur.rowcount == 0:
        raise ResultError("finding not found or not open")
    dbmod.audit(conn, actor, "finding.dismiss", {"finding_id": finding_id})
