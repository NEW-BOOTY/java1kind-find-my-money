"""Authentication, sessions, CSRF and RBAC helpers.

Security hardening (Purple Team assessment v1.0.1):
  F-01 - Login throttling: per-account failure window prevents brute force.
  F-09 - Timing oracle fix: DUMMY_HASH ensures unknown accounts take the
         same PBKDF2 time as known ones (no account enumeration).

Copyright (c) Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import time
from typing import Optional

from . import config, db as dbmod

_PBKDF2_ROUNDS = 240_000


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ROUNDS)
    return f"pbkdf2_sha256${_PBKDF2_ROUNDS}${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, rounds, salt_hex, dk_hex = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(rounds)
        )
        return hmac.compare_digest(dk.hex(), dk_hex)
    except (ValueError, TypeError):
        return False


# F-09: valid-format hash of a random password so unknown-email lookups
# run the same PBKDF2 work as real ones — no timing oracle.
DUMMY_HASH = hash_password(secrets.token_urlsafe(24))

# F-01: brute-force throttle constants.
MAX_LOGIN_FAILURES = 5
LOGIN_WINDOW_SECONDS = 15 * 60


def recent_login_failures(conn: sqlite3.Connection, email: str) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM login_attempts WHERE email = ? AND ts > ?",
        (email, time.time() - LOGIN_WINDOW_SECONDS),
    ).fetchone()
    return int(row["n"])


def record_login_failure(conn: sqlite3.Connection, email: str) -> None:
    conn.execute("INSERT INTO login_attempts (email, ts) VALUES (?,?)",
                 (email, time.time()))


def clear_login_failures(conn: sqlite3.Connection, email: str) -> None:
    conn.execute("DELETE FROM login_attempts WHERE email = ?", (email,))


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(conn: sqlite3.Connection, user_id: str) -> tuple[str, str]:
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    now = time.time()
    conn.execute(
        "INSERT INTO sessions (token_hash, user_id, csrf_token, created_at, expires_at) VALUES (?,?,?,?,?)",
        (_token_hash(token), user_id, csrf, now, now + config.SESSION_TTL_HOURS * 3600),
    )
    return token, csrf


def get_session_user(conn: sqlite3.Connection, token: Optional[str]) -> Optional[sqlite3.Row]:
    if not token:
        return None
    row = conn.execute(
        "SELECT s.csrf_token, s.expires_at, u.* FROM sessions s JOIN users u ON u.id = s.user_id "
        "WHERE s.token_hash = ?",
        (_token_hash(token),),
    ).fetchone()
    if not row or row["expires_at"] < time.time():
        return None
    return row


def destroy_session(conn: sqlite3.Connection, token: Optional[str]) -> None:
    if token:
        conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))


def check_csrf(session_row: sqlite3.Row, supplied: Optional[str]) -> bool:
    return bool(supplied) and hmac.compare_digest(session_row["csrf_token"], supplied)


ROLE_ORDER = {"member": 1, "admin": 2, "owner": 3}


def require_role(conn: sqlite3.Connection, user_id: str, org_id: str, minimum: str) -> Optional[str]:
    row = conn.execute(
        "SELECT role FROM memberships WHERE user_id = ? AND org_id = ?", (user_id, org_id)
    ).fetchone()
    if not row:
        return None
    if ROLE_ORDER.get(row["role"], 0) >= ROLE_ORDER[minimum]:
        return row["role"]
    return None
