"""Tests for: password reset, change password, account profile, account deletion,
team invitations, error pages, terms/privacy, and registration rate-limiting.

Copyright (c) Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

import hashlib
import re
import time

import pytest
from fastapi.testclient import TestClient

from app import db as dbmod, security
from app.web.app import create_app

PASSWORD = "test-password-123"
EMAIL    = "user@test.io"
ORG      = "Test Corp"


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

@pytest.fixture()
def client(tmp_path):
    return TestClient(create_app(tmp_path / "feat.db"))


@pytest.fixture()
def authed(tmp_path):
    """Client with one registered user + org already set up."""
    db_path = tmp_path / "authed.db"
    c = TestClient(create_app(db_path))
    c.post("/register", data={"display_name": "User", "email": EMAIL,
                               "password": PASSWORD, "org_name": ORG,
                               "base_currency": "USD"})
    return c, db_path


def _org_id(client_inst):
    dash = client_inst.get("/dashboard").text
    return re.search(r"/connections\?org=([a-z0-9_]+)", dash).group(1)


def _csrf(client_inst, org=None):
    url = f"/dashboard?org={org}" if org else "/dashboard"
    return re.search(r'name="csrf" value="([^"]+)"', client_inst.get(url).text).group(1)


# ---------------------------------------------------------------------------
# Password reset — forgot-password flow
# ---------------------------------------------------------------------------

class TestPasswordReset:
    def test_forgot_password_page_accessible(self, client):
        assert client.get("/forgot-password").status_code == 200

    def test_forgot_password_login_has_link(self, client):
        assert "/forgot-password" in client.get("/login").text

    def test_forgot_password_unknown_email_shows_sent(self, client):
        r = client.post("/forgot-password", data={"email": "ghost@x.io"})
        assert r.status_code == 200
        assert "reset link" in r.text.lower()  # same "sent" page — no enumeration

    def test_forgot_password_known_email_creates_token(self, authed, tmp_path):
        c, db_path = authed
        c.post("/forgot-password", data={"email": EMAIL})
        raw = dbmod.init_db(db_path)
        row = raw.execute("SELECT * FROM password_reset_tokens").fetchone()
        assert row is not None
        assert row["used_at"] is None
        assert row["expires_at"] > time.time()
        raw.close()

    def test_reset_password_invalid_token_rejected(self, client):
        r = client.get("/reset-password?token=badtoken123")
        assert "invalid or has expired" in r.text.lower()

    def test_reset_password_full_flow(self, authed, tmp_path):
        c, db_path = authed
        # Request reset
        c.post("/forgot-password", data={"email": EMAIL})
        # Inject a known raw token directly for testing (can't recover from hash)
        raw_token = "testtoken_" + "x" * 22
        tok_hash = hashlib.sha256(raw_token.encode()).hexdigest()
        raw2 = dbmod.init_db(db_path)
        uid = raw2.execute("SELECT id FROM users WHERE email=?", (EMAIL,)).fetchone()["id"]
        raw2.execute("INSERT OR REPLACE INTO password_reset_tokens "
                     "(token_hash, user_id, created_at, expires_at) VALUES (?,?,?,?)",
                     (tok_hash, uid, time.time(), time.time() + 1800))
        raw2.commit(); raw2.close()
        # GET reset page
        r = c.get(f"/reset-password?token={raw_token}")
        assert r.status_code == 200
        assert "new password" in r.text.lower()
        # POST new password
        r2 = c.post("/reset-password", data={
            "token": raw_token, "password": "brand-new-pass-99",
            "confirm_password": "brand-new-pass-99"}, follow_redirects=False)
        # Should redirect (to /login or /login?flash=...)
        assert r2.status_code == 303
        assert "login" in r2.headers.get("location", "")
        # Can now log in with new password
        c2 = TestClient(c.app)
        r3 = c2.post("/login", data={"email": EMAIL, "password": "brand-new-pass-99"},
                     follow_redirects=False)
        assert r3.status_code == 303

    def test_reset_password_mismatch_rejected(self, authed, tmp_path):
        c, db_path = authed
        raw_token = "tok_mismatch_" + "a" * 19
        tok_hash = hashlib.sha256(raw_token.encode()).hexdigest()
        uid = dbmod.init_db(db_path).execute("SELECT id FROM users WHERE email=?", (EMAIL,)).fetchone()["id"]
        raw2 = dbmod.init_db(db_path)
        raw2.execute("INSERT INTO password_reset_tokens (token_hash, user_id, created_at, expires_at) "
                     "VALUES (?,?,?,?)", (tok_hash, uid, time.time(), time.time() + 1800))
        raw2.commit(); raw2.close()
        r = c.post("/reset-password", data={"token": raw_token,
                                             "password": "goodpass-111",
                                             "confirm_password": "different-111"})
        assert "do not match" in r.text.lower()

    def test_reset_token_invalidated_after_use(self, authed, tmp_path):
        c, db_path = authed
        raw_token = "tok_once_" + "b" * 23
        tok_hash = hashlib.sha256(raw_token.encode()).hexdigest()
        uid = dbmod.init_db(db_path).execute("SELECT id FROM users WHERE email=?", (EMAIL,)).fetchone()["id"]
        raw2 = dbmod.init_db(db_path)
        raw2.execute("INSERT INTO password_reset_tokens (token_hash, user_id, created_at, expires_at) "
                     "VALUES (?,?,?,?)", (tok_hash, uid, time.time(), time.time() + 1800))
        raw2.commit(); raw2.close()
        c.post("/reset-password", data={"token": raw_token,
                                        "password": "newpass-abc-1",
                                        "confirm_password": "newpass-abc-1"})
        # Attempt to reuse — should fail
        r = c.get(f"/reset-password?token={raw_token}")
        assert "invalid or has expired" in r.text.lower()


# ---------------------------------------------------------------------------
# Change password (account settings)
# ---------------------------------------------------------------------------

class TestChangePassword:
    def test_account_page_accessible(self, authed, tmp_path):
        c, _ = authed
        assert c.get("/account").status_code == 200

    def test_account_nav_link_on_dashboard(self, authed, tmp_path):
        c, _ = authed
        assert "/account" in c.get("/dashboard").text

    def test_change_password_success(self, authed, tmp_path):
        c, db_path = authed
        org = _org_id(c)
        csrf = _csrf(c)
        r = c.post("/account/password", data={
            "csrf": csrf, "org": org,
            "current_password": PASSWORD,
            "new_password": "new-secure-pass-99",
            "confirm_password": "new-secure-pass-99"}, follow_redirects=True)
        assert r.status_code == 200
        assert "changed" in r.text.lower()
        # Can login with new password
        c2 = TestClient(c.app)
        r2 = c2.post("/login", data={"email": EMAIL, "password": "new-secure-pass-99"},
                     follow_redirects=False)
        assert r2.status_code == 303

    def test_change_password_wrong_current(self, authed, tmp_path):
        c, _ = authed
        org = _org_id(c); csrf = _csrf(c)
        r = c.post("/account/password", data={
            "csrf": csrf, "org": org,
            "current_password": "wrong-password",
            "new_password": "new-secure-pass-99",
            "confirm_password": "new-secure-pass-99"})
        assert "incorrect" in r.text.lower()

    def test_change_password_mismatch(self, authed, tmp_path):
        c, _ = authed
        org = _org_id(c); csrf = _csrf(c)
        r = c.post("/account/password", data={
            "csrf": csrf, "org": org,
            "current_password": PASSWORD,
            "new_password": "new-secure-pass-99",
            "confirm_password": "different-pass-99"})
        assert "do not match" in r.text.lower()

    def test_change_password_too_short(self, authed, tmp_path):
        c, _ = authed
        org = _org_id(c); csrf = _csrf(c)
        r = c.post("/account/password", data={
            "csrf": csrf, "org": org,
            "current_password": PASSWORD,
            "new_password": "short",
            "confirm_password": "short"})
        assert "10 characters" in r.text.lower()


# ---------------------------------------------------------------------------
# Account profile update
# ---------------------------------------------------------------------------

class TestAccountProfile:
    def test_update_display_name(self, authed, tmp_path):
        c, db_path = authed
        org = _org_id(c); csrf = _csrf(c)
        c.post("/account/profile", data={
            "csrf": csrf, "org": org,
            "display_name": "Updated Name", "email": EMAIL})
        raw = dbmod.init_db(db_path)
        user = raw.execute("SELECT display_name FROM users WHERE email=?", (EMAIL,)).fetchone()
        assert user["display_name"] == "Updated Name"
        raw.close()

    def test_update_email(self, authed, tmp_path):
        c, db_path = authed
        org = _org_id(c); csrf = _csrf(c)
        c.post("/account/profile", data={
            "csrf": csrf, "org": org,
            "display_name": "User", "email": "newemail@test.io"})
        raw = dbmod.init_db(db_path)
        count = raw.execute("SELECT COUNT(*) AS n FROM users WHERE email='newemail@test.io'").fetchone()["n"]
        assert count == 1
        raw.close()

    def test_duplicate_email_rejected(self, tmp_path):
        db_path = tmp_path / "dup_profile.db"
        c = TestClient(create_app(db_path))
        c.post("/register", data={"display_name": "A", "email": "a@t.io",
                                   "password": PASSWORD, "org_name": "OrgA", "base_currency": "USD"})
        c.post("/register", data={"display_name": "B", "email": "b@t.io",
                                   "password": PASSWORD, "org_name": "OrgB", "base_currency": "USD"})
        # Login as A, try to take B's email
        c2 = TestClient(create_app(db_path))
        c2.post("/login", data={"email": "a@t.io", "password": PASSWORD})
        org = _org_id(c2); csrf = _csrf(c2)
        r = c2.post("/account/profile", data={"csrf": csrf, "org": org,
                                               "display_name": "A", "email": "b@t.io"})
        assert "already in use" in r.text.lower()


# ---------------------------------------------------------------------------
# Account deletion
# ---------------------------------------------------------------------------

class TestAccountDeletion:
    def test_delete_account_removes_user_and_org(self, authed, tmp_path):
        c, db_path = authed
        org = _org_id(c); csrf = _csrf(c)
        r = c.post("/account/delete", data={
            "csrf": csrf, "org": org, "confirm_email": EMAIL},
            follow_redirects=False)
        assert r.status_code == 303
        raw = dbmod.init_db(db_path)
        user_count = raw.execute("SELECT COUNT(*) AS n FROM users WHERE email=?", (EMAIL,)).fetchone()["n"]
        org_count = raw.execute("SELECT COUNT(*) AS n FROM organizations WHERE id=?", (org,)).fetchone()["n"]
        raw.close()
        assert user_count == 0
        assert org_count == 0

    def test_delete_wrong_email_rejected(self, authed, tmp_path):
        c, db_path = authed
        org = _org_id(c); csrf = _csrf(c)
        c.post("/account/delete", data={
            "csrf": csrf, "org": org, "confirm_email": "wrong@email.io"})
        raw = dbmod.init_db(db_path)
        count = raw.execute("SELECT COUNT(*) AS n FROM users WHERE email=?", (EMAIL,)).fetchone()["n"]
        raw.close()
        assert count == 1  # still exists

    def test_delete_cascades_org_data(self, authed, tmp_path):
        c, db_path = authed
        org = _org_id(c); csrf = _csrf(c)
        # Add a connection
        c.post("/connections", data={"csrf": csrf, "org": org, "source_system": "csv",
                                      "name": "Test", "entity": "invoice",
                                      "csv_text": "id,customer,amount,currency,date,due_date,status\n"
                                                  "i1,C,100.00,USD,2025-01-01,2025-02-01,unpaid"})
        csrf2 = _csrf(c, org)
        c.post("/account/delete", data={"csrf": csrf2, "org": org, "confirm_email": EMAIL})
        raw = dbmod.init_db(db_path)
        conn_count = raw.execute("SELECT COUNT(*) AS n FROM connections WHERE org_id=?", (org,)).fetchone()["n"]
        raw.close()
        assert conn_count == 0

    def test_delete_clears_session_cookie(self, authed, tmp_path):
        c, _ = authed
        org = _org_id(c); csrf = _csrf(c)
        r = c.post("/account/delete", data={
            "csrf": csrf, "org": org, "confirm_email": EMAIL},
            follow_redirects=False)
        assert "fmm_session" not in r.cookies or r.cookies.get("fmm_session") == ""


# ---------------------------------------------------------------------------
# Team invitations
# ---------------------------------------------------------------------------

class TestTeamInvitations:
    def test_team_page_accessible(self, authed, tmp_path):
        c, _ = authed
        org = _org_id(c)
        assert c.get(f"/team?org={org}").status_code == 200

    def test_team_page_shows_owner(self, authed, tmp_path):
        c, _ = authed
        org = _org_id(c)
        assert EMAIL in c.get(f"/team?org={org}").text

    def test_invite_creates_pending_entry(self, authed, tmp_path):
        c, db_path = authed
        org = _org_id(c); csrf = _csrf(c)
        c.post("/team/invite", data={"csrf": csrf, "org": org,
                                      "email": "newguy@corp.io", "role": "member"})
        raw = dbmod.init_db(db_path)
        inv = raw.execute("SELECT * FROM invitations WHERE email='newguy@corp.io'").fetchone()
        raw.close()
        assert inv is not None
        assert inv["accepted_at"] is None
        assert inv["role"] == "member"

    def test_invite_duplicate_member_rejected(self, authed, tmp_path):
        c, _ = authed
        org = _org_id(c); csrf = _csrf(c)
        r = c.post("/team/invite", data={"csrf": csrf, "org": org,
                                          "email": EMAIL, "role": "member"},
                   follow_redirects=True)
        assert "already a team member" in r.text.lower()

    def test_accept_invite_creates_membership(self, authed, tmp_path):
        c, db_path = authed
        org = _org_id(c); csrf = _csrf(c)
        c.post("/team/invite", data={"csrf": csrf, "org": org,
                                      "email": "invited@co.io", "role": "member"})
        raw = dbmod.init_db(db_path)
        inv = raw.execute("SELECT token_hash FROM invitations WHERE email='invited@co.io'").fetchone()
        raw.close()
        # Reconstruct a raw token directly for testing (bypass email)
        raw_token = "invitetoken_" + "c" * 20
        tok_hash = hashlib.sha256(raw_token.encode()).hexdigest()
        raw2 = dbmod.init_db(db_path)
        raw2.execute("UPDATE invitations SET token_hash=? WHERE email='invited@co.io'", (tok_hash,))
        raw2.commit(); raw2.close()
        # Accept invite (new user)
        r = c.post("/accept-invite", data={
            "token": raw_token, "display_name": "New Guy",
            "email": "invited@co.io", "password": "acceptpass-123"},
            follow_redirects=False)
        assert r.status_code == 303
        raw3 = dbmod.init_db(db_path)
        mem = raw3.execute(
            "SELECT m.role FROM memberships m JOIN users u ON u.id=m.user_id "
            "WHERE u.email='invited@co.io' AND m.org_id=?", (org,)).fetchone()
        raw3.close()
        assert mem is not None
        assert mem["role"] == "member"

    def test_revoke_invitation(self, authed, tmp_path):
        c, db_path = authed
        org = _org_id(c); csrf = _csrf(c)
        c.post("/team/invite", data={"csrf": csrf, "org": org,
                                      "email": "revoke@co.io", "role": "member"})
        raw = dbmod.init_db(db_path)
        inv = raw.execute("SELECT token_hash FROM invitations WHERE email='revoke@co.io'").fetchone()
        raw.close()
        prefix = inv["token_hash"][:8]
        csrf2 = _csrf(c)
        c.post(f"/team/invite/{prefix}/revoke", data={"csrf": csrf2, "org": org})
        raw2 = dbmod.init_db(db_path)
        remaining = raw2.execute("SELECT COUNT(*) AS n FROM invitations WHERE email='revoke@co.io' "
                                  "AND accepted_at IS NULL").fetchone()["n"]
        raw2.close()
        assert remaining == 0

    def test_remove_member(self, tmp_path):
        db_path = tmp_path / "remove.db"
        c = TestClient(create_app(db_path))
        c.post("/register", data={"display_name": "Owner", "email": "owner@rm.io",
                                   "password": PASSWORD, "org_name": "RemOrg",
                                   "base_currency": "USD"})
        dash = c.get("/dashboard").text
        org = re.search(r"/connections\?org=([a-z0-9_]+)", dash).group(1)
        csrf = re.search(r'name="csrf" value="([^"]+)"', dash).group(1)
        # Add a member directly
        raw = dbmod.init_db(db_path)
        mem_id = dbmod.new_id("user_")
        raw.execute("INSERT INTO users (id,email,display_name,password_hash,is_owner,created_at) "
                    "VALUES (?,?,?,?,0,?)",
                    (mem_id, "member@rm.io", "Mem", security.hash_password(PASSWORD), time.time()))
        raw.execute("INSERT INTO memberships (user_id,org_id,role) VALUES (?,?,'member')",
                    (mem_id, org))
        raw.commit(); raw.close()
        r = c.post(f"/team/{mem_id}/remove", data={"csrf": csrf, "org": org},
                   follow_redirects=True)
        raw2 = dbmod.init_db(db_path)
        mem_count = raw2.execute("SELECT COUNT(*) AS n FROM memberships WHERE user_id=? AND org_id=?",
                                  (mem_id, org)).fetchone()["n"]
        raw2.close()
        assert mem_count == 0


# ---------------------------------------------------------------------------
# Error pages
# ---------------------------------------------------------------------------

class TestErrorPages:
    def test_404_returns_html_not_json(self, client):
        r = client.get("/this-page-does-not-exist-at-all")
        assert r.status_code == 404
        assert "text/html" in r.headers.get("content-type", "")
        assert "FIND MY MONEY" in r.text

    def test_terms_accessible(self, client):
        r = client.get("/terms")
        assert r.status_code == 200
        assert "Terms of Service" in r.text

    def test_privacy_accessible(self, client):
        r = client.get("/privacy")
        assert r.status_code == 200
        assert "Privacy Policy" in r.text

    def test_terms_link_on_register(self, client):
        r = client.get("/register")
        assert "/terms" in r.text and "/privacy" in r.text

    def test_terms_link_on_login(self, client):
        r = client.get("/login")
        assert "/terms" in r.text and "/privacy" in r.text


# ---------------------------------------------------------------------------
# Registration rate limiting
# ---------------------------------------------------------------------------

class TestRegistrationRateLimit:
    def test_rate_limit_blocks_after_threshold(self, tmp_path):
        """Simulating many registrations from the same IP should eventually block."""
        from app import config as cfg
        db_path = tmp_path / "rl.db"
        c = TestClient(create_app(db_path))
        # Stuff the register_attempts table to simulate being at the limit.
        raw = dbmod.init_db(db_path)
        ip_key = hashlib.sha256(b"reg_ip:testclient").hexdigest()
        now = time.time()
        for i in range(cfg.REGISTER_MAX_PER_WINDOW):
            raw.execute("INSERT INTO register_attempts (key,ts) VALUES (?,?)", (ip_key, now))
        raw.commit(); raw.close()
        r = c.post("/register", data={"display_name": "X", "email": "x@x.io",
                                       "password": "secure-pass-1", "org_name": "X",
                                       "base_currency": "USD"})
        assert "too many" in r.text.lower()


# ---------------------------------------------------------------------------
# Email helper (unit test — no real SMTP)
# ---------------------------------------------------------------------------

class TestEmailHelper:
    def test_send_returns_false_when_no_smtp(self, monkeypatch):
        from app import email as emailmod, config as cfg
        monkeypatch.setattr(cfg, "SMTP_HOST", "")
        sent, link = emailmod.send_password_reset("x@x.io", "tok123")
        assert sent is False
        assert "tok123" in link

    def test_invite_link_contains_token(self, monkeypatch):
        from app import email as emailmod, config as cfg
        monkeypatch.setattr(cfg, "SMTP_HOST", "")
        sent, link = emailmod.send_invitation("x@x.io", "Owner", "MyOrg", "inv_tok_abc")
        assert "inv_tok_abc" in link
