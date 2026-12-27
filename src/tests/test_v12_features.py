"""v1.2.0 commercial-release feature tests.

Covers: vault encryption at rest, per-currency totals, entity identity
across connections, finding persistence across runs, per-detector error
isolation, SSRF DNS resolution checks, file upload + kind auto-detection,
sample-data loading, data export, and the trial/subscription access gate.

Copyright © 2026 Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

import json
import time
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app import crypto_vault, db as dbmod
from app.connectors.base import ConnectorError
from app.connectors.http_connector import _assert_url_allowed
from app.engine import orchestrator, roi
from app.web.app import _detect_csv_kind, create_app

TODAY = date(2026, 2, 1)


@pytest.fixture()
def conn(tmp_path):
    c = dbmod.init_db(tmp_path / "v12.db")
    yield c
    c.close()


@pytest.fixture()
def org(conn):
    conn.execute(
        "INSERT INTO users (id, email, display_name, password_hash, is_owner, created_at) "
        "VALUES ('u1', 'owner@test.io', 'Owner', 'x', 1, ?)", (time.time(),))
    conn.execute(
        "INSERT INTO organizations (id, name, base_currency, owner_id, created_at) "
        "VALUES ('org1', 'Test Co', 'USD', 'u1', ?)", (time.time(),))
    conn.execute("INSERT INTO memberships (user_id, org_id, role) VALUES ('u1', 'org1', 'owner')")
    conn.commit()
    return conn.execute("SELECT * FROM organizations WHERE id = 'org1'").fetchone()


def _add_csv(conn, org_id, name, entity, csv_text, cid):
    conn.execute(
        "INSERT INTO connections (id, org_id, name, source_system, kind, config_json, status, created_at) "
        "VALUES (?,?,?, 'csv', 'accounting', ?, 'never', ?)",
        (cid, org_id, name,
         json.dumps(crypto_vault.encrypt_config({"entity": entity, "csv_text": csv_text})),
         time.time()))
    conn.commit()


INVOICES = (
    "id,customer,amount,currency,date,due_date,status\n"
    "inv-1,Acme LLC,1000,USD,2025-12-01,2025-12-15,unpaid\n"
    "inv-2,Beta LLC,2000,USD,2025-12-01,2025-12-20,unpaid\n"
)
INVOICES_EUR = (
    "id,customer,amount,currency,date,due_date,status\n"
    "inv-9,Euro Co,500,EUR,2025-12-01,2025-12-15,unpaid\n"
)


# -- vault -------------------------------------------------------------------

def test_vault_roundtrip_and_tamper():
    enc = crypto_vault.encrypt_text("secret-token-123")
    assert enc.startswith("v1:")
    assert "secret-token-123" not in enc
    assert crypto_vault.decrypt_text(enc) == "secret-token-123"
    with pytest.raises(ValueError):
        crypto_vault.decrypt_text(enc[:-4] + "AAAA")


def test_vault_config_only_encrypts_secret_keys():
    cfg = crypto_vault.encrypt_config(
        {"entity": "invoice", "csv_text": "a,b\n1,2", "token": "tok", "url": "https://x"})
    assert cfg["entity"] == "invoice" and cfg["url"] == "https://x"
    assert cfg["csv_text"].startswith("v1:") and cfg["token"].startswith("v1:")
    back = crypto_vault.decrypt_config(cfg)
    assert back["csv_text"] == "a,b\n1,2" and back["token"] == "tok"


def test_connection_config_encrypted_at_rest(conn, org):
    _add_csv(conn, "org1", "Invoices", "invoice", INVOICES, "conn_enc")
    raw = conn.execute(
        "SELECT config_json FROM connections WHERE id = 'conn_enc'").fetchone()["config_json"]
    assert "Acme LLC" not in raw  # CSV body is not plaintext in the DB
    run = orchestrator.run_find_money(conn, org, actor="owner@test.io", today=TODAY)
    assert run["status"] in ("ok", "partial")


# -- correctness ---------------------------------------------------------------

def test_totals_never_mix_currencies(conn, org):
    _add_csv(conn, "org1", "USD invoices", "invoice", INVOICES, "conn_usd")
    _add_csv(conn, "org1", "EUR invoices", "invoice", INVOICES_EUR, "conn_eur")
    orchestrator.run_find_money(conn, org, actor="owner@test.io", today=TODAY)
    totals = orchestrator.compute_totals(conn, "org1", "USD")
    # Invariant: each bucket equals exactly the open findings in that
    # currency — no EUR value is ever folded into the USD headline.
    sums = {r["currency"]: r["t"] for r in conn.execute(
        "SELECT currency, SUM(expected_value) AS t FROM findings "
        "WHERE org_id = 'org1' AND status = 'open' GROUP BY currency").fetchall()}
    assert sums.get("EUR", 0) > 0 and sums.get("USD", 0) > 0
    assert totals["money_found_expected"] == pytest.approx(sums["USD"], abs=0.01)
    assert totals["other_currencies"]["EUR"]["money_found_expected"] == pytest.approx(
        sums["EUR"], abs=0.01)


def test_executive_summary_never_mixes_currencies():
    # Regression: the summary used to sum expected values across currencies
    # and label the total with the base currency (NOK findings reported as
    # "USD 91,091.96"). Totals must be stated per currency.
    def finding(title, currency, value):
        return {"title": title, "currency": currency, "expected_value": value,
                "amount_at_stake": value, "confidence": "high", "effort": 1,
                "days_to_value": 7}
    ranked = roi.rank([
        finding("NOK finding A", "NOK", 60_000.00),
        finding("NOK finding B", "NOK", 31_091.96),
        finding("USD finding", "USD", 100.00),
    ])
    summary = roi.executive_summary(ranked, "USD")
    headline = summary.splitlines()[0]
    assert "NOK 91,091.96" in headline
    assert "USD 100.00" in headline
    assert "USD 91,191.96" not in headline  # the old cross-currency sum
    # Single-currency runs keep the original wording, in that currency.
    nok_only = roi.executive_summary(ranked[:2], "USD")
    assert nok_only.splitlines()[0].startswith(
        "2 findings worth an expected NOK 91,091.96.")


def test_same_record_from_two_connections_does_not_overwrite(conn, org):
    _add_csv(conn, "org1", "Source A", "invoice", INVOICES, "conn_a")
    _add_csv(conn, "org1", "Source B", "invoice", INVOICES, "conn_b")
    orchestrator.run_find_money(conn, org, actor="owner@test.io", today=TODAY)
    n = conn.execute(
        "SELECT COUNT(*) AS n FROM entities WHERE org_id = 'org1' AND entity_type = 'invoice'"
    ).fetchone()["n"]
    assert n == 4  # 2 invoices x 2 connections


def test_finding_identity_persists_across_runs(conn, org):
    _add_csv(conn, "org1", "Invoices", "invoice", INVOICES, "conn_p")
    orchestrator.run_find_money(conn, org, actor="owner@test.io", today=TODAY)
    first = {r["id"] for r in conn.execute(
        "SELECT id FROM findings WHERE org_id = 'org1' AND status = 'open'").fetchall()}
    assert first
    orchestrator.run_find_money(conn, org, actor="owner@test.io", today=TODAY)
    second = {r["id"] for r in conn.execute(
        "SELECT id FROM findings WHERE org_id = 'org1' AND status = 'open'").fetchall()}
    assert first == second


def test_one_detector_failure_does_not_kill_run(conn, org, monkeypatch):
    _add_csv(conn, "org1", "Invoices", "invoice", INVOICES, "conn_d")
    from app.engine import detectors as leak

    def boom(c, org_id, today):
        raise RuntimeError("detector exploded")

    patched = [(n, boom if n == "overdue_invoices" else fn) for n, fn in leak.DETECTORS]
    monkeypatch.setattr(leak, "DETECTORS", patched)
    run = orchestrator.run_find_money(conn, org, actor="owner@test.io", today=TODAY)
    assert run["status"] == "partial"
    status = json.loads(run["detector_status_json"])
    assert status["overdue_invoices"]["status"] == "error"


# -- SSRF ----------------------------------------------------------------------

def test_ssrf_blocks_dns_name_resolving_to_private(monkeypatch):
    import socket

    def fake_getaddrinfo(host, *a, **kw):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.1.50", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    with pytest.raises(ConnectorError):
        _assert_url_allowed("https://evil.example.com/ledger")


def test_ssrf_requires_https_for_public_endpoints():
    with pytest.raises(ConnectorError):
        _assert_url_allowed("http://203.0.113.10/ledger")


# -- web: upload / sample / export / gate ---------------------------------------

@pytest.fixture()
def client(tmp_path):
    return TestClient(create_app(tmp_path / "web.db"))


def _register(client, email="owner@biz.io"):
    r = client.post("/register", data={
        "display_name": "Biz Owner", "email": email,
        "password": "owner-pass-123", "org_name": "Biz Co",
        "base_currency": "USD"})
    assert r.status_code in (200, 303)
    return r


def _csrf_and_org(client):
    r = client.get("/dashboard")
    import re
    m = re.search(r'name="csrf" value="([^"]+)"', r.text)
    org_m = re.search(r'/orgs/([A-Za-z0-9_]+)/export', r.text)
    return (m.group(1) if m else None), (org_m.group(1) if org_m else None)


def test_detect_csv_kind():
    assert _detect_csv_kind(["id", "customer", "due_date"], "") == "invoice"
    assert _detect_csv_kind(["id", "seats", "plan"], "") == "subscription"
    assert _detect_csv_kind([], "payments-export.csv") == "payment"
    assert _detect_csv_kind(["id", "amount"], "") == "invoice"


def test_upload_csv_with_auto_detect(client):
    _register(client)
    csrf, org_id = _csrf_and_org(client)
    assert csrf and org_id
    r = client.post("/connections", data={
        "csrf": csrf, "org": org_id, "source_system": "csv",
        "name": "", "entity": "auto",
    }, files={"csv_file": ("invoices.csv", INVOICES, "text/csv")})
    assert r.status_code in (200, 303)
    dash = client.get(f"/dashboard?org={org_id}")
    assert "Your data" in dash.text


def test_sample_data_and_export(client):
    _register(client)
    csrf, org_id = _csrf_and_org(client)
    r = client.post("/connections/sample", data={"csrf": csrf, "org": org_id})
    assert r.status_code in (200, 303)
    r = client.get(f"/orgs/{org_id}/export")
    assert r.status_code == 200
    payload = r.json()
    assert payload["organization"]["id"] == org_id
    names = [c["name"] for c in payload["connections"]]
    assert any(n.startswith("Sample") for n in names)
    # Export must not leak connection secrets or CSV bodies.
    assert "csv_text" not in r.text and "token" not in r.text


def test_access_state_trial_and_expiry(monkeypatch):
    from app import billing

    class FakeOrg(dict):
        pass

    monkeypatch.setattr(billing, "is_configured", lambda: True)
    monkeypatch.setattr(billing, "has_active_subscription", lambda c, o: False)
    import sqlite3
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    fresh = {"id": "o1", "created_at": time.time()}
    allowed, state = billing.access_state(c, fresh)
    assert allowed and state == "trial"
    old = {"id": "o1", "created_at": time.time() - (billing.TRIAL_DAYS + 2) * 86400}
    allowed, state = billing.access_state(c, old)
    assert not allowed and state == "expired"
