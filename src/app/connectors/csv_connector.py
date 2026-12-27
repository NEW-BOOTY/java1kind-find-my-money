"""CSV connector: parses CSV text stored in the connection configuration.

One CSV connection carries one entity kind (config: entity, csv_text).
Numbers may use '.' or ',' as decimal separator; amounts are kept as strings
in the raw record and parsed during normalization.

Copyright (c) Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

import csv
import io

from .base import MAX_RECORDS_PER_FETCH, ConnectorError

VALID_KINDS = {
    "invoice", "payment", "expense", "customer", "vendor", "product",
    "subscription", "lead", "opportunity", "contract",
}


class CsvConnector:
    source_system = "csv"

    def __init__(self, cfg: dict):
        self.cfg = cfg

    def fetch(self) -> list[dict]:
        text = self.cfg.get("csv_text", "")
        kind = (self.cfg.get("entity") or "").strip().lower()
        if kind not in VALID_KINDS:
            raise ConnectorError(f"csv connection needs a valid entity kind, got {kind!r}")
        if not text.strip():
            raise ConnectorError("csv connection has no data (csv_text is empty)")
        reader = csv.DictReader(io.StringIO(text))
        if reader.fieldnames is None:
            raise ConnectorError("csv data has no header row")
        records: list[dict] = []
        for i, row in enumerate(reader, start=2):
            rec = {str(k).strip().lower(): (v.strip() if isinstance(v, str) else v)
                   for k, v in row.items() if k is not None}
            if not any(rec.values()):
                continue
            if not rec.get("id"):
                rec["id"] = f"row-{i}"
            rec["kind"] = kind
            records.append(rec)
            # F-11: per-connection record cap.
            if len(records) > MAX_RECORDS_PER_FETCH:
                raise ConnectorError(
                    f"csv data exceeds the per-connection limit of "
                    f"{MAX_RECORDS_PER_FETCH} records; split the export")
        if not records:
            raise ConnectorError("csv data contained no records")
        return records
