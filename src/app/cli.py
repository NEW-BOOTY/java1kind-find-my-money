"""Command line for FIND MY MONEY: owner setup, demo seed, runs, audit check.

Copyright (c) Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import crypto_vault, db as dbmod, security  # noqa: E402
from app.engine import orchestrator  # noqa: E402

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


def _create_owner(conn, email: str, password: str, name: str, org_name: str, currency: str) -> str:
    user_id = dbmod.new_id("user_")
    org_id = dbmod.new_id("org_")
    conn.execute(
        "INSERT INTO users (id, email, display_name, password_hash, is_owner, created_at) "
        "VALUES (?,?,?,?,1,?)",
        (user_id, email.lower(), name, security.hash_password(password), time.time()))
    conn.execute(
        "INSERT INTO organizations (id, name, base_currency, owner_id, created_at) VALUES (?,?,?,?,?)",
        (org_id, org_name, currency.upper()[:3], user_id, time.time()))
    conn.execute("INSERT INTO memberships (user_id, org_id, role) VALUES (?,?, 'owner')",
                 (user_id, org_id))
    dbmod.audit(conn, email, "owner.setup", {"org_id": org_id, "via": "cli"})
    return org_id


def _add_csv_connection(conn, org_id: str, name: str, entity: str, csv_text: str) -> str:
    cid = dbmod.new_id("conn_")
    conn.execute(
        "INSERT INTO connections (id, org_id, name, source_system, kind, config_json, status, "
        "created_at) VALUES (?,?,?, 'csv', 'accounting', ?, 'never', ?)",
        (cid, org_id, name,
         json.dumps(crypto_vault.encrypt_config({"entity": entity, "csv_text": csv_text})),
         time.time()))
    return cid


def seed_demo(conn, email: str, password: str) -> str:
    """Create a demo owner + org wired to the fixture CSVs, then run FIND MONEY.

    Uses the static fixtures (fixed dates) so the scenario is reproducible when
    a run is executed with the fixtures' reference window; for a live demo the
    overdue/churn detectors evaluate against the real current date, which only
    strengthens the findings.
    """
    org_id = _create_owner(conn, email, password, "Demo Owner",
                           "Synthetic business-import contract test", "NOK")
    org = conn.execute("SELECT * FROM organizations WHERE id = ?", (org_id,)).fetchone()
    for entity in ("invoice", "payment", "expense", "subscription", "lead",
                   "opportunity", "contract", "product"):
        path = FIXTURES / ({"opportunity": "opportunities"}.get(entity, entity + "s") + ".csv")
        if path.exists():
            _add_csv_connection(conn, org_id, f"Fixture {entity}s · csv", entity,
                                path.read_text(encoding="utf-8"))
    conn.commit()
    run = orchestrator.run_find_money(conn, org, actor=email)
    totals = json.loads(run["totals_json"])
    print(f"Demo organization: {org_id}")
    print(f"Run: {run['id']} status={run['status']}")
    print(f"Totals: {json.dumps(totals, indent=2)}")
    print(run["summary"])
    return org_id


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="find-my-money")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_owner = sub.add_parser("create-owner")
    p_owner.add_argument("--email", required=True)
    p_owner.add_argument("--password", required=True)
    p_owner.add_argument("--name", default="Owner")
    p_owner.add_argument("--org", required=True)
    p_owner.add_argument("--currency", default="USD")
    p_seed = sub.add_parser("seed-demo")
    p_seed.add_argument("--email", default=os.environ.get("FMM_DEMO_EMAIL", "demo@java1kind.local"))
    p_seed.add_argument("--password", default=os.environ.get("FMM_DEMO_PASSWORD", "demo-password-123"))
    p_run = sub.add_parser("run")
    p_run.add_argument("--org", required=True)
    p_run.add_argument("--actor", default="cli")
    p_audit = sub.add_parser("verify-audit")
    p_audit.add_argument("--db", default=None, help="Path to database file (defaults to FMM_DB_PATH)")
    args = parser.parse_args(argv)

    db_path = Path(args.db) if getattr(args, "db", None) else None
    with dbmod.db(db_path) as conn:
        if args.cmd == "create-owner":
            org_id = _create_owner(conn, args.email, args.password, args.name, args.org, args.currency)
            print(f"Organization created: {org_id}")
        elif args.cmd == "seed-demo":
            seed_demo(conn, args.email, args.password)
        elif args.cmd == "run":
            org = conn.execute("SELECT * FROM organizations WHERE id = ?", (args.org,)).fetchone()
            if not org:
                print("organization not found", file=sys.stderr)
                return 1
            run = orchestrator.run_find_money(conn, org, actor=args.actor)
            print(f"Run {run['id']} status={run['status']}")
            print(run["summary"])
        elif args.cmd == "verify-audit":
            ok = dbmod.verify_audit_chain(conn)
            print("audit chain:", "OK" if ok else "BROKEN")
            return 0 if ok else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
