"""Reconciliation: cross-source payment identity and net cash projections.

Conservative by design — never infers recognized revenue. When the same
payment appears from two file sources with matching identity (same record id,
currency, amount, period, customer, invoice), they auto-merge into one
economic event. Cross-source matches (different providers) create a candidate
for human review, never auto-merged. Payment reversals (refunds, chargebacks,
disputes, write-offs, corrections) link to the original event and reduce its
net. All revisions and decisions are append-only.

Ported from the my-project reconciliation engine, adapted to raw SQLite.

Copyright (c) Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from decimal import Decimal
from typing import Optional

from . import db as dbmod
from . import normalize
from .money import money, minor_units

PAYMENTS = {"payment"}
ADJUSTMENTS = {
    "refund", "chargeback", "reversal", "failed_settlement",
    "dispute", "write_off", "correction",
}


class ReconciliationError(Exception):
    pass


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _hash(value) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, default=str, separators=(",", ":")).encode()
    ).hexdigest()


def _refs(payload: dict) -> set[str]:
    refs: set[str] = set()
    for key in ("payment_intent", "charge", "payment_id",
                "original_payment_id", "external_payment_id"):
        v = payload.get(key)
        if v:
            refs.add(str(v.get("id") if isinstance(v, dict) else v))
    return refs


def _to_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes")
    return bool(value)


def _get_source_record(conn, entity) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM source_records WHERE id = ?", (entity["source_record_id"],)
    ).fetchone()


def _get_connection(conn, source_record) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM connections WHERE id = ?", (source_record["connection_id"],)
    ).fetchone()


def _describe(conn, org_id, entity, source_record, connection) -> dict:
    """Extract identity metadata from a normalized entity and its source."""
    payload = json.loads(entity["payload_json"])
    references = _refs(payload)
    references.add(source_record["source_record_id"])
    customer = (entity["counterparty"] or "").strip().casefold()
    invoice = payload.get("invoice_id") or payload.get("invoice")
    if isinstance(invoice, dict):
        invoice = invoice.get("id")
    period = (entity["date"] or "")[:7] if entity["date"] else None
    return {
        "provider": connection["source_system"],
        "company_id": normalize.company_id_for(org_id),
        "references": sorted(references),
        "customer": customer,
        "invoice": str(invoice) if invoice else "",
        "period": period,
        "kind": entity["entity_type"],
    }


def _identity(org_id, entity, source_record, connection, info) -> str:
    """Compute the deterministic identity key for a payment.

    File sources (csv/http/xlsx): identity is the record's content fingerprint
    (id, currency, amount, period, customer, invoice) — so the same payment in
    two file imports auto-merges. Provider sources use provider-specific keys so
    cross-source matches become human-review candidates, not auto-merges.
    """
    payload = json.loads(entity["payload_json"])
    provider = connection["source_system"]
    src_id = source_record["source_record_id"]
    if provider == "stripe":
        pi = payload.get("payment_intent")
        if isinstance(pi, dict):
            pi = pi.get("id")
        return _hash(["stripe", info["company_id"], "payment", pi or src_id])
    if provider in ("csv", "http", "xlsx"):
        amt = str(money(entity["amount"] or 0).normalize())
        return _hash([
            "file", org_id, "payment", src_id, entity["currency"] or "USD",
            amt, info["period"], info["customer"], info["invoice"],
        ])
    return _hash([provider, info["company_id"], "payment", src_id])


def _settled(entity, payload, provider) -> bool:
    """Determine whether a payment actually settled (money received)."""
    status = (entity["status"] or "").lower()
    if status in ("failed", "cancelled", "canceled"):
        return False
    if provider == "stripe":
        return status == "succeeded" and payload.get("paid") is not False
    if provider == "quickbooks":
        return status not in ("deleted", "voided") and not payload.get("voided", False)
    settled = payload.get("settled")
    if settled is not None:
        return _to_bool(settled)
    return True  # default: treat as settled unless explicitly failed


# ---------------------------------------------------------------------------
# Core: resolve merges, register, recompute
# ---------------------------------------------------------------------------

def resolve(conn, org_id, event_id) -> sqlite3.Row:
    """Follow the merged_into chain to find the canonical (non-merged) event."""
    seen: set[str] = set()
    while event_id:
        if event_id in seen:
            raise ReconciliationError("reconciliation identity cycle")
        seen.add(event_id)
        event = conn.execute(
            "SELECT * FROM economic_events WHERE org_id = ? AND id = ?",
            (org_id, event_id),
        ).fetchone()
        if not event:
            raise ReconciliationError("economic event not found")
        data = json.loads(event["data_json"])
        if not data.get("merged_into"):
            return event
        event_id = data["merged_into"]
    raise ReconciliationError("economic event not found")


def register(conn, org_id, entity, source_record, connection) -> Optional[sqlite3.Row]:
    """Register one normalized entity (payment or adjustment) into reconciliation."""
    kind = entity["entity_type"]
    if kind not in PAYMENTS and kind not in ADJUSTMENTS:
        return None

    info = _describe(conn, org_id, entity, source_record, connection)

    # Find or create the alias for this entity (keyed on source_record.id so
    # the same payment from two different connections gets two aliases).
    alias = conn.execute(
        "SELECT * FROM economic_aliases WHERE org_id = ? AND source_record_id = ?",
        (org_id, source_record["id"]),
    ).fetchone()

    if not alias:
        info_with_originals = dict(info)
        info_with_originals["original_customer"] = info["customer"]
        info_with_originals["original_invoice"] = info["invoice"]
        info_with_originals["original_period"] = info["period"]
        alias_id = dbmod.new_id("alias_")
        conn.execute(
            "INSERT INTO economic_aliases (id, org_id, event_id, entity_id, source_record_id, "
            "data_json, created_at) VALUES (?,?,NULL,?,?,?,?)",
            (alias_id, org_id, entity["id"], source_record["id"],
             json.dumps(info_with_originals, default=str), time.time()),
        )
        alias = conn.execute(
            "SELECT * FROM economic_aliases WHERE id = ?", (alias_id,)
        ).fetchone()
    else:
        updated = {**json.loads(alias["data_json"]), **info}
        conn.execute(
            "UPDATE economic_aliases SET entity_id = ?, data_json = ? WHERE id = ?",
            (entity["id"], json.dumps(updated, default=str), alias["id"]),
        )
        alias = conn.execute(
            "SELECT * FROM economic_aliases WHERE id = ?", (alias["id"],)
        ).fetchone()

    payload = json.loads(source_record["record_json"])

    # For payments: find or create the economic event via identity key.
    if kind in PAYMENTS and not alias["event_id"]:
        ident = _identity(org_id, entity, source_record, connection, info)
        event = conn.execute(
            "SELECT * FROM economic_events WHERE org_id = ? AND identity_key = ?",
            (org_id, ident),
        ).fetchone()
        if not event:
            gross = float(money(entity["amount"] or 0))
            event_id = dbmod.new_id("evt_")
            conn.execute(
                "INSERT INTO economic_events (id, org_id, identity_key, currency, gross, net, "
                "state, data_json, created_at) VALUES (?,?,?,?,?,?, 'PENDING', ?,?)",
                (event_id, org_id, ident, entity["currency"] or "USD",
                 gross, gross, json.dumps(info, default=str), time.time()),
            )
            event = conn.execute(
                "SELECT * FROM economic_events WHERE id = ?", (event_id,)
            ).fetchone()
        resolved = resolve(conn, org_id, event["id"])
        conn.execute(
            "UPDATE economic_aliases SET event_id = ? WHERE id = ?",
            (resolved["id"], alias["id"]),
        )
        alias = conn.execute(
            "SELECT * FROM economic_aliases WHERE id = ?", (alias["id"],)
        ).fetchone()

    # Stripe: track the maximum cumulative refunded amount observed.
    if connection["source_system"] == "stripe" and kind in PAYMENTS:
        alias_data = json.loads(alias["data_json"])
        observed = minor_units(
            payload.get("amount_refunded", 0), entity["currency"] or "USD"
        )
        current_max = money(alias_data.get("maximum_refunded", "0"))
        alias_data["maximum_refunded"] = str(max(current_max, observed))
        conn.execute(
            "UPDATE economic_aliases SET data_json = ? WHERE id = ?",
            (json.dumps(alias_data, default=str), alias["id"]),
        )

    # Revisit orphan adjustments: a refund can arrive before its payment.
    all_aliases = conn.execute(
        "SELECT * FROM economic_aliases WHERE org_id = ?", (org_id,)
    ).fetchall()
    payment_aliases = [
        a for a in all_aliases
        if json.loads(a["data_json"]).get("kind") in PAYMENTS and a["event_id"]
    ]
    touched: set[str] = set()
    if alias["event_id"]:
        touched.add(alias["event_id"])

    for a in all_aliases:
        a_data = json.loads(a["data_json"])
        if a_data.get("kind") not in ADJUSTMENTS or a["event_id"]:
            continue
        targets: set[str] = set()
        for p in payment_aliases:
            p_data = json.loads(p["data_json"])
            if (p_data.get("provider") == a_data.get("provider")
                    and p_data.get("company_id") == a_data.get("company_id")
                    and set(p_data.get("references", []))
                    & set(a_data.get("references", []))):
                targets.add(resolve(conn, org_id, p["event_id"])["id"])
        if len(targets) == 1:
            target = targets.pop()
            # Currency must match before linking an adjustment to an event.
            target_event = conn.execute(
                "SELECT * FROM economic_events WHERE id = ?", (target,)
            ).fetchone()
            adj_entity = conn.execute(
                "SELECT * FROM entities WHERE id = ?", (a["entity_id"],)
            ).fetchone()
            if (target_event and adj_entity
                    and (adj_entity["currency"] or "").upper()
                    == (target_event["currency"] or "").upper()):
                conn.execute(
                    "UPDATE economic_aliases SET event_id = ? WHERE id = ?",
                    (target, a["id"]),
                )
                touched.add(target)

    for eid in touched:
        ev = conn.execute(
            "SELECT * FROM economic_events WHERE id = ?", (eid,)
        ).fetchone()
        if ev:
            recompute(conn, org_id, ev)

    # For a new payment event, surface cross-source merge candidates.
    if alias["event_id"] and kind in PAYMENTS:
        _candidates(conn, org_id, resolve(conn, org_id, alias["event_id"]))

    return alias


def recompute(conn, org_id, event) -> sqlite3.Row:
    """Recompute the net amount and state for an economic event.

    Collects all aliases (payments + adjustments), determines holds, refunds,
    and validity, then sets the net and state. Creates an append-only revision
    when the projection changes. Fails closed (REVIEW_REQUIRED, net=0) on any
    inconsistency.
    """
    aliases = conn.execute(
        "SELECT * FROM economic_aliases WHERE org_id = ? AND event_id = ?",
        (org_id, event["id"]),
    ).fetchall()

    snapshots: list = []
    reported = Decimal(0)
    refunds: dict[str, Decimal] = {}
    credits: list = []
    holds = False
    invalid = False
    gross = money(event["gross"])

    for a in aliases:
        entity = conn.execute(
            "SELECT * FROM entities WHERE id = ?", (a["entity_id"],)
        ).fetchone()
        if not entity:
            continue
        source_record = _get_source_record(conn, a)
        payload = json.loads(source_record["record_json"]) if source_record else {}
        a_data = json.loads(a["data_json"])
        snapshots.append([a["id"], a["source_record_id"]])

        if entity["currency"] and entity["currency"] != event["currency"]:
            invalid = True
            continue

        if a_data.get("kind") in PAYMENTS:
            # --- Payment alias ---
            if money(entity["amount"] or 0) != gross:
                invalid = True
            for k in ("customer", "invoice", "period"):
                if a_data.get("original_" + k) != a_data.get(k):
                    invalid = True
            if not _settled(entity, payload, a_data.get("provider", "")):
                holds = True
            if payload.get("disputed") is True:
                dispute_aliases = [
                    x for x in aliases
                    if json.loads(x["data_json"]).get("kind") == "dispute"
                ]
                statuses = []
                for da in dispute_aliases:
                    da_entity = conn.execute(
                        "SELECT * FROM entities WHERE id = ?", (da["entity_id"],)
                    ).fetchone()
                    if da_entity:
                        da_sr = _get_source_record(conn, da)
                        da_payload = json.loads(da_sr["record_json"]) if da_sr else {}
                        statuses.append((da_payload.get("status") or da_entity["status"] or "").lower())
                if not statuses or any(
                    s not in ("won", "warning_closed") for s in statuses
                ):
                    holds = True
            if payload.get("written_off") is True or _to_bool(
                payload.get("written_off", False)
            ):
                holds = True
            # Track refunded amount.
            if a_data.get("provider") == "stripe":
                refunded = minor_units(
                    payload.get("amount_refunded", 0), event["currency"] or "USD"
                )
            elif payload.get("refunded") is True or _to_bool(payload.get("refunded", False)):
                refunded = money(payload.get("amount_refunded", 0))
                if not refunded:
                    refunded = gross
            else:
                refunded = money(payload.get("amount_refunded", 0))
            max_refunded = money(a_data.get("maximum_refunded", "0"))
            reported = max(reported, refunded, max_refunded)
        else:
            # --- Adjustment alias ---
            status = (entity["status"] or payload.get("status", "") or "").lower()
            if status in ("failed", "canceled", "cancelled") \
                    and a_data.get("kind") != "failed_settlement":
                continue
            if a_data.get("kind") == "dispute":
                if status not in ("won", "warning_closed"):
                    holds = True
            elif a_data.get("kind") == "write_off":
                holds = True
            elif a_data.get("kind") == "correction" \
                    and payload.get("correction_direction") == "credit":
                credits.append((a, payload, entity))
            else:
                adj_key = a_data.get("adjustment_key") or _hash([
                    a_data.get("provider", ""), a_data.get("company_id", ""),
                    entity["entity_type"],
                    source_record["source_record_id"] if source_record else "",
                ])
                refunds[adj_key] = max(
                    refunds.get(adj_key, Decimal(0)),
                    money(entity["amount"] or 0),
                )

    # Process credit corrections (reverse a specific refund).
    for a, payload, entity in credits:
        a_data = json.loads(a["data_json"])
        target = _hash([
            a_data.get("provider", ""), a_data.get("company_id", ""),
            payload.get("corrects_kind", "refund"), payload.get("corrects_id", ""),
        ])
        if target not in refunds or refunds[target] != money(entity["amount"] or 0):
            invalid = True
        else:
            refunds[target] = Decimal(0)

    deduction = max(reported, sum(refunds.values(), Decimal(0)))
    if deduction > gross:
        invalid = True

    net = Decimal(0) if holds or invalid else max(Decimal(0), gross - deduction)

    if invalid:
        state = "REVIEW_REQUIRED"
    elif holds:
        state = "ON_HOLD"
    elif net == 0:
        state = "REVERSED"
    elif net < gross:
        state = "PARTIALLY_REVERSED"
    else:
        state = "SETTLED"

    content_key = _hash([event["id"], sorted(snapshots), str(net), state])
    event_data = json.loads(event["data_json"])
    if event_data.get("projection_digest") == content_key:
        return event

    revision_key = _hash([content_key, event_data.get("last_revision", "")])
    existing_rev = conn.execute(
        "SELECT * FROM economic_revisions WHERE org_id = ? AND revision_key = ?",
        (org_id, revision_key),
    ).fetchone()
    if not existing_rev:
        conn.execute(
            "INSERT INTO economic_revisions (id, org_id, event_id, revision_key, "
            "data_json, created_at) VALUES (?,?,?,?,?,?)",
            (
                dbmod.new_id("rev_"), org_id, event["id"], revision_key,
                json.dumps({
                    "previous_net": str(money(event["net"])),
                    "net": str(net),
                    "delta": str(net - money(event["net"])),
                    "gross": str(gross),
                    "currency": event["currency"],
                    "state": state,
                    "source_versions": snapshots,
                }, default=str),
                time.time(),
            ),
        )

    conn.execute(
        "UPDATE economic_events SET net = ?, state = ?, data_json = ? WHERE id = ?",
        (
            float(net), state,
            json.dumps({
                **event_data,
                "projection_digest": content_key,
                "last_revision": revision_key,
            }, default=str),
            event["id"],
        ),
    )
    return conn.execute(
        "SELECT * FROM economic_events WHERE id = ?", (event["id"],)
    ).fetchone()


def _candidates(conn, org_id, event) -> None:
    """Surface potential cross-source duplicate events for human review.

    Two events with the same currency and gross amount are candidates when
    they share a reference OR have the same customer in the same period.
    Never auto-merged — always requires a human decision.
    """
    others = conn.execute(
        "SELECT * FROM economic_events WHERE org_id = ? AND currency = ? AND gross = ? "
        "AND id != ? AND state != 'MERGED'",
        (org_id, event["currency"], event["gross"], event["id"]),
    ).fetchall()

    event_data = json.loads(event["data_json"])
    for other in others:
        other_data = json.loads(other["data_json"])
        if other_data.get("merged_into"):
            continue
        same_customer = (
            bool(event_data.get("customer"))
            and event_data.get("customer") == other_data.get("customer")
        )
        shared = (
            set(event_data.get("references", []))
            & set(other_data.get("references", []))
        )
        if not shared and not (
            same_customer and event_data.get("period") == other_data.get("period")
        ):
            continue
        left, right = sorted([event["id"], other["id"]])
        pair = _hash([left, right])
        existing = conn.execute(
            "SELECT * FROM reconciliation_candidates WHERE org_id = ? AND pair_key = ?",
            (org_id, pair),
        ).fetchone()
        if not existing:
            conn.execute(
                "INSERT INTO reconciliation_candidates (id, org_id, pair_key, left_id, "
                "right_id, data_json, created_at) VALUES (?,?,?,?,?,?,?)",
                (
                    dbmod.new_id("cand_"), org_id, pair, left, right,
                    json.dumps({
                        "status": "PENDING",
                        "confidence": "0.95" if shared else "0.85",
                        "rule": "shared_reference" if shared
                        else "currency_amount_date_customer",
                        "automatic_merge": False,
                    }, default=str),
                    time.time(),
                ),
            )


def decide(conn, org_id, candidate_id, actor, approve, reason) -> sqlite3.Row:
    """Record a human decision on a reconciliation candidate.

    approve=True merges the two events (aliases move to the canonical one).
    approve=False marks them as distinct. Decisions are append-only; a
    candidate already reviewed raises an error.
    """
    candidate = conn.execute(
        "SELECT * FROM reconciliation_candidates WHERE org_id = ? AND id = ?",
        (org_id, candidate_id),
    ).fetchone()
    if not candidate:
        raise ReconciliationError("candidate not found")
    c_data = json.loads(candidate["data_json"])
    if c_data["status"] != "PENDING":
        raise ReconciliationError("candidate already reviewed")

    left = resolve(conn, org_id, candidate["left_id"])
    right = resolve(conn, org_id, candidate["right_id"])
    moved: list[str] = []

    if approve:
        if left["currency"] != right["currency"] or money(left["gross"]) != money(right["gross"]):
            raise ReconciliationError("currency and gross amount must agree")
        if left["id"] != right["id"]:
            right_aliases = conn.execute(
                "SELECT * FROM economic_aliases WHERE org_id = ? AND event_id = ?",
                (org_id, right["id"]),
            ).fetchall()
            for a in right_aliases:
                moved.append(a["id"])
                conn.execute(
                    "UPDATE economic_aliases SET event_id = ? WHERE id = ?",
                    (left["id"], a["id"]),
                )
            right_data = json.loads(right["data_json"])
            right_data["merged_into"] = left["id"]
            conn.execute(
                "UPDATE economic_events SET net = 0, state = 'MERGED', data_json = ? "
                "WHERE id = ?",
                (json.dumps(right_data, default=str), right["id"]),
            )
            recompute(conn, org_id, left)

    c_data["status"] = "MATCHED" if approve else "DISTINCT"
    c_data["reviewer"] = actor
    conn.execute(
        "UPDATE reconciliation_candidates SET data_json = ? WHERE id = ?",
        (json.dumps(c_data, default=str), candidate["id"]),
    )

    decision_id = dbmod.new_id("dec_")
    conn.execute(
        "INSERT INTO reconciliation_decisions (id, org_id, event_id, data_json, created_at) "
        "VALUES (?,?,?,?,?)",
        (
            decision_id, org_id, left["id"],
            json.dumps({
                "moved_alias_ids": moved,
                "candidate_id": candidate["id"],
                "left_id": left["id"],
                "right_id": right["id"],
                "approve": approve,
                "reason": reason,
                "actor": actor,
            }, default=str),
            time.time(),
        ),
    )
    dbmod.audit(conn, actor, "reconciliation.decision", {
        "candidate_id": candidate["id"], "approve": approve, "reason": reason})
    return conn.execute(
        "SELECT * FROM reconciliation_decisions WHERE id = ?", (decision_id,)
    ).fetchone()


def backfill(conn, org_id) -> dict:
    """Process all payment and adjustment entities for an organization.

    Called by the orchestrator after normalization. Idempotent: re-running
    on unchanged data produces no new revisions (the projection digest
    short-circuits).
    """
    kinds = list(PAYMENTS | ADJUSTMENTS)
    placeholders = ",".join("?" * len(kinds))
    entities = conn.execute(
        f"SELECT * FROM entities WHERE org_id = ? AND entity_type IN ({placeholders}) "
        "ORDER BY date",
        (org_id, *kinds),
    ).fetchall()

    for entity in entities:
        source_record = _get_source_record(conn, entity)
        if not source_record:
            continue
        connection = _get_connection(conn, source_record)
        if not connection:
            continue
        register(conn, org_id, entity, source_record, connection)

    event_count = conn.execute(
        "SELECT COUNT(*) AS c FROM economic_events WHERE org_id = ?", (org_id,)
    ).fetchone()["c"]
    alias_count = conn.execute(
        "SELECT COUNT(*) AS c FROM economic_aliases WHERE org_id = ?", (org_id,)
    ).fetchone()["c"]
    candidate_count = conn.execute(
        "SELECT COUNT(*) AS c FROM reconciliation_candidates WHERE org_id = ? "
        "AND data_json LIKE '%PENDING%'", (org_id,)
    ).fetchone()["c"]
    return {
        "events": event_count,
        "aliases": alias_count,
        "pending_candidates": candidate_count,
    }


def overview(conn, org_id) -> dict:
    """Return the reconciliation state for the web UI."""
    events = conn.execute(
        "SELECT * FROM economic_events WHERE org_id = ? AND state != 'MERGED' "
        "ORDER BY created_at",
        (org_id,),
    ).fetchall()
    candidates = conn.execute(
        "SELECT * FROM reconciliation_candidates WHERE org_id = ? ORDER BY created_at",
        (org_id,),
    ).fetchall()
    decisions = conn.execute(
        "SELECT * FROM reconciliation_decisions WHERE org_id = ? "
        "ORDER BY created_at DESC LIMIT 50",
        (org_id,),
    ).fetchall()
    revisions = conn.execute(
        "SELECT * FROM economic_revisions WHERE org_id = ? "
        "ORDER BY created_at DESC LIMIT 50",
        (org_id,),
    ).fetchall()

    def _enrich_event(row):
        d = dict(row)
        d["data"] = json.loads(row["data_json"])
        return d

    def _enrich_candidate(row):
        d = dict(row)
        d["data"] = json.loads(row["data_json"])
        return d

    return {
        "events": [_enrich_event(e) for e in events],
        "candidates": [_enrich_candidate(c) for c in candidates],
        "decisions": [dict(d) for d in decisions],
        "revisions": [dict(r) for r in revisions],
    }
