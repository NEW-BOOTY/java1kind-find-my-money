"""Self-serve customer registration tests.

Covers the complete /register flow: happy path, validation errors,
duplicate email, tenant isolation, audit trail, and interaction with
the existing /login and /setup routes.

Copyright (c) Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from app import db as dbmod
from app.web.app import create_app

GOOD = {
    "display_name": "Alice Smith",
    "email": "alice@example.com",
    "password": "secure-pass-alice",
    "org_name": "Alice Corp",
    "base_currency": "USD",
}


@pytest.fixture()
def client(tmp_path):
    return TestClient(create_app(tmp_path / "reg.db"))


@pytest.fixture()
def client_with_owner(tmp_path):
    """App with an existing owner account (simulates a deployed instance)."""
    c = TestClient(create_app(tmp_path / "reg_owner.db"))
    c.post("/setup", data={
        "display_name": "System Owner", "email": "owner@sys.io",
        "password": "owner-pass-123", "org_name": "Platform", "base_currency": "USD",
    })
    return c


# ---------------------------------------------------------------------------
# Registration page
# ---------------------------------------------------------------------------

def test_register_page_accessible(client):
    r = client.get("/register")
    assert r.status_code == 200
    assert "Create" in r.text
    assert "FIND MY MONEY" in r.text


def test_register_page_has_all_fields(client):
    r = client.get("/register")
    assert 'name="display_name"' in r.text
    assert 'name="email"' in r.text
    assert 'name="password"' in r.text
    assert 'name="org_name"' in r.text
    assert 'name="base_currency"' in r.text


def test_login_page_has_register_link(client):
    r = client.get("/login")
    assert "/register" in r.text
    assert "Create" in r.text


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------

def test_register_creates_account_and_logs_in(tmp_path):
    db_path = tmp_path / "happy.db"
    client = TestClient(create_app(db_path))

    r = client.post("/register", data=GOOD, follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/dashboard"

    # Session cookie set
    assert "fmm_session" in r.cookies

    # Dashboard accessible without re-login
    dash = client.get("/dashboard")
    assert dash.status_code == 200
    assert "Alice Corp" in dash.text


def test_register_creates_user_org_membership(tmp_path):
    db_path = tmp_path / "db_check.db"
    client = TestClient(create_app(db_path))
    client.post("/register", data=GOOD)

    c = dbmod.init_db(db_path)
    user = c.execute("SELECT * FROM users WHERE email = ?", ("alice@example.com",)).fetchone()
    assert user is not None
    assert user["display_name"] == "Alice Smith"
    assert user["is_owner"] == 0  # self-registered users are NOT the system owner

    org = c.execute("SELECT * FROM organizations WHERE owner_id = ?", (user["id"],)).fetchone()
    assert org is not None
    assert org["name"] == "Alice Corp"
    assert org["base_currency"] == "USD"

    membership = c.execute(
        "SELECT role FROM memberships WHERE user_id = ? AND org_id = ?",
        (user["id"], org["id"]),
    ).fetchone()
    assert membership is not None
    assert membership["role"] == "owner"  # owner of their own org
    c.close()


def test_register_audit_entry_written(tmp_path):
    db_path = tmp_path / "audit.db"
    client = TestClient(create_app(db_path))
    client.post("/register", data=GOOD)

    c = dbmod.init_db(db_path)
    row = c.execute(
        "SELECT * FROM audit_log WHERE action = 'user.register'"
    ).fetchone()
    assert row is not None
    assert row["actor"] == "alice@example.com"
    c.close()


def test_register_currency_uppercased(tmp_path):
    db_path = tmp_path / "curr.db"
    client = TestClient(create_app(db_path))
    client.post("/register", data={**GOOD, "base_currency": "eur"})
    c = dbmod.init_db(db_path)
    org = c.execute("SELECT base_currency FROM organizations").fetchone()
    assert org["base_currency"] == "EUR"
    c.close()


# ---------------------------------------------------------------------------
# Validation errors
# ---------------------------------------------------------------------------

def test_register_rejects_short_password(client):
    r = client.post("/register", data={**GOOD, "password": "short"})
    assert r.status_code == 200
    assert "10 characters" in r.text
    # No user created
    # (fresh client db — zero users)


def test_register_rejects_empty_name(client):
    r = client.post("/register", data={**GOOD, "display_name": "   "})
    assert r.status_code == 200
    assert "Name is required" in r.text


def test_register_rejects_empty_org_name(client):
    r = client.post("/register", data={**GOOD, "org_name": "   "})
    assert r.status_code == 200
    assert "Organization name is required" in r.text


# ---------------------------------------------------------------------------
# Duplicate email
# ---------------------------------------------------------------------------

def test_register_duplicate_email_shows_friendly_error(tmp_path):
    db_path = tmp_path / "dup.db"
    client = TestClient(create_app(db_path))
    client.post("/register", data=GOOD)

    # Second registration with same email
    r = client.post("/register", data={**GOOD, "org_name": "Another Corp"})
    assert r.status_code == 200
    assert "already exists" in r.text.lower()


def test_register_duplicate_email_does_not_create_second_user(tmp_path):
    db_path = tmp_path / "dup2.db"
    client = TestClient(create_app(db_path))
    client.post("/register", data=GOOD)
    client.post("/register", data={**GOOD, "org_name": "Another Corp"})

    c = dbmod.init_db(db_path)
    count = c.execute(
        "SELECT COUNT(*) AS n FROM users WHERE email = 'alice@example.com'"
    ).fetchone()["n"]
    assert count == 1
    c.close()


# ---------------------------------------------------------------------------
# Tenant isolation — two customers cannot see each other's data
# ---------------------------------------------------------------------------

def test_two_customers_are_isolated(tmp_path):
    db_path = tmp_path / "iso.db"
    # Customer A
    c1 = TestClient(create_app(db_path))
    c1.post("/register", data=GOOD)
    dash_a = c1.get("/dashboard").text
    org_a = re.search(r"/connections\?org=([a-z0-9_]+)", dash_a).group(1)
    csrf_a = re.search(r'name="csrf" value="([^"]+)"', dash_a).group(1)

    # Add a connection for customer A with identifiable data
    c1.post("/connections", data={
        "csrf": csrf_a, "org": org_a, "source_system": "csv",
        "name": "AliceSecretData", "entity": "invoice",
        "csv_text": "id,customer,amount,currency,date,due_date,status\n"
                    "inv-1,SecretClient,99999.00,USD,2025-01-01,2025-02-01,unpaid",
    })

    # Customer B registers independently
    c2 = TestClient(create_app(db_path))
    c2.post("/register", data={
        "display_name": "Bob Jones", "email": "bob@example.com",
        "password": "secure-pass-bob-123", "org_name": "Bob LLC",
        "base_currency": "GBP",
    })

    # B's dashboard must not show A's data
    dash_b = c2.get("/dashboard").text
    assert "AliceSecretData" not in dash_b
    assert "SecretClient" not in dash_b
    assert "99999" not in dash_b
    assert "Bob LLC" in dash_b


# ---------------------------------------------------------------------------
# Coexistence with /setup (first-run owner)
# ---------------------------------------------------------------------------

def test_register_works_after_setup_owner_exists(client_with_owner):
    """Self-serve registration must work even when a system owner already exists."""
    r = client_with_owner.post("/register", data=GOOD, follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/dashboard"


def test_setup_page_redirects_to_login_after_first_user_exists(client_with_owner):
    """/setup must redirect to /login once any user exists."""
    r = client_with_owner.get("/setup", follow_redirects=False)
    assert r.status_code == 303
    assert "/login" in r.headers["location"]


def test_register_and_setup_user_both_can_log_in(tmp_path):
    db_path = tmp_path / "both.db"
    c = TestClient(create_app(db_path))

    # First: system owner via /setup
    c.post("/setup", data={
        "display_name": "Owner", "email": "owner@sys.io",
        "password": "owner-pass-123", "org_name": "Platform", "base_currency": "USD",
    })

    # Then: customer via /register
    c.post("/register", data=GOOD)

    # Owner can log back in
    r_owner = c.post("/login", data={"email": "owner@sys.io", "password": "owner-pass-123"},
                     follow_redirects=False)
    assert r_owner.status_code == 303

    # Customer can log in
    r_alice = c.post("/login", data={"email": "alice@example.com", "password": "secure-pass-alice"},
                     follow_redirects=False)
    assert r_alice.status_code == 303


# ---------------------------------------------------------------------------
# Already-logged-in redirect
# ---------------------------------------------------------------------------

def test_register_page_redirects_logged_in_user(tmp_path):
    db_path = tmp_path / "redir.db"
    client = TestClient(create_app(db_path))
    client.post("/register", data=GOOD)  # creates account + session cookie

    # GET /register while already logged in should redirect to dashboard
    r = client.get("/register", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/dashboard"
