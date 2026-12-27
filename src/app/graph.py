"""Money Graph: the business relationship graph (PRD Phase 2).

Implemented as a relational graph layer over the normalized entities:
nodes are companies, customers, vendors, products, invoices, subscriptions
and opportunities; edges model how money flows (PAYS, SUPPLIES, GENERATES,
COSTS, BELONGS_TO, CONVERTS_TO). Queries support revenue attribution
(which customers generate revenue; which invoices remain unpaid along the
chain) and root-cause chains used by detector evidence.

Copyright (c) Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

import json
import sqlite3


def _node(conn: sqlite3.Connection, org_id: str, key: str, ntype: str, label: str) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO graph_nodes (org_id, node_key, node_type, label) VALUES (?,?,?,?)",
        (org_id, key, ntype, label),
    )


def _edge(conn: sqlite3.Connection, org_id: str, src: str, dst: str, rel: str, weight: float) -> None:
    conn.execute(
        "INSERT INTO graph_edges (org_id, src_key, dst_key, rel, weight) VALUES (?,?,?,?,?) "
        "ON CONFLICT(org_id, src_key, dst_key, rel) DO UPDATE SET weight = weight + excluded.weight",
        (org_id, src, dst, rel, weight),
    )


def rebuild_graph(conn: sqlite3.Connection, org_id: str, org_name: str) -> dict:
    conn.execute("DELETE FROM graph_nodes WHERE org_id = ?", (org_id,))
    conn.execute("DELETE FROM graph_edges WHERE org_id = ?", (org_id,))
    company_key = "company:self"
    _node(conn, org_id, company_key, "company", org_name)
    rows = conn.execute("SELECT * FROM entities WHERE org_id = ?", (org_id,)).fetchall()
    counts = {"nodes": 1, "edges": 0}
    for row in rows:
        payload = json.loads(row["payload_json"])
        kind = row["entity_type"]
        party = (row["counterparty"] or "").strip()
        amount = row["amount"] or 0.0
        if kind == "invoice" and party:
            ck = f"customer:{party.lower()}"
            _node(conn, org_id, ck, "customer", party)
            ik = f"invoice:{row['id']}"
            _node(conn, org_id, ik, "invoice", f"Invoice {payload.get('id', '')}")
            _edge(conn, org_id, ck, ik, "GENERATES", amount); counts["edges"] += 1
            _edge(conn, org_id, ik, company_key, "GENERATES", amount); counts["edges"] += 1
            if row["status"] == "paid":
                _edge(conn, org_id, ck, company_key, "PAYS", amount); counts["edges"] += 1
        elif kind == "payment" and party:
            ck = f"customer:{party.lower()}"
            _node(conn, org_id, ck, "customer", party)
            if row["status"] == "succeeded":
                _edge(conn, org_id, ck, company_key, "PAYS", amount); counts["edges"] += 1
        elif kind == "expense":
            vendor = str(payload.get("vendor") or party or "vendor").strip()
            vk = f"vendor:{vendor.lower()}"
            _node(conn, org_id, vk, "vendor", vendor)
            _edge(conn, org_id, company_key, vk, "PAYS", amount); counts["edges"] += 1
            product = str(payload.get("product") or payload.get("description") or "").strip()
            if product:
                pk = f"product:{product.lower()}"
                _node(conn, org_id, pk, "product", product)
                _edge(conn, org_id, vk, pk, "SUPPLIES", amount); counts["edges"] += 1
                _edge(conn, org_id, company_key, pk, "COSTS", amount); counts["edges"] += 1
        elif kind == "subscription":
            product = str(payload.get("product") or party or "subscription").strip()
            pk = f"product:{product.lower()}"
            _node(conn, org_id, pk, "product", product)
            _edge(conn, org_id, company_key, pk, "COSTS", amount); counts["edges"] += 1
        elif kind == "opportunity" and party:
            ck = f"customer:{party.lower()}"
            _node(conn, org_id, ck, "customer", party)
            ok = f"opportunity:{row['id']}"
            _node(conn, org_id, ok, "opportunity", f"Opportunity {payload.get('id', '')}")
            _edge(conn, org_id, ok, ck, "CONVERTS_TO", amount); counts["edges"] += 1
        elif kind == "lead":
            name = party or str(payload.get("name") or "lead")
            lk = f"lead:{name.lower()}"
            _node(conn, org_id, lk, "lead", name)
            _edge(conn, org_id, lk, company_key, "BELONGS_TO", amount); counts["edges"] += 1
    node_count = conn.execute(
        "SELECT COUNT(*) AS c FROM graph_nodes WHERE org_id = ?", (org_id,)
    ).fetchone()["c"]
    edge_count = conn.execute(
        "SELECT COUNT(*) AS c FROM graph_edges WHERE org_id = ?", (org_id,)
    ).fetchone()["c"]
    return {"nodes": node_count, "edges": edge_count}


def revenue_attribution(conn: sqlite3.Connection, org_id: str) -> list[dict]:
    """Top customers by paid revenue flowing into the company node."""
    rows = conn.execute(
        "SELECT src_key, SUM(weight) AS total FROM graph_edges "
        "WHERE org_id = ? AND rel = 'PAYS' AND dst_key = 'company:self' GROUP BY src_key "
        "ORDER BY total DESC LIMIT 25",
        (org_id,),
    ).fetchall()
    out = []
    for row in rows:
        node = conn.execute(
            "SELECT label FROM graph_nodes WHERE org_id = ? AND node_key = ?", (org_id, row["src_key"])
        ).fetchone()
        out.append({"customer": node["label"] if node else row["src_key"], "paid_total": round(row["total"], 2)})
    return out
