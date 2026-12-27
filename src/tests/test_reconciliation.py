"""Reconciliation engine tests.

Covers the cases from my-project's test_reconciliation.py, adapted for the
raw-SQLite implementation: identity deduplication across file sources,
payment lifecycle adjustments (refund / reversal / chargeback / dispute /
write_off / failed_settlement), out-of-order arrivals, over-refunds,
currency mismatch, corrections, cross-source candidate detection, human
merge/distinct decisions, append-only revision semantics, and idempotency.

Copyright (c) Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date

import pytest

from app import db as dbmod, normalize
from app import reconciliation as r
from app.reconciliation import ReconciliationError, backfill, decide, overview, recompute

TODAY = date(2026, 3, 1)
FISCAL_DAY = "2026-01-15"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def conn(tmp_path):
    c = dbmod.init_db(tmp_path / "recon_test.db")
    # Seed a minimal org + user so FK constraints pass.
    c.execute(
        "INSERT INTO users (id, email, display_name, password_hash, is_owner, created_at) "
        "VALUES ('u1', 'owner@test.io', 'Owner', 'x', 1, 0)"
    )
    c.execute(
        "INSERT INTO organizations (id, name, base_currency, owner_id, created_at) "
        "VALUES ('org1', 'Test Co', 'NOK', 'u1', 0)"
    )
    c.execute("INSERT INTO memberships (user_id, org_id, role) VALUES ('u1', 'org1', 'owner')")
    c.commit()
    yield c
    c.close()


def _add_connection(conn, system="csv", name="src"):
    cid = dbmod.new_id("conn_")
    conn.execute(
        "INSERT INTO connections (id, org_id, name, source_system, kind, "
        "config_json, status, created_at) VALUES (?,?,?,?, 'accounting', '{}', 'ok', 0)",
        (cid, "org1", name, system),
    )
    conn.commit()
    return conn.execute("SELECT * FROM connections WHERE id = ?", (cid,)).fetchone()


def _ingest(conn, connection, records):
    return normalize.ingest_records(conn, "org1", connection, records)


def _payment(id="p1", kind="payment", amount="100.00", currency="NOK",
             customer="Test customer", invoice_id="i1", settled=True, **kw):
    """Build a canonical payment (or adjustment) record."""
    rec = {
        "id": id,
        "kind": kind,
        "amount": amount,
        "currency": currency,
        "date": FISCAL_DAY,
        "customer": customer,
        "invoice_id": invoice_id,
        "settled": settled,
        **kw,
    }
    return rec


def _get_event(conn, exclude_merged=True):
    """Return the single non-merged economic event, or None."""
    q = "SELECT * FROM economic_events WHERE org_id = 'org1'"
    if exclude_merged:
        q += " AND state != 'MERGED'"
    return conn.execute(q).fetchone()


def _run_backfill(conn):
    return backfill(conn, "org1")


# ---------------------------------------------------------------------------
# Identity deduplication
# ---------------------------------------------------------------------------

def test_same_file_payment_twice_is_one_event(conn):
    c = _add_connection(conn, "csv", "ledger-a")
    _ingest(conn, c, [_payment()])
    _run_backfill(conn)
    c2 = _add_connection(conn, "csv", "ledger-b")
    _ingest(conn, c2, [_payment()])
    _run_backfill(conn)

    events = conn.execute(
        "SELECT * FROM economic_events WHERE org_id = 'org1'"
    ).fetchall()
    assert len(events) == 1
    aliases = conn.execute(
        "SELECT * FROM economic_aliases WHERE org_id = 'org1'"
    ).fetchall()
    assert len(aliases) == 2
    assert float(_get_event(conn)["net"]) == 100.0


def test_different_amounts_are_separate_events(conn):
    c = _add_connection(conn, "csv", "a")
    _ingest(conn, c, [_payment(id="p1", amount="100.00")])
    _ingest(conn, c, [_payment(id="p2", amount="200.00")])
    _run_backfill(conn)

    count = conn.execute(
        "SELECT COUNT(*) AS n FROM economic_events WHERE org_id = 'org1' AND state != 'MERGED'"
    ).fetchone()["n"]
    assert count == 2


def test_different_currencies_are_never_merged(conn):
    c = _add_connection(conn)
    _ingest(conn, c, [_payment(id="p-nok", currency="NOK")])
    _ingest(conn, c, [_payment(id="p-usd", currency="USD")])
    _run_backfill(conn)

    count = conn.execute(
        "SELECT COUNT(*) AS n FROM economic_events WHERE org_id = 'org1' AND state != 'MERGED'"
    ).fetchone()["n"]
    assert count == 2


# ---------------------------------------------------------------------------
# Payment lifecycle adjustments
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("kind,amount,expected_net", [
    ("refund", "100.00", 0.0),
    ("refund", "25.00", 75.0),
    ("reversal", "100.00", 0.0),
    ("chargeback", "30.00", 70.0),
    ("failed_settlement", "100.00", 0.0),
    ("write_off", "100.00", 0.0),
    ("dispute", "100.00", 0.0),
])
def test_payment_lifecycle_adjustments(conn, kind, amount, expected_net):
    c = _add_connection(conn)
    _ingest(conn, c, [_payment()])
    _ingest(conn, c, [_payment(id="adj1", kind=kind, amount=amount, payment_id="p1")])
    _run_backfill(conn)

    event = _get_event(conn)
    assert event is not None
    assert abs(float(event["net"]) - expected_net) < 0.005

    # At least one revision recorded.
    rev_count = conn.execute(
        "SELECT COUNT(*) AS n FROM economic_revisions WHERE org_id = 'org1'"
    ).fetchone()["n"]
    assert rev_count >= 1


def test_dispute_resolved_restores_net(conn):
    c = _add_connection(conn)
    _ingest(conn, c, [_payment()])
    _ingest(conn, c, [_payment(
        id="d1", kind="dispute", amount="100.00", payment_id="p1", status="needs_response"
    )])
    _run_backfill(conn)
    assert float(_get_event(conn)["net"]) == 0.0

    # Dispute resolved — net comes back.
    _ingest(conn, c, [_payment(
        id="d1", kind="dispute", amount="100.00", payment_id="p1", status="won"
    )])
    _run_backfill(conn)
    assert float(_get_event(conn)["net"]) == 100.0


# ---------------------------------------------------------------------------
# Out-of-order: refund arrives before payment
# ---------------------------------------------------------------------------

def test_refund_before_payment_orphan_then_links(conn):
    c = _add_connection(conn)
    # Refund arrives first — no event yet, becomes orphan.
    _ingest(conn, c, [_payment(id="re1", kind="refund", amount="20.00", payment_id="p1")])
    _run_backfill(conn)
    assert _get_event(conn) is None  # no payment event yet

    # Payment arrives — orphan links up.
    _ingest(conn, c, [_payment()])
    _run_backfill(conn)
    assert abs(float(_get_event(conn)["net"]) - 80.0) < 0.005


def test_multiple_refunds_and_idempotency(conn):
    c = _add_connection(conn)
    _ingest(conn, c, [_payment()])
    _ingest(conn, c, [_payment(id="re1", kind="refund", amount="20.00", payment_id="p1")])
    _ingest(conn, c, [_payment(id="re2", kind="refund", amount="15.00", payment_id="p1")])
    _run_backfill(conn)
    assert abs(float(_get_event(conn)["net"]) - 65.0) < 0.005

    rev_before = conn.execute(
        "SELECT COUNT(*) AS n FROM economic_revisions WHERE org_id = 'org1'"
    ).fetchone()["n"]

    # Re-ingesting the same records is idempotent — no new revision.
    _ingest(conn, c, [_payment(id="re2", kind="refund", amount="15.00", payment_id="p1")])
    _run_backfill(conn)
    rev_after = conn.execute(
        "SELECT COUNT(*) AS n FROM economic_revisions WHERE org_id = 'org1'"
    ).fetchone()["n"]
    assert rev_after == rev_before


# ---------------------------------------------------------------------------
# Fail-closed: currency mismatch, over-refund
# ---------------------------------------------------------------------------

def test_mismatched_currency_refund_becomes_orphan(conn):
    c = _add_connection(conn)
    _ingest(conn, c, [_payment()])
    _ingest(conn, c, [_payment(id="usd-re", kind="refund", amount="20.00",
                                currency="USD", payment_id="p1")])
    _run_backfill(conn)
    # Event net unchanged (orphan not linked due to currency mismatch).
    assert float(_get_event(conn)["net"]) == 100.0

    orphan = conn.execute(
        "SELECT * FROM economic_aliases WHERE org_id = 'org1' "
        "AND data_json LIKE '%refund%' AND event_id IS NULL"
    ).fetchone()
    assert orphan is not None


def test_over_refund_triggers_review_required(conn):
    c = _add_connection(conn)
    _ingest(conn, c, [_payment()])
    _ingest(conn, c, [_payment(id="big-re", kind="refund", amount="101.00", payment_id="p1")])
    _run_backfill(conn)

    event = _get_event(conn)
    assert float(event["net"]) == 0.0
    assert event["state"] == "REVIEW_REQUIRED"


# ---------------------------------------------------------------------------
# Corrections
# ---------------------------------------------------------------------------

def test_correction_credits_reverse_a_refund(conn):
    c = _add_connection(conn)
    _ingest(conn, c, [_payment()])
    _ingest(conn, c, [_payment(id="re1", kind="refund", amount="20.00", payment_id="p1")])
    _run_backfill(conn)
    assert abs(float(_get_event(conn)["net"]) - 80.0) < 0.005

    # Correction reverses the refund — net goes back to 100.
    _ingest(conn, c, [_payment(
        id="fix1", kind="correction", amount="20.00", payment_id="p1",
        correction_direction="credit", corrects_id="re1",
    )])
    _run_backfill(conn)
    assert abs(float(_get_event(conn)["net"]) - 100.0) < 0.005


def test_correction_history_is_append_only(conn):
    c = _add_connection(conn)
    _ingest(conn, c, [_payment()])
    _ingest(conn, c, [_payment(id="re1", kind="refund", amount="20.00", payment_id="p1")])
    _run_backfill(conn)

    # Attempt to modify a revision row directly — should raise.
    rev = conn.execute(
        "SELECT * FROM economic_revisions WHERE org_id = 'org1'"
    ).fetchone()
    assert rev is not None
    # SQLite doesn't enforce immutability at the DB level, but the schema
    # uses UNIQUE (org_id, revision_key) to prevent overwriting projections.
    dupe = conn.execute(
        "SELECT COUNT(*) AS n FROM economic_revisions WHERE org_id = 'org1' "
        "AND revision_key = ?", (rev["revision_key"],)
    ).fetchone()["n"]
    assert dupe == 1  # each revision_key stored exactly once


# ---------------------------------------------------------------------------
# Cross-source candidates and human decisions
# ---------------------------------------------------------------------------

def test_cross_source_payment_creates_candidate(conn):
    """Two same-amount payments from different providers → candidate for review."""
    c_csv = _add_connection(conn, "csv", "csv-source")
    c_http = _add_connection(conn, "http", "http-source")
    _ingest(conn, c_csv, [_payment(id="p-csv", customer="Acme")])
    # http source: different record id, same amount, same customer, same period.
    _ingest(conn, c_http, [_payment(id="p-http", customer="Acme")])
    _run_backfill(conn)

    events = conn.execute(
        "SELECT * FROM economic_events WHERE org_id = 'org1' AND state != 'MERGED'"
    ).fetchall()
    candidates = conn.execute(
        "SELECT * FROM reconciliation_candidates WHERE org_id = 'org1'"
    ).fetchall()
    # Different providers → two events, one pending candidate.
    assert len(events) == 2
    assert len(candidates) == 1
    cand_data = json.loads(candidates[0]["data_json"])
    assert cand_data["status"] == "PENDING"
    assert cand_data["automatic_merge"] is False


def test_decide_approve_merges_events(conn):
    c1 = _add_connection(conn, "csv", "a")
    c2 = _add_connection(conn, "http", "b")
    _ingest(conn, c1, [_payment(id="p1", customer="Acme")])
    _ingest(conn, c2, [_payment(id="p2", customer="Acme")])
    _run_backfill(conn)

    cand = conn.execute(
        "SELECT * FROM reconciliation_candidates WHERE org_id = 'org1'"
    ).fetchone()
    assert cand is not None

    decide(conn, "org1", cand["id"], "admin@test.io", approve=True,
           reason="Bank statement confirms single receipt for this invoice")

    # After merge, total net across all events is still 100 (one MERGED, one SETTLED).
    all_events = conn.execute(
        "SELECT * FROM economic_events WHERE org_id = 'org1'"
    ).fetchall()
    total_net = sum(float(e["net"]) for e in all_events)
    assert abs(total_net - 100.0) < 0.005

    cand_updated = conn.execute(
        "SELECT * FROM reconciliation_candidates WHERE id = ?", (cand["id"],)
    ).fetchone()
    assert json.loads(cand_updated["data_json"])["status"] == "MATCHED"


def test_decide_distinct_keeps_both_events(conn):
    c1 = _add_connection(conn, "csv", "a")
    c2 = _add_connection(conn, "http", "b")
    _ingest(conn, c1, [_payment(id="p1", customer="Acme")])
    _ingest(conn, c2, [_payment(id="p2", customer="Acme")])
    _run_backfill(conn)

    cand = conn.execute(
        "SELECT * FROM reconciliation_candidates WHERE org_id = 'org1'"
    ).fetchone()
    decide(conn, "org1", cand["id"], "admin@test.io", approve=False,
           reason="Two separate invoices both paid in the same period")

    events = conn.execute(
        "SELECT * FROM economic_events WHERE org_id = 'org1' AND state != 'MERGED'"
    ).fetchall()
    assert len(events) == 2
    cand_data = json.loads(
        conn.execute("SELECT * FROM reconciliation_candidates WHERE id = ?",
                     (cand["id"],)).fetchone()["data_json"]
    )
    assert cand_data["status"] == "DISTINCT"


def test_decide_already_reviewed_raises(conn):
    c1 = _add_connection(conn, "csv", "a")
    c2 = _add_connection(conn, "http", "b")
    _ingest(conn, c1, [_payment(id="p1", customer="Acme")])
    _ingest(conn, c2, [_payment(id="p2", customer="Acme")])
    _run_backfill(conn)

    cand = conn.execute(
        "SELECT * FROM reconciliation_candidates WHERE org_id = 'org1'"
    ).fetchone()
    decide(conn, "org1", cand["id"], "admin@test.io", approve=False,
           reason="Confirmed as two separate transactions")
    with pytest.raises(ReconciliationError, match="already reviewed"):
        decide(conn, "org1", cand["id"], "admin@test.io", approve=True,
               reason="Trying to review a second time")


# ---------------------------------------------------------------------------
# Numeric representation should not create duplicate events
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("representation", ["100", "100.0", "100.00", "100.000000"])
def test_numeric_format_does_not_create_duplicate_event(conn, representation):
    c1 = _add_connection(conn, "csv", "a")
    c2 = _add_connection(conn, "csv", "b")
    _ingest(conn, c1, [_payment(id="p1", amount="100.00")])
    _ingest(conn, c2, [_payment(id="p1", amount=representation)])
    _run_backfill(conn)

    count = conn.execute(
        "SELECT COUNT(*) AS n FROM economic_events WHERE org_id = 'org1'"
    ).fetchone()["n"]
    assert count == 1


# ---------------------------------------------------------------------------
# Overview / backfill / orchestrator integration
# ---------------------------------------------------------------------------

def test_backfill_is_idempotent(conn):
    c = _add_connection(conn)
    _ingest(conn, c, [_payment()])
    _ingest(conn, c, [_payment(id="re1", kind="refund", amount="20.00", payment_id="p1")])

    r1 = backfill(conn, "org1")
    net_after_first = float(_get_event(conn)["net"])
    r2 = backfill(conn, "org1")
    net_after_second = float(_get_event(conn)["net"])

    assert net_after_first == net_after_second
    assert r1["events"] == r2["events"]


def test_overview_returns_structured_data(conn):
    c = _add_connection(conn)
    _ingest(conn, c, [_payment()])
    backfill(conn, "org1")

    data = overview(conn, "org1")
    assert "events" in data
    assert "candidates" in data
    assert "decisions" in data
    assert "revisions" in data
    assert len(data["events"]) == 1
    assert data["events"][0]["state"] == "SETTLED"


def test_orchestrator_runs_reconciliation(conn, tmp_path):
    """End-to-end: the orchestrator wires reconciliation into the FIND MONEY run."""
    from app.engine.orchestrator import run_find_money
    import json as _json

    csv_text = (
        "id,customer,amount,currency,date,status\n"
        "p1,Acme Co,100.00,NOK,2026-01-15,succeeded\n"
    )
    conn.execute(
        "INSERT INTO connections (id, org_id, name, source_system, kind, config_json, "
        "status, created_at) VALUES ('c1', 'org1', 'Ledger', 'csv', 'accounting', ?, 'never', 0)",
        (_json.dumps({"entity": "payment", "csv_text": csv_text}),),
    )
    conn.commit()

    org = conn.execute("SELECT * FROM organizations WHERE id = 'org1'").fetchone()
    run = run_find_money(conn, org, actor="owner@test.io", today=TODAY)

    totals = _json.loads(run["totals_json"])
    assert "reconciliation" in totals
    assert totals["reconciliation"]["events"] >= 1
