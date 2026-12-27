"""Normalization engine: raw source records -> universal business objects.

Every fetched record is stored verbatim as a source_record (deduplicated by
content hash, mirroring the evidence model of the original app: content_hash,
imported_at, financial_period, normalization_version), then projected into a
typed entity row the detectors and the money graph work on.

Copyright (c) Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any, Optional

from . import config
from .connectors import mappers

ENTITY_KINDS = {
    "invoice", "payment", "expense", "customer", "vendor", "product",
    "subscription", "lead", "opportunity", "contract",
    # Adjustment kinds (used by the reconciliation engine for payment reversals).
    "refund", "chargeback", "reversal", "failed_settlement",
    "dispute", "write_off", "correction",
}


def canonical_json(rec: dict) -> str:
    return json.dumps(rec, sort_keys=True, separators=(",", ":"), default=str)


def content_hash(rec: dict) -> str:
    return hashlib.sha256(canonical_json(rec).encode("utf-8")).hexdigest()


def company_id_for(org_id: str) -> str:
    return hashlib.sha256(f"company:{org_id}".encode("utf-8")).hexdigest()


def connection_key_for(connection_id: str) -> str:
    return hashlib.sha256(f"connection:{connection_id}".encode("utf-8")).hexdigest()


def parse_amount(value: Any) -> float:
    if value is None or value == "":
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace("\u00a0", "").replace(" ", "")
    if "," in text and "." in text:
        text = text.replace(",", "") if text.rfind(",") < text.rfind(".") else text.replace(".", "").replace(",", ".")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return 0.0


def parse_date(value: Any) -> Optional[str]:
    if not value:
        return None
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d.%m.%Y", "%m/%d/%Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text[:19], fmt).date().isoformat()
        except ValueError:
            continue
    return text[:10] if len(text) >= 10 else None


def financial_period(date_str: Optional[str]) -> Optional[str]:
    return date_str[:7] if date_str else None


def _counterparty(kind: str, rec: dict) -> str:
    if kind in ("invoice", "payment", "opportunity", "contract"):
        return str(rec.get("customer") or rec.get("counterparty") or "")
    if kind in ("expense", "subscription"):
        return str(rec.get("vendor") or rec.get("product") or rec.get("counterparty") or "")
    if kind in ("refund", "chargeback", "reversal", "failed_settlement",
                "dispute", "write_off", "correction"):
        return str(rec.get("customer") or rec.get("counterparty") or "")
    if kind == "customer":
        return str(rec.get("name") or rec.get("customer") or "")
    if kind == "vendor":
        return str(rec.get("name") or rec.get("vendor") or "")
    if kind == "lead":
        return str(rec.get("company") or rec.get("name") or "")
    return str(rec.get("name") or "")


def ingest_records(
    conn: sqlite3.Connection,
    org_id: str,
    connection: sqlite3.Row,
    raw_records: list[dict],
) -> dict:
    """Store + normalize a batch of fetched records. Returns counts."""
    stats = {"fetched": len(raw_records), "new": 0, "duplicates": 0, "unrecognized": 0, "entities": 0}
    now = time.time()
    now_iso = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    company_id = company_id_for(org_id)
    for raw in raw_records:
        rec = mappers.translate(connection["source_system"], raw)
        if rec is None:
            stats["unrecognized"] += 1
            continue
        kind = str(rec.get("kind") or "").strip().lower()
        if kind not in ENTITY_KINDS:
            stats["unrecognized"] += 1
            continue
        source_record_id = str(rec.get("id") or "")
        if not source_record_id:
            stats["unrecognized"] += 1
            continue
        chash = content_hash(rec)
        record_id = hashlib.sha256(
            f"{connection['id']}|{kind}|{source_record_id}|{chash}".encode("utf-8")
        ).hexdigest()
        stored = dict(rec)
        stored["financial_period"] = financial_period(parse_date(rec.get("date")))
        stored["normalization_version"] = config.NORMALIZATION_VERSION
        cur = conn.execute(
            "INSERT OR IGNORE INTO source_records (id, connection_id, org_id, source_system, "
            "company_id, entity, source_record_id, source_updated_at, imported_at, content_hash, record_json) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                record_id, connection["id"], org_id, connection["source_system"], company_id,
                kind, source_record_id, None, now, chash,
                json.dumps(stored, sort_keys=True, default=str),
            ),
        )
        if cur.rowcount == 0:
            stats["duplicates"] += 1
            continue
        stats["new"] += 1
        # v1.2: connection is part of entity identity — the same record id
        # arriving from two connections must not overwrite itself (that broke
        # cross-source reconciliation, the exact case it exists for).
        entity_id = hashlib.sha256(
            f"{org_id}|{connection['id']}|{kind}|{source_record_id}".encode("utf-8")).hexdigest()
        date = parse_date(rec.get("date") or rec.get("created") or rec.get("start_date"))
        conn.execute(
            "INSERT OR REPLACE INTO entities (id, org_id, source_record_id, entity_type, currency, "
            "amount, counterparty, date, due_date, status, payload_json, connection_id) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                entity_id, org_id, record_id, kind,
                str(rec.get("currency") or "").upper() or None,
                parse_amount(rec.get("amount") if rec.get("amount") is not None else rec.get("value")),
                _counterparty(kind, rec),
                date,
                parse_date(rec.get("due_date") or rec.get("end_date") or rec.get("renews_at")),
                str(rec.get("status") or rec.get("stage") or "").strip().lower() or None,
                json.dumps(rec, sort_keys=True, default=str),
                connection["id"],
            ),
        )
        stats["entities"] += 1
    return stats


def source_record_view(row: sqlite3.Row) -> dict:
    """The JSON shape shown by the 'Accounting source record' viewer."""
    return {
        "id": row["id"],
        "connection_id": connection_key_for(row["connection_id"]),
        "source_system": row["source_system"],
        "company_id": row["company_id"],
        "entity": row["entity"],
        "source_record_id": row["source_record_id"],
        "source_updated_at": row["source_updated_at"],
        "imported_at": datetime.fromtimestamp(row["imported_at"], timezone.utc)
        .astimezone().isoformat(timespec="milliseconds"),
        "content_hash": row["content_hash"],
        "record": json.loads(row["record_json"]),
    }
