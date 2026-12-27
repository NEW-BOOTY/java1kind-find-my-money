"""SQLite data layer for FIND MY MONEY.

One database holds tenants, organizations, connections, raw source records,
normalized business entities, the money graph, runs, findings and results.
The audit log is hash-chained (each row commits to the previous row's hash).

Copyright (c) Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    display_name TEXT NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL,
    is_owner INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id),
    csrf_token TEXT NOT NULL,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS organizations (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    base_currency TEXT NOT NULL DEFAULT 'USD',
    owner_id TEXT NOT NULL REFERENCES users(id),
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS memberships (
    user_id TEXT NOT NULL REFERENCES users(id),
    org_id TEXT NOT NULL REFERENCES organizations(id),
    role TEXT NOT NULL DEFAULT 'member',  -- owner | admin | member
    PRIMARY KEY (user_id, org_id)
);
CREATE TABLE IF NOT EXISTS connections (
    id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL REFERENCES organizations(id),
    name TEXT NOT NULL,
    source_system TEXT NOT NULL,          -- csv | http | quickbooks | stripe | hubspot | m365
    kind TEXT NOT NULL DEFAULT 'accounting',
    config_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'never', -- never | ok | error
    last_sync_at REAL,
    last_error TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS source_records (
    id TEXT PRIMARY KEY,                  -- deterministic hash id (see normalize.make_record_id)
    connection_id TEXT NOT NULL REFERENCES connections(id),
    org_id TEXT NOT NULL REFERENCES organizations(id),
    source_system TEXT NOT NULL,
    company_id TEXT NOT NULL,             -- stable hash of the organization id
    entity TEXT NOT NULL,                 -- invoice | payment | expense | customer | vendor | product | subscription | lead | opportunity | contract
    source_record_id TEXT NOT NULL,
    source_updated_at REAL,
    imported_at REAL NOT NULL,
    content_hash TEXT NOT NULL,
    record_json TEXT NOT NULL,
    UNIQUE (connection_id, entity, source_record_id, content_hash)
);
CREATE TABLE IF NOT EXISTS entities (
    id TEXT PRIMARY KEY,                  -- org-scoped deterministic id
    org_id TEXT NOT NULL REFERENCES organizations(id),
    entity_type TEXT NOT NULL,
    source_record_id TEXT NOT NULL REFERENCES source_records(id),
    currency TEXT,
    amount REAL,
    counterparty TEXT,                    -- customer or vendor name, normalized key in payload
    date TEXT,                            -- ISO date of the record
    due_date TEXT,
    status TEXT,                          -- unpaid | paid | failed | active | cancelled | open | won | lost ...
    payload_json TEXT NOT NULL DEFAULT '{}',
    connection_id TEXT                    -- v1.2: part of entity identity
);
CREATE INDEX IF NOT EXISTS idx_entities_org_type ON entities(org_id, entity_type);
CREATE TABLE IF NOT EXISTS graph_nodes (
    org_id TEXT NOT NULL,
    node_key TEXT NOT NULL,               -- e.g. customer:acme
    node_type TEXT NOT NULL,
    label TEXT NOT NULL,
    PRIMARY KEY (org_id, node_key)
);
CREATE TABLE IF NOT EXISTS graph_edges (
    org_id TEXT NOT NULL,
    src_key TEXT NOT NULL,
    dst_key TEXT NOT NULL,
    rel TEXT NOT NULL,                    -- PAYS | SUPPLIES | GENERATES | COSTS | BELONGS_TO | CONVERTS_TO | CAUSED_BY
    weight REAL NOT NULL DEFAULT 0,
    PRIMARY KEY (org_id, src_key, dst_key, rel)
);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL REFERENCES organizations(id),
    started_at REAL NOT NULL,
    finished_at REAL,
    status TEXT NOT NULL DEFAULT 'running', -- running | ok | error
    sources_json TEXT NOT NULL DEFAULT '{}', -- {"csv": "ok", ...}
    detector_status_json TEXT NOT NULL DEFAULT '{}',
    totals_json TEXT NOT NULL DEFAULT '{}',
    summary TEXT
);
CREATE TABLE IF NOT EXISTS findings (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(id),
    org_id TEXT NOT NULL REFERENCES organizations(id),
    detector TEXT NOT NULL,
    category TEXT NOT NULL,               -- revenue_recovery | cost_savings | pricing
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    currency TEXT NOT NULL,
    amount_at_stake REAL NOT NULL,
    recovery_rate REAL NOT NULL,
    expected_value REAL NOT NULL,
    confidence TEXT NOT NULL,             -- low | medium | high
    effort INTEGER NOT NULL,              -- 1..3
    days_to_value INTEGER NOT NULL,
    evidence_json TEXT NOT NULL DEFAULT '{}',
    fingerprint TEXT,                     -- stable identity across runs (v1.2+)
    status TEXT NOT NULL DEFAULT 'open',  -- open | dismissed | claimed
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_findings_org ON findings(org_id, status);
CREATE TABLE IF NOT EXISTS claimed_results (
    id TEXT PRIMARY KEY,
    finding_id TEXT NOT NULL REFERENCES findings(id),
    org_id TEXT NOT NULL REFERENCES organizations(id),
    amount REAL NOT NULL,
    currency TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'unverified', -- unverified | verified | rejected
    evidence_note TEXT NOT NULL DEFAULT '',
    recorded_by TEXT NOT NULL,
    recorded_at REAL NOT NULL,
    verified_by TEXT,
    verified_at REAL,
    reject_reason TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS login_attempts (
    email TEXT NOT NULL,
    ts    REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_login_attempts ON login_attempts(email, ts);
-- Password reset tokens (single-use, time-limited).
CREATE TABLE IF NOT EXISTS password_reset_tokens (
    token_hash TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL REFERENCES users(id),
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    used_at    REAL          -- NULL until claimed
);
-- Team invitations (owner/admin invites a new member by email).
CREATE TABLE IF NOT EXISTS invitations (
    token_hash   TEXT PRIMARY KEY,
    org_id       TEXT NOT NULL REFERENCES organizations(id),
    invited_by   TEXT NOT NULL,   -- actor email
    email        TEXT NOT NULL,   -- invitee email
    role         TEXT NOT NULL DEFAULT 'member',
    created_at   REAL NOT NULL,
    expires_at   REAL NOT NULL,
    accepted_at  REAL           -- NULL until accepted
);
CREATE INDEX IF NOT EXISTS idx_invitations_org ON invitations(org_id);
-- Per-IP/email registration rate limit (prevent account-creation spam).
CREATE TABLE IF NOT EXISTS register_attempts (
    key TEXT NOT NULL,   -- hashed IP or email
    ts  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_register_attempts ON register_attempts(key, ts);
CREATE TABLE IF NOT EXISTS audit_log (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    detail_json TEXT NOT NULL DEFAULT '{}',
    prev_hash TEXT NOT NULL,
    hash TEXT NOT NULL
);
-- Reconciliation tables (cross-source payment identity + net projections).
CREATE TABLE IF NOT EXISTS economic_events (
    id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    identity_key TEXT NOT NULL,
    currency TEXT,
    gross REAL NOT NULL,
    net REAL NOT NULL,
    state TEXT NOT NULL,            -- PENDING | SETTLED | PARTIALLY_REVERSED | REVERSED | ON_HOLD | REVIEW_REQUIRED | MERGED
    data_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    UNIQUE (org_id, identity_key)
);
CREATE INDEX IF NOT EXISTS idx_events_org ON economic_events(org_id);
CREATE TABLE IF NOT EXISTS economic_aliases (
    id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    event_id TEXT,                  -- nullable: adjustments can be orphans until linked
    entity_id TEXT NOT NULL,        -- references entities.id
    source_record_id TEXT NOT NULL, -- references source_records.id
    data_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    UNIQUE (org_id, source_record_id)   -- one alias per source record, not per entity
);
CREATE INDEX IF NOT EXISTS idx_aliases_event ON economic_aliases(org_id, event_id);
CREATE TABLE IF NOT EXISTS reconciliation_candidates (
    id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    pair_key TEXT NOT NULL,
    left_id TEXT NOT NULL,
    right_id TEXT NOT NULL,
    data_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    UNIQUE (org_id, pair_key)
);
CREATE TABLE IF NOT EXISTS economic_revisions (
    id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    revision_key TEXT NOT NULL,
    data_json TEXT NOT NULL DEFAULT '{}',  -- append-only: never UPDATE this
    created_at REAL NOT NULL,
    UNIQUE (org_id, revision_key)
);
CREATE INDEX IF NOT EXISTS idx_revisions_event ON economic_revisions(org_id, event_id);
CREATE TABLE IF NOT EXISTS reconciliation_decisions (
    id TEXT PRIMARY KEY,
    org_id TEXT NOT NULL,
    event_id TEXT,
    data_json TEXT NOT NULL DEFAULT '{}',  -- append-only: never UPDATE this
    created_at REAL NOT NULL
);
"""


def connect(db_path: Optional[Path] = None) -> sqlite3.Connection:
    path = Path(db_path) if db_path else config.DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    # F-08: restrict the DB file to the owner account — it holds financial
    # records and connector credentials. Envelope encryption is roadmap P2.
    try:
        path.chmod(0o600)
    except OSError:
        pass
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


SCHEMA_VERSION = 2

# v1.2 migrations: (table, column, DDL) applied when the column is missing,
# so databases created by v1.0-v1.1 upgrade in place with no manual step.
_MIGRATIONS = [
    ("findings", "fingerprint",
     "ALTER TABLE findings ADD COLUMN fingerprint TEXT"),
    ("entities", "connection_id",
     "ALTER TABLE entities ADD COLUMN connection_id TEXT"),
]


def _migrate(conn: sqlite3.Connection) -> None:
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
    for table, column, ddl in _MIGRATIONS:
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if cols and column not in cols:
            conn.execute(ddl)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_findings_fingerprint ON findings(org_id, fingerprint)")
    conn.execute(
        "INSERT INTO schema_meta (key, value) VALUES ('schema_version', ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (str(SCHEMA_VERSION),))
    conn.commit()


def init_db(db_path: Optional[Path] = None) -> sqlite3.Connection:
    conn = connect(db_path)
    conn.executescript(SCHEMA)
    conn.commit()
    _migrate(conn)
    return conn


@contextmanager
def db(db_path: Optional[Path] = None) -> Iterator[sqlite3.Connection]:
    conn = init_db(db_path)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def new_id(prefix: str = "") -> str:
    return f"{prefix}{uuid.uuid4().hex}"


def stable_hash(*parts: str) -> str:
    h = hashlib.sha256()
    for part in parts:
        h.update(str(part).encode("utf-8"))
        h.update(b"\x00")
    return h.hexdigest()


def audit(conn: sqlite3.Connection, actor: str, action: str, detail: Optional[dict] = None) -> str:
    """Append a hash-chained audit row. Returns the row hash."""
    detail = detail or {}
    row = conn.execute("SELECT hash FROM audit_log ORDER BY seq DESC LIMIT 1").fetchone()
    prev = row["hash"] if row else "GENESIS"
    ts = time.time()
    payload = json.dumps(detail, sort_keys=True, default=str)
    digest = hashlib.sha256(f"{prev}|{ts}|{actor}|{action}|{payload}".encode("utf-8")).hexdigest()
    conn.execute(
        "INSERT INTO audit_log (ts, actor, action, detail_json, prev_hash, hash) VALUES (?,?,?,?,?,?)",
        (ts, actor, action, payload, prev, digest),
    )
    return digest


def verify_audit_chain(conn: sqlite3.Connection) -> bool:
    rows = conn.execute("SELECT * FROM audit_log ORDER BY seq").fetchall()
    prev = "GENESIS"
    for row in rows:
        expect = hashlib.sha256(
            f"{prev}|{row['ts']}|{row['actor']}|{row['action']}|{row['detail_json']}".encode("utf-8")
        ).hexdigest()
        if expect != row["hash"] or row["prev_hash"] != prev:
            return False
        prev = row["hash"]
    return True
