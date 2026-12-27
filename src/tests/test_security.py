# Copyright © 2026 Devin B. Royal. All Rights Reserved.

"""Security regression tests - Purple Team remediation for FIND MY MONEY.

Each test encodes a finding from SECURITY_ASSESSMENT.md so the weakness can
never silently return: FIND ONCE -> FIX ONCE -> TEST FOREVER.

"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db as dbmod, security
from app.connectors.base import get_connector
from app.connectors.base import ConnectorError
from app.connectors.http_connector import _assert_url_allowed
from app.web.app import create_app

PASSWORD = "password-regression-1"


def _csrf(html: str) -> str:
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


def _org(html: str) -> str:
    return re.search(r"/connections\?org=([a-z0-9_]+)", html).group(1)


@pytest.fixture()
def client(tmp_path: Path):
    c = TestClient(create_app(tmp_path / "sec.db"))
    c._db_path = tmp_path / "sec.db"  # test convenience: the app's database file
    return c


def _setup_owner(client: TestClient, email: str = "owner@sec.io") -> TestClient:
    client.post("/setup", data={"display_name": "Owner", "email": email,
                                "password": PASSWORD, "org_name": "SecOrg",
                                "base_currency": "USD"})
    return client


# F-01: login throttling ------------------------------------------------------

def test_login_throttle_locks_after_repeated_failures(client):
    _setup_owner(client)
    attacker = TestClient(client.app)
    for _ in range(security.MAX_LOGIN_FAILURES):
        r = attacker.post("/login", data={"email": "owner@sec.io", "password": "wrong"})
        assert "Invalid email or password" in r.text
    r = attacker.post("/login", data={"email": "owner@sec.io", "password": PASSWORD})
    assert "Too many failed attempts" in r.text


def test_login_clears_failures_on_success(client):
    _setup_owner(client)
    c = TestClient(client.app)
    c.post("/login", data={"email": "owner@sec.io", "password": "wrong"})
    r = c.post("/login", data={"email": "owner@sec.io", "password": PASSWORD},
               follow_redirects=False)
    assert r.status_code == 303


def test_login_unknown_user_gets_same_error(client):
    _setup_owner(client)
    r = TestClient(client.app).post(
        "/login", data={"email": "ghost@sec.io", "password": "whatever-123"})
    assert "Invalid email or password" in r.text


# F-02: SSRF guard --------------------------------------------------------------

@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8000/ledger",
    "http://localhost/ledger",
    "http://[::1]/ledger",
    "http://169.254.169.254/latest/meta-data/",
    "http://10.0.0.5/ledger",
    "http://192.168.1.10/ledger",
    "http://172.16.0.9/ledger",
    "ftp://example.com/file",
])
def test_ssrf_guard_blocks_non_public_targets(url):
    with pytest.raises(ConnectorError):
        _assert_url_allowed(url)


def test_ssrf_guard_allows_public_https():
    _assert_url_allowed("https://api.example.com/ledger")


def test_ssrf_guard_opt_in_for_trusted_local(monkeypatch):
    monkeypatch.setenv("FMM_ALLOW_PRIVATE_CONNECTORS", "1")
    _assert_url_allowed("http://127.0.0.1:9999/ledger")


def test_http_connector_refuses_loopback_by_default():
    connector = get_connector("http", {"url": "http://127.0.0.1:1/ledger"})
    with pytest.raises(ConnectorError):
        connector.fetch()


# F-03: security headers ---------------------------------------------------------

def test_security_headers_present(client):
    r = client.get("/health")
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]


# F-04 + F-10: function-level authorization + denial telemetry -------------------

def test_member_cannot_sync_and_denial_is_audited(client, tmp_path):
    _setup_owner(client)
    dash = client.get("/dashboard").text
    org = _org(dash)
    client.post("/connections", data={
        "csrf": _csrf(dash), "org": org, "source_system": "csv", "name": "L",
        "entity": "invoice",
        "csv_text": "id,customer,amount,currency,date,due_date,status\n"
                    "i1,C,10.00,USD,2026-01-01,2026-02-01,unpaid"})
    conn = dbmod.init_db(tmp_path / "sec.db")
    conn_id = conn.execute("SELECT id FROM connections").fetchone()["id"]
    conn.execute(
        "INSERT INTO users (id, email, display_name, password_hash, is_owner, created_at) "
        "VALUES ('uMem', 'mem@sec.io', 'Mem', ?, 0, ?)",
        (security.hash_password(PASSWORD), time.time()))
    conn.execute("INSERT INTO memberships (user_id, org_id, role) VALUES ('uMem', ?, 'member')",
                 (org,))
    conn.commit(); conn.close()

    member = TestClient(client.app)
    member.post("/login", data={"email": "mem@sec.io", "password": PASSWORD})
    csrf_m = _csrf(member.get("/dashboard").text)
    member.post(f"/connections/{conn_id}/sync", data={"csrf": csrf_m, "org": org})

    conn = dbmod.init_db(tmp_path / "sec.db")
    row = conn.execute("SELECT last_sync_at FROM connections WHERE id = ?",
                       (conn_id,)).fetchone()
    denied = conn.execute(
        "SELECT COUNT(*) AS n FROM audit_log WHERE action = 'authz.denied'").fetchone()["n"]
    conn.close()
    assert row["last_sync_at"] is None
    assert denied == 1


# F-05: redirect parameter encoding ----------------------------------------------

def test_sync_error_flash_is_url_encoded(client, monkeypatch):
    monkeypatch.setenv("FMM_ALLOW_PRIVATE_CONNECTORS", "1")
    _setup_owner(client)

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(500); self.end_headers()
        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        dash = client.get("/dashboard").text
        org, csrf = _org(dash), _csrf(dash)
        client.post("/connections", data={
            "csrf": csrf, "org": org, "source_system": "http", "name": "bad",
            "url": f"http://127.0.0.1:{srv.server_port}/x?a=1&injected=1",
            "entity": "invoice"})
        conn = dbmod.init_db(client._db_path)
        conn_id = conn.execute("SELECT id FROM connections WHERE name = 'bad'").fetchone()["id"]
        conn.close()
        r = client.post(f"/connections/{conn_id}/sync",
                        data={"csrf": csrf, "org": org}, follow_redirects=False)
        location = r.headers["location"]
        # The connector error text contains the URL; an unencoded '&' would
        # smuggle a second query parameter into the redirect.
        assert "&injected=" not in location
        assert "%26injected%3D" in location
    finally:
        srv.shutdown()


# F-07/F-08: cookie flags + database file permissions ------------------------------

def test_session_cookie_is_httponly_and_samesite(client):
    _setup_owner(client)
    r = TestClient(client.app).post(
        "/login", data={"email": "owner@sec.io", "password": PASSWORD},
        follow_redirects=False)
    cookie = r.headers.get("set-cookie", "")
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
def test_database_file_is_owner_only(tmp_path):
    path = tmp_path / "perm.db"
    conn = dbmod.init_db(path)
    conn.close()
    assert (path.stat().st_mode & 0o777) == 0o600


# F-11: per-fetch record cap -------------------------------------------------------

def test_csv_record_cap():
    rows = "\n".join(f"r{i},C,1.00,USD,2026-01-01,2026-02-01,paid" for i in range(50_001))
    text = "id,customer,amount,currency,date,due_date,status\n" + rows
    connector = get_connector("csv", {"entity": "invoice", "csv_text": text})
    with pytest.raises(ConnectorError):
        connector.fetch()


def test_audit_chain_still_verifies(tmp_path):
    conn = dbmod.init_db(tmp_path / "a.db")
    dbmod.audit(conn, "tester", "test.event", {"k": "v"})
    conn.commit()
    assert dbmod.verify_audit_chain(conn) is True
    conn.close()

# Copyright © 2026 Devin B. Royal. All Rights Reserved.
