"""HTTP/JSON connector: pulls a JSON ledger from an HTTPS endpoint.

Configuration:
  url           - endpoint returning JSON (a list, or object containing a list)
  records_path  - optional dotted path to the list inside the JSON object
  token         - optional bearer token (sent as Authorization: Bearer)
  api_key       - optional key (sent as X-Api-Key)
  entity        - optional: force one kind for all records

Security hardening (Purple Team assessment):
  F-02 - SSRF guard: connection URLs are admin-supplied data; the server
         must not fetch loopback, private LAN, link-local (cloud metadata)
         or non-public addresses. Opt-in via FMM_ALLOW_PRIVATE_CONNECTORS=1
         for trusted local endpoints.
  F-11 - Per-fetch record cap.

Copyright (c) Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

import ipaddress
import os
import time
from urllib.parse import urlparse

import httpx

from .base import MAX_RECORDS_PER_FETCH, ConnectorError


_BENCHMARKING_NET = ipaddress.ip_network("198.18.0.0/15")


def _is_non_public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True for addresses a connector must never reach.

    Note: 198.18.0.0/15 (benchmarking range) is exempted — some egress
    resolvers (including this product's own hosting sandbox) synthesize
    public-host answers inside that range, and it is not routable to
    internal services.
    """
    if ip in _BENCHMARKING_NET:
        return False
    return (ip.is_loopback or ip.is_private or ip.is_link_local
            or ip.is_multicast or ip.is_reserved or ip.is_unspecified)


def _assert_url_allowed(url: str) -> None:
    """SSRF guard — raises ConnectorError for non-public targets.

    v1.2 hardening: HTTPS is required for non-local endpoints (bearer tokens
    must never travel in cleartext), and DNS names are RESOLVED and every
    resulting address is checked — v1.1 only checked literal IP hosts, so a
    public name resolving to a private address slipped through. Redirects
    are not followed (see fetch()), so a public URL cannot bounce the
    request inward after this check.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ConnectorError(
            f"connector URL scheme must be http or https, got {parsed.scheme!r}")
    if os.environ.get("FMM_ALLOW_PRIVATE_CONNECTORS") == "1":
        return
    host = (parsed.hostname or "").lower()
    if host == "localhost":
        raise ConnectorError(
            "connector URL points at localhost, blocked by SSRF policy; "
            "set FMM_ALLOW_PRIVATE_CONNECTORS=1 for a trusted local endpoint")
    if parsed.scheme != "https":
        raise ConnectorError(
            "connector URL must use https (credentials are sent with the "
            "request); set FMM_ALLOW_PRIVATE_CONNECTORS=1 only for a trusted "
            "local http endpoint")
    addresses: list[str] = []
    try:
        addresses = [str(ipaddress.ip_address(host))]
    except ValueError:
        import socket
        try:
            infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
        except OSError:
            return  # unresolvable here; the fetch itself will fail cleanly
        addresses = sorted({info[4][0] for info in infos})
    for addr in addresses:
        ip = ipaddress.ip_address(addr)
        if _is_non_public(ip):
            raise ConnectorError(
                f"connector URL host {host!r} resolves to non-public address "
                f"{addr}, blocked by SSRF policy; set "
                "FMM_ALLOW_PRIVATE_CONNECTORS=1 for a trusted local endpoint")


def _trust_env_for(url: str) -> bool:
    host = urlparse(url).hostname or ""
    if host == "localhost":
        return False
    try:
        ip = ipaddress.ip_address(host)
        return not (ip.is_loopback or ip.is_private or ip.is_link_local)
    except ValueError:
        return True


class HttpConnector:
    def __init__(self, cfg: dict, source_system: str = "http"):
        self.cfg = cfg
        self.source_system = source_system

    def fetch(self) -> list[dict]:
        url = (self.cfg.get("url") or "").strip()
        if not url:
            raise ConnectorError("http connection needs a url")
        _assert_url_allowed(url)
        headers = {"Accept": "application/json", "User-Agent": "FindMyMoney/1.0"}
        if self.cfg.get("token"):
            headers["Authorization"] = f"Bearer {self.cfg['token']}"
        if self.cfg.get("api_key"):
            headers["X-Api-Key"] = self.cfg["api_key"]
        last_error: Exception | None = None
        for attempt in range(3):
            try:
                # follow_redirects=False (v1.2): a redirect could send the
                # request — and its credentials — to a target the SSRF guard
                # never checked. Endpoints must return JSON directly.
                with httpx.Client(timeout=30.0, follow_redirects=False,
                                  trust_env=_trust_env_for(url)) as client:
                    resp = client.get(url, headers=headers)
                resp.raise_for_status()
                data = resp.json()
                break
            except Exception as exc:
                last_error = exc
                if attempt < 2:
                    time.sleep(1.5 * (attempt + 1))
        else:
            raise ConnectorError(f"http fetch failed after retries: {last_error}")
        records = self._extract(data)
        if len(records) > MAX_RECORDS_PER_FETCH:
            raise ConnectorError(
                f"http endpoint returned more than the per-connection limit "
                f"of {MAX_RECORDS_PER_FETCH} records")
        forced = (self.cfg.get("entity") or "").strip().lower()
        out: list[dict] = []
        for rec in records:
            if not isinstance(rec, dict):
                continue
            rec = dict(rec)
            if forced and not rec.get("kind"):
                rec["kind"] = forced
            out.append(rec)
        if not out:
            raise ConnectorError("http endpoint returned no records")
        return out

    def _extract(self, data) -> list:
        path = (self.cfg.get("records_path") or "").strip()
        node = data
        if path:
            for part in path.split("."):
                if isinstance(node, dict) and part in node:
                    node = node[part]
                else:
                    raise ConnectorError(f"records_path {path!r} not found in response")
        if isinstance(node, list):
            return node
        if isinstance(node, dict):
            for key in ("records", "data", "items", "results"):
                if isinstance(node.get(key), list):
                    return node[key]
            return [node]
        raise ConnectorError("http response was not a JSON object or list")
