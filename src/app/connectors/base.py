"""Connector framework: every connector yields raw records in canonical shape.

A canonical record is a dict with at least:
  id    - the source system's record id (string)
  kind  - invoice | payment | expense | customer | vendor | product |
          subscription | lead | opportunity | contract
plus kind-specific fields (amount, currency, date, due_date, status,
customer, vendor, product, ...). Provider payloads are translated into this
shape by app.connectors.mappers before the connector returns them.

Copyright (c) Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

from typing import Protocol


class ConnectorError(Exception):
    """Raised when a connector cannot fetch its source data."""


# F-11: hard bound on one fetch — an unbounded response is a memory/CPU
# denial-of-service vector. Split large exports across multiple connections.
MAX_RECORDS_PER_FETCH = 50_000


class Connector(Protocol):
    source_system: str

    def fetch(self) -> list[dict]:
        """Return raw canonical records, or raise ConnectorError."""
        ...


def get_connector(source_system: str, cfg: dict) -> "Connector":
    from .csv_connector import CsvConnector
    from .http_connector import HttpConnector

    if source_system == "csv":
        return CsvConnector(cfg)
    if source_system in ("http", "quickbooks", "stripe", "hubspot", "m365", "xero"):
        return HttpConnector(cfg, source_system=source_system)
    raise ConnectorError(f"unknown source system: {source_system}")
