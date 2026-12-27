# Copyright © 2026 Devin B. Royal. All Rights Reserved.

"""Purple Team lab probe: dynamic validation of FIND MY MONEY (Mode B).

Runs against an in-process test instance with synthetic tenants and data.
Every probe asserts the SECURE behavior; verdicts print PASS/FAIL with the
observed evidence. Run before remediation (expect some FAILs) and after
(expect PASSes) - FIND ONCE -> FIX ONCE -> TEST FOREVER.

Usage: .venv/bin/python security/purple_probe.py
"""
from __future__ import annotations

import json
import re
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app import db as dbmod, security  # noqa: E402
from app.web.app import create_app  # noqa: E402

RESULTS = []


def report(pt, verdict, evidence):
    RESULTS.append((pt, verdict, evidence))
    print(f"{pt} | {verdict} | {evidence}")


def csrf_of(html: str) -> str:
    m = re.search(r'name="csrf" value="([^"]+)"', html)
    return m.group(1) if m else ""


def org_of(html: str) -> str:
    m = re.search(r'/connections\?org=([a-z0-9_]+)', html)
    return m.group(1) if m else ""


def main() -> int:
    import tempfile
    tmp = Path(tempfile.mkdtemp())
    db_path = tmp / "purple.db"
    app = create_app(db_path)
    a = TestClient(app)   # tenant A (owner)
    b = TestClient(app)   # tenant B (owner of another org)

    # --- setup tenant A through the real first-run flow
    r = a.post("/setup", data={"display_name": "A", "email": "a@tenant.io",
                               "password": "password-alpha-1", "org_name": "Tenant A",
                               "base_currency": "USD"}, follow_redirects=False)
    assert r.status_code == 303, r.status_code
    dash_a = a.get("/dashboard").text
    org_a, csrf_a = org_of(dash_a), csrf_of(dash_a)

    # --- tenant B + a member of A, inserted at the data layer (lab control)
    conn = dbmod.init_db(db_path)
    import time
    conn.execute("INSERT INTO users (id, email, display_name, password_hash, is_owner, created_at) "
                 "VALUES ('uB', 'b@tenant.io', 'B', ?, 1, ?)",
                 (security.hash_password("password-bravo-1"), time.time()))
    conn.execute("INSERT INTO organizations (id, name, base_currency, owner_id, created_at) "
                 "VALUES ('orgB', 'Tenant B', 'USD', 'uB', ?)", (time.time(),))
    conn.execute("INSERT INTO memberships (user_id, org_id, role) VALUES ('uB', 'orgB', 'owner')")
    conn.execute("INSERT INTO users (id, email, display_name, password_hash, is_owner, created_at) "
                 "VALUES ('uM', 'm@tenant.io', 'Member', ?, 0, ?)",
                 (security.hash_password("password-member-1"), time.time()))
    conn.execute("INSERT INTO memberships (user_id, org_id, role) VALUES ('uM', ?, 'member')", (org_a,))
    conn.commit(); conn.close()
    b.post("/login", data={"email": "b@tenant.io", "password": "password-bravo-1"})
    m = TestClient(app)
    m.post("/login", data={"email": "m@tenant.io", "password": "password-member-1"})
    dash_m = m.get("/dashboard").text
    csrf_m = csrf_of(dash_m)

    # --- seed tenant A with one invoice connection and run
    a.post("/connections", data={"csrf": csrf_a, "org": org_a, "source_system": "csv",
                                 "name": "A ledger", "entity": "invoice",
                                 "csv_text": "id,customer,amount,currency,date,due_date,status\n"
                                             "inv-1,Alpha Customer,1000.00,USD,2026-01-05,2026-02-04,unpaid"})
    run_resp = a.post("/run", data={"csrf": csrf_a, "org": org_a}, follow_redirects=True)
    conn = dbmod.init_db(db_path)
    finding = conn.execute("SELECT * FROM findings WHERE org_id = ?", (org_a,)).fetchone()
    finding_id = finding["id"] if finding else ""
    conn.close()

    # PT-001 SQL injection on login + org parameter
    evil = TestClient(app)
    r = evil.post("/login", data={"email": "' OR '1'='1", "password": "x"}, follow_redirects=False)
    ok = r.status_code == 200 and "Invalid email or password" in r.text
    report("PT-001", "PASS" if ok else "FAIL", "SQLi login probe rejected" if ok else f"unexpected {r.status_code}")

    # PT-002 tenant isolation (dashboard + API)
    dash_b = b.get(f"/dashboard?org={org_a}").text
    leaked = "Tenant A" in dash_b and "Alpha Customer" in dash_b
    api = b.get(f"/api/orgs/{org_a}/totals")
    ok = (not leaked) and api.status_code == 403
    report("PT-002", "PASS" if ok else "FAIL",
           f"cross-tenant dashboard leak={leaked}, api={api.status_code} (want 403)")

    # PT-003 IDOR: tenant B claims tenant A's finding
    dash_b2 = b.get("/dashboard").text
    b.post(f"/findings/{finding_id}/claim",
           data={"csrf": csrf_of(dash_b2), "org": "orgB", "amount": "10", "note": "idor"})
    conn = dbmod.init_db(db_path)
    st = conn.execute("SELECT status FROM findings WHERE id = ?", (finding_id,)).fetchone()["status"]
    claims = conn.execute("SELECT COUNT(*) AS n FROM claimed_results WHERE finding_id = ?",
                          (finding_id,)).fetchone()["n"]
    conn.close()
    ok = st == "open" and claims == 0
    report("PT-003", "PASS" if ok else "FAIL", f"finding status={st}, claims={claims} after cross-tenant claim")

    # PT-004 CSRF: forged token cannot run
    before = dbmod.init_db(db_path).execute("SELECT COUNT(*) AS n FROM runs").fetchone()["n"]
    a.post("/run", data={"csrf": "forged-token", "org": org_a}, follow_redirects=False)
    after = dbmod.init_db(db_path).execute("SELECT COUNT(*) AS n FROM runs").fetchone()["n"]
    report("PT-004", "PASS" if after == before else "FAIL", f"runs before={before} after={after} with forged CSRF")

    # PT-005 stored XSS via org name + CSV customer name
    x = TestClient(app)
    x.post("/setup", data={"display_name": "X", "email": "x@tenant.io", "password": "password-xray-11",
                           "org_name": "<script>alert(1)</script>", "base_currency": "USD"})
    # setup is closed after first owner; use DB org rename for A instead
    conn = dbmod.init_db(db_path)
    conn.execute("UPDATE organizations SET name = ? WHERE id = ?", ("<script>alert(1)</script>", org_a))
    conn.commit(); conn.close()
    page = a.get("/dashboard").text
    raw = "<script>alert(1)</script>" in page
    escaped = "&lt;script&gt;" in page
    report("PT-005", "PASS" if (escaped and not raw) else "FAIL",
           f"raw script tag present={raw}, escaped form present={escaped}")

    # PT-006 brute force: 8 failures then correct password
    brute = TestClient(app)
    for _ in range(8):
        brute.post("/login", data={"email": "a@tenant.io", "password": "wrong-password"})
    r = brute.post("/login", data={"email": "a@tenant.io", "password": "password-alpha-1"},
                   follow_redirects=False)
    locked = r.status_code == 200 and ("Too many failed attempts" in r.text or "Invalid" in r.text)
    report("PT-006", "PASS" if locked else "FAIL",
           "account locked/throttled after repeated failures" if locked
           else "correct password accepted after 8 failures - no throttling")

    # PT-007 SSRF: admin-defined HTTP connection to loopback listener
    hits = []
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            body = json.dumps([{"id": "s1", "kind": "invoice", "amount": "1.00",
                                "currency": "USD", "date": "2026-01-01",
                                "customer": "SSRF", "status": "paid"}]).encode()
            self.send_response(200); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body))); self.end_headers()
            self.wfile.write(body)
        def log_message(self, *args): pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    dash_a2 = a.get("/dashboard").text
    a.post("/connections", data={"csrf": csrf_of(dash_a2), "org": org_a, "source_system": "http",
                                 "name": "loopback", "url": f"http://127.0.0.1:{srv.server_port}/x",
                                 "entity": "invoice"})
    conn = dbmod.init_db(db_path)
    row = conn.execute("SELECT id FROM connections WHERE name = 'loopback'").fetchone()
    conn.close()
    if row:
        a.post(f"/connections/{row['id']}/sync", data={"csrf": csrf_of(dash_a2), "org": org_a})
    srv.shutdown()
    report("PT-007", "FAIL" if hits else "PASS",
           f"loopback fetch hits={len(hits)} (server fetched an internal address)")

    # PT-008 session invalidation after logout + garbage cookie
    s = TestClient(app)
    s.post("/login", data={"email": "b@tenant.io", "password": "password-bravo-1"})
    dash = s.get("/dashboard")
    token_cookie = s.cookies.get("fmm_session")
    s.post("/logout", data={"csrf": csrf_of(dash.text)})
    s2 = TestClient(app)
    s2.cookies.set("fmm_session", token_cookie or "garbage")
    r = s2.get("/dashboard", follow_redirects=False)
    ok = r.status_code in (303, 307) and "/login" in r.headers.get("location", "")
    report("PT-008", "PASS" if ok else "FAIL", f"post-logout token reuse -> {r.status_code}")

    # PT-009 audit tamper evidence: mutate one audit row, chain must break
    conn = dbmod.init_db(db_path)
    row = conn.execute("SELECT seq FROM audit_log ORDER BY seq LIMIT 1").fetchone()
    intact_before = dbmod.verify_audit_chain(conn)
    conn.execute("UPDATE audit_log SET detail_json = '{\"tampered\": true}' WHERE seq = ?", (row["seq"],))
    conn.commit()
    intact_after = dbmod.verify_audit_chain(conn)
    conn.close()
    report("PT-009", "PASS" if (intact_before and not intact_after) else "FAIL",
           f"chain intact before={intact_before}, after tamper={intact_after} (tamper must be detected)")

    # PT-010 second setup attempt
    r = TestClient(app).post("/setup", data={"display_name": "Eve", "email": "eve@x.io",
                                              "password": "password-eve-111", "org_name": "Eve Co",
                                              "base_currency": "USD"}, follow_redirects=False)
    n_users = dbmod.init_db(db_path).execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]
    report("PT-010", "PASS" if n_users == 3 else "FAIL", f"users={n_users} (want 3: A, B, member)")

    # PT-011 security headers
    hdrs = a.get("/health").headers
    present = [h for h in ("x-frame-options", "x-content-type-options", "content-security-policy")
               if h in hdrs]
    report("PT-011", "PASS" if len(present) == 3 else "FAIL", f"security headers present: {present}")

    # PT-012 oversized CSV rejected
    big = "id,amount\n" + ("x,1\n" * 2_000_000)
    dash_a3 = a.get("/dashboard").text
    n_before = dbmod.init_db(db_path).execute("SELECT COUNT(*) AS n FROM connections").fetchone()["n"]
    a.post("/connections", data={"csrf": csrf_of(dash_a3), "org": org_a, "source_system": "csv",
                                 "name": "big", "entity": "invoice", "csv_text": big})
    n_after = dbmod.init_db(db_path).execute("SELECT COUNT(*) AS n FROM connections").fetchone()["n"]
    report("PT-012", "PASS" if n_after == n_before else "FAIL",
           f"oversized csv connections {n_before}->{n_after}")

    # PT-013 function-level authorization: member must not sync or verify
    conn = dbmod.init_db(db_path)
    conn_a = conn.execute("SELECT id FROM connections WHERE org_id = ? LIMIT 1", (org_a,)).fetchone()
    conn.close()
    before = dbmod.init_db(db_path).execute(
        "SELECT last_sync_at FROM connections WHERE id = ?", (conn_a["id"],)).fetchone()["last_sync_at"]
    m.post(f"/connections/{conn_a['id']}/sync", data={"csrf": csrf_m, "org": org_a})
    after = dbmod.init_db(db_path).execute(
        "SELECT last_sync_at FROM connections WHERE id = ?", (conn_a["id"],)).fetchone()["last_sync_at"]
    report("PT-013", "PASS" if before == after else "FAIL",
           "member-triggered sync changed last_sync_at" if before != after else "member cannot sync")

    failed = [r for r in RESULTS if r[1] == "FAIL"]
    print(f"\nSUMMARY: {len(RESULTS) - len(failed)} PASS, {len(failed)} FAIL")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

# Copyright © 2026 Devin B. Royal. All Rights Reserved.
