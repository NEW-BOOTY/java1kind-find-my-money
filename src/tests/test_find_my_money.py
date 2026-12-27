"""FIND MY MONEY test suite.

Copyright (c) Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

import json
import sys
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import db as dbmod, normalize, results, security  # noqa: E402
from app.connectors.base import ConnectorError, get_connector  # noqa: E402
from app.connectors import mappers  # noqa: E402
from app.engine import detectors, orchestrator  # noqa: E402

TODAY = date(2026, 3, 1)


@pytest.fixture()
def conn(tmp_path):
    c = dbmod.init_db(tmp_path / "test.db")
    yield c
    c.close()


@pytest.fixture()
def org(conn):
    conn.execute(
        "INSERT INTO users (id, email, display_name, password_hash, is_owner, created_at) "
        "VALUES ('u1', 'owner@test.io', 'Owner', 'x', 1, 0)")
    conn.execute(
        "INSERT INTO organizations (id, name, base_currency, owner_id, created_at) "
        "VALUES ('org1', 'Test Co', 'NOK', 'u1', 0)")
    conn.execute("INSERT INTO memberships (user_id, org_id, role) VALUES ('u1', 'org1', 'owner')")
    conn.commit()
    return conn.execute("SELECT * FROM organizations WHERE id = 'org1'").fetchone()


def add_connection(conn, system="csv", cfg=None, cid="c1"):
    conn.execute(
        "INSERT INTO connections (id, org_id, name, source_system, kind, config_json, status, "
        "created_at) VALUES (?, 'org1', 'Src', ?, 'accounting', ?, 'never', 0)",
        (cid, system, json.dumps(cfg or {})))
    conn.commit()
    return conn.execute("SELECT * FROM connections WHERE id = ?", (cid,)).fetchone()


def ingest(conn, org_row, connection, records):
    return normalize.ingest_records(conn, org_row["id"], connection, records)


# ---------------------------------------------------------------------------
# Money math - the screenshot acceptance scenario
# ---------------------------------------------------------------------------

def test_expected_value_matches_live_app_math():
    # Live app: NOK 123.45 at stake, overdue invoices, expected NOK 67.90.
    assert detectors.expected(123.45, 0.55) == 67.90


def test_overdue_invoice_screenshot_scenario(conn, org):
    c = add_connection(conn)
    ingest(conn, org, c, [{
        "id": "contract-invoice", "kind": "invoice", "amount": "123.45",
        "currency": "NOK", "date": "2025-01-01", "customer": "Test customer",
        "due_date": "2025-01-15", "status": "unpaid"}])
    result = detectors.detect_overdue_invoices(conn, "org1", date(2026, 10, 10))
    assert result["status"] == "ok"
    assert len(result["findings"]) == 1
    f = result["findings"][0]
    assert f["amount_at_stake"] == 123.45
    assert f["expected_value"] == 67.90
    assert f["evidence"]["oldest_days_overdue"] == 633
    assert f["evidence"]["source_records"][0]["record"]["id"] == "contract-invoice"
    assert f["evidence"]["source_records"][0]["content_hash"]


def test_detector_insufficient_evidence_when_inputs_missing(conn, org):
    result = detectors.detect_failed_payments(conn, "org1", TODAY)
    assert result["status"] == "insufficient_evidence"
    assert result["findings"] == []


# ---------------------------------------------------------------------------
# Connectors + normalization
# ---------------------------------------------------------------------------

def test_csv_connector_parses_and_labels():
    connector = get_connector("csv", {
        "entity": "invoice",
        "csv_text": "id,customer,amount\ninv-1,Acme,10.50\ninv-2,Beta,20.00\n"})
    records = connector.fetch()
    assert len(records) == 2
    assert records[0]["kind"] == "invoice"
    assert records[0]["customer"] == "Acme"


def test_csv_connector_rejects_bad_kind():
    connector = get_connector("csv", {"entity": "bogus", "csv_text": "id\n1\n"})
    with pytest.raises(ConnectorError):
        connector.fetch()


def test_ingest_dedupes_by_content_hash(conn, org):
    c = add_connection(conn)
    rec = {"id": "inv-1", "kind": "invoice", "amount": "10.00", "currency": "USD",
           "date": "2026-01-01", "customer": "Acme", "status": "paid"}
    first = ingest(conn, org, c, [rec])
    second = ingest(conn, org, c, [rec])
    assert first["new"] == 1 and second["duplicates"] == 1
    changed = dict(rec, amount="11.00")
    third = ingest(conn, org, c, [changed])
    assert third["new"] == 1  # changed content is a new source record...
    count = conn.execute("SELECT COUNT(*) AS n FROM entities WHERE org_id = 'org1'").fetchone()["n"]
    assert count == 1         # ...but the entity projection is replaced, not duplicated


def test_http_connector_against_local_server(conn, org, monkeypatch):
    monkeypatch.setenv("FMM_ALLOW_PRIVATE_CONNECTORS", "1")
    payload = [{"id": "inv-9", "kind": "invoice", "amount": "42.00", "currency": "USD",
                "date": "2026-01-01", "customer": "HTTP Co", "status": "paid"}]

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        connector = get_connector("http", {"url": f"http://127.0.0.1:{server.server_port}/ledger"})
        records = connector.fetch()
        assert records[0]["id"] == "inv-9"
    finally:
        server.shutdown()


def test_http_connector_surfaces_errors():
    connector = get_connector("http", {"url": "http://127.0.0.1:1/unreachable"})
    with pytest.raises(ConnectorError):
        connector.fetch()


# ---------------------------------------------------------------------------
# Provider mappers
# ---------------------------------------------------------------------------

def test_quickbooks_mapper():
    rec = mappers.map_quickbooks({
        "Id": "77", "EntityType": "Invoice", "TotalAmt": 250.0, "Balance": 250.0,
        "CustomerRef": {"name": "QB Customer"}, "CurrencyRef": {"value": "USD"},
        "TxnDate": "2026-01-01", "DueDate": "2026-01-31", "Line": []})
    assert rec["kind"] == "invoice" and rec["status"] == "unpaid"
    assert rec["amount"] == "250.00"


def test_stripe_mapper():
    charge = mappers.map_stripe({"id": "ch_1", "object": "charge", "amount": 12345,
                                 "currency": "nok", "status": "succeeded", "created": 1767225600})
    assert charge["kind"] == "payment" and charge["amount"] == "123.45"
    assert charge["currency"] == "NOK" and charge["status"] == "succeeded"
    failed = mappers.map_stripe({"id": "ch_2", "object": "charge", "amount": 100,
                                  "currency": "usd", "status": "failed", "created": 1767225600})
    assert failed["status"] == "failed"


def test_hubspot_mapper():
    deal = mappers.map_hubspot({"id": "55", "properties": {
        "dealname": "Big Deal", "amount": "9000", "dealstage": "closedwon",
        "createdate": "2026-01-01T00:00:00Z"}})
    assert deal["kind"] == "opportunity" and deal["status"] == "won"


# ---------------------------------------------------------------------------
# Detectors over the shared fixture scenario
# ---------------------------------------------------------------------------

FIXTURE_RECORDS = [
    {"id": "inv-1", "kind": "invoice", "amount": "1000.00", "currency": "NOK",
     "date": "2026-01-05", "due_date": "2026-02-04", "status": "unpaid", "customer": "Late Co"},
    {"id": "pay-f1", "kind": "payment", "amount": "300.00", "currency": "NOK",
     "date": "2026-02-01", "status": "failed", "customer": "Late Co"},
    {"id": "pay-d1", "kind": "payment", "amount": "499.00", "currency": "NOK",
     "date": "2026-02-10", "status": "succeeded", "customer": "Cloud Vendor"},
    {"id": "pay-d2", "kind": "payment", "amount": "499.00", "currency": "NOK",
     "date": "2026-02-12", "status": "succeeded", "customer": "Cloud Vendor"},
    {"id": "exp-1", "kind": "expense", "amount": "1000.00", "currency": "NOK",
     "date": "2026-01-15", "vendor": "OfficeLand", "product": "Supplies"},
    {"id": "exp-2", "kind": "expense", "amount": "1250.00", "currency": "NOK",
     "date": "2026-02-15", "vendor": "OfficeLand", "product": "Supplies"},
    {"id": "sub-1", "kind": "subscription", "amount": "900.00", "currency": "NOK",
     "period": "monthly", "status": "active", "product": "LegacyCRM",
     "last_used_days_ago": 120, "category": "crm"},
    {"id": "sub-2", "kind": "subscription", "amount": "300.00", "currency": "NOK",
     "period": "monthly", "status": "active", "product": "ChatPro", "category": "communication"},
    {"id": "sub-3", "kind": "subscription", "amount": "250.00", "currency": "NOK",
     "period": "monthly", "status": "active", "product": "TeamChat", "category": "communication"},
    {"id": "lead-1", "kind": "lead", "amount": "15000.00", "currency": "NOK",
     "date": "2026-02-01", "status": "new", "company": "Prospect One"},
    {"id": "opp-1", "kind": "opportunity", "amount": "25000.00", "currency": "NOK",
     "date": "2026-01-20", "status": "quote_sent", "customer": "Acme AS"},
    {"id": "con-1", "kind": "contract", "amount": "60000.00", "currency": "NOK",
     "date": "2025-03-20", "renews_at": "2026-03-20", "status": "active", "customer": "Acme AS"},
    {"id": "inv-m1", "kind": "invoice", "amount": "2000.00", "currency": "NOK",
     "date": "2026-01-10", "due_date": "2026-02-09", "status": "paid",
     "customer": "Budget Bygg AS", "product": "Consulting", "cost_amount": "1900.00"},
]


@pytest.fixture()
def loaded(conn, org):
    c = add_connection(conn)
    ingest(conn, org, c, FIXTURE_RECORDS)
    conn.commit()
    return conn


def test_failed_and_duplicate_payments(loaded):
    failed = detectors.detect_failed_payments(loaded, "org1", TODAY)
    assert failed["findings"][0]["amount_at_stake"] == 300.00
    dup = detectors.detect_duplicate_payments(loaded, "org1", TODAY)
    assert len(dup["findings"]) == 1
    assert dup["findings"][0]["amount_at_stake"] == 499.00
    assert dup["findings"][0]["expected_value"] == 449.10


def test_price_creep_and_saas(loaded):
    creep = detectors.detect_vendor_price_creep(loaded, "org1", TODAY)
    assert len(creep["findings"]) == 1
    assert creep["findings"][0]["evidence"]["increase_pct"] == 25.0
    unused = detectors.detect_unused_saas(loaded, "org1", TODAY)
    assert len(unused["findings"]) == 1
    assert unused["findings"][0]["amount_at_stake"] == 10800.00
    dup_sw = detectors.detect_duplicate_software(loaded, "org1", TODAY)
    assert len(dup_sw["findings"]) == 1
    assert dup_sw["findings"][0]["amount_at_stake"] == 3000.00


def test_pipeline_detectors(loaded):
    leads = detectors.detect_missed_leads(loaded, "org1", TODAY)
    assert leads["findings"][0]["amount_at_stake"] == 15000.00
    quotes = detectors.detect_abandoned_quotes(loaded, "org1", TODAY)
    assert quotes["findings"][0]["amount_at_stake"] == 25000.00
    margin = detectors.detect_low_margin_customers(loaded, "org1", TODAY)
    assert len(margin["findings"]) == 1  # Budget Bygg at 5% margin
    from app.engine.opportunities import detect_renewals
    renewals = detect_renewals(loaded, "org1", TODAY)
    assert len(renewals["findings"]) == 1  # renews 2026-03-20, 19 days out


# ---------------------------------------------------------------------------
# Orchestrator + results lifecycle
# ---------------------------------------------------------------------------

def test_run_end_to_end_and_idempotent(conn, org, tmp_path):
    csv_text = ("id,customer,amount,currency,date,due_date,status\n"
                "inv-1,Late Co,1000.00,NOK,2026-01-05,2026-02-04,unpaid\n")
    add_connection(conn, cfg={"entity": "invoice", "csv_text": csv_text})
    run = orchestrator.run_find_money(conn, org, actor="owner@test.io", today=TODAY)
    assert run["status"] == "ok"
    totals = json.loads(run["totals_json"])
    assert totals["money_found_expected"] >= 550.00
    assert totals["graph"]["nodes"] >= 3
    # Second run: source records dedupe, open findings are replaced not stacked.
    run2 = orchestrator.run_find_money(conn, org, actor="owner@test.io", today=TODAY)
    open_count = conn.execute(
        "SELECT COUNT(*) AS n FROM findings WHERE org_id = 'org1' AND status = 'open'"
    ).fetchone()["n"]
    first_count = conn.execute(
        "SELECT COUNT(*) AS n FROM findings WHERE run_id = ?", (run["id"],)).fetchone()["n"]
    assert open_count == first_count
    assert json.loads(run2["totals_json"])["money_found_expected"] == totals["money_found_expected"]


def test_claim_verify_lifecycle(conn, org):
    c = add_connection(conn)
    ingest(conn, org, c, [FIXTURE_RECORDS[0]])
    run = orchestrator.run_find_money(conn, org, actor="owner@test.io", today=TODAY)
    finding = conn.execute(
        "SELECT * FROM findings WHERE org_id = 'org1' AND status = 'open' LIMIT 1").fetchone()
    assert finding is not None
    claim = results.record_claim(conn, finding["id"], "org1", 400.0, "Called the customer",
                                 actor="owner@test.io")
    totals = orchestrator.compute_totals(conn, "org1")
    assert totals["claimed_unverified"] == 400.0 and totals["verified_profit"] == 0.0
    with pytest.raises(results.ResultError):
        results.verify_result(conn, claim["id"], "org1", "  ", actor="owner@test.io")
    results.verify_result(conn, claim["id"], "org1", "Bank entry 2026-03-05 ref 991",
                          actor="owner@test.io")
    totals = orchestrator.compute_totals(conn, "org1")
    assert totals["verified_profit"] == 400.0 and totals["claimed_unverified"] == 0.0
    assert dbmod.verify_audit_chain(conn)


def test_security_password_and_session(conn, org):
    hashed = security.hash_password("correct horse battery")
    assert security.verify_password("correct horse battery", hashed)
    assert not security.verify_password("wrong", hashed)
    token, csrf = security.create_session(conn, "u1")
    row = security.get_session_user(conn, token)
    assert row["email"] == "owner@test.io"
    assert security.check_csrf(row, csrf)
    assert not security.check_csrf(row, "bogus")
    security.destroy_session(conn, token)
    assert security.get_session_user(conn, token) is None


# ---------------------------------------------------------------------------
# Web layer
# ---------------------------------------------------------------------------

def test_web_setup_dashboard_run_claim_verify(tmp_path):
    from fastapi.testclient import TestClient
    from app.web.app import create_app

    client = TestClient(create_app(tmp_path / "web.db"))
    assert client.get("/health").json()["status"] == "healthy"
    resp = client.post("/setup", data={
        "display_name": "Owner", "email": "owner@web.io", "password": "long-password-1",
        "org_name": "Web Co", "base_currency": "NOK"}, follow_redirects=False)
    assert resp.status_code == 303
    page = client.get("/dashboard")
    assert page.status_code == 200 and "FIND MY MONEY" in page.text

    # CSRF: a POST without the token must not execute.
    blocked = client.post("/run", data={"org": "x"}, follow_redirects=False)
    assert blocked.status_code == 303 and "/login" in blocked.headers["location"]

    # Extract the real CSRF token + org id from the dashboard and run for real.
    import re
    csrf = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
    org_id = re.search(r'/connections\?org=([a-z0-9_]+)', page.text).group(1)
    conn_resp = client.post("/connections", data={
        "csrf": csrf, "org": org_id, "source_system": "csv", "name": "Ledger",
        "entity": "invoice",
        "csv_text": "id,customer,amount,currency,date,due_date,status\n"
                    "inv-1,Late Co,1000.00,NOK,2026-01-05,2026-02-04,unpaid"},
        follow_redirects=False)
    assert conn_resp.status_code == 303
    run_resp = client.post("/run", data={"csrf": csrf, "org": org_id}, follow_redirects=True)
    assert run_resp.status_code == 200
    assert "550.00" in run_resp.text  # 1000 x 0.55 expected value on the dashboard
    assert "Collect overdue invoices from Late Co" in run_resp.text
