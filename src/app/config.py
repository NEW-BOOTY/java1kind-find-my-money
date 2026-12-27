"""Runtime configuration for FIND MY MONEY.

Copyright (c) Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("FMM_DATA_DIR", BASE_DIR / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)

HOST = os.environ.get("FMM_HOST", "127.0.0.1")
PORT = int(os.environ.get("FMM_PORT", "3000"))
DB_PATH = Path(os.environ.get("FMM_DB_PATH", DATA_DIR / "find_my_money.db"))
BASE_URL = os.environ.get("FMM_BASE_URL", f"http://{HOST}:{PORT}")


def _load_or_create_secret() -> str:
    env = os.environ.get("FMM_SECRET_KEY")
    if env:
        return env
    secret_file = DATA_DIR / ".secret_key"
    if secret_file.exists():
        return secret_file.read_text(encoding="utf-8").strip()
    value = secrets.token_urlsafe(48)
    secret_file.write_text(value, encoding="utf-8")
    try:
        secret_file.chmod(0o600)
    except OSError:
        pass
    return value


SECRET_KEY = _load_or_create_secret()
SESSION_TTL_HOURS = int(os.environ.get("FMM_SESSION_TTL_HOURS", "24"))

# F-07: set FMM_COOKIE_SECURE=1 when serving over HTTPS (internet-facing).
COOKIE_SECURE = os.environ.get("FMM_COOKIE_SECURE") == "1"

# F-02: HTTP connectors refuse loopback/private/link-local targets by default.
# Set FMM_ALLOW_PRIVATE_CONNECTORS=1 only for a trusted local ledger endpoint.
ALLOW_PRIVATE_CONNECTORS = os.environ.get("FMM_ALLOW_PRIVATE_CONNECTORS") == "1"

NORMALIZATION_VERSION = 1

# --- Stripe billing ---
# Set these env vars to enable the subscription checkout flow.
# Use sk_test_... during development; sk_live_... for production.
# STRIPE_SECRET_KEY, STRIPE_WEBHOOK_SECRET, STRIPE_PRICE_ID are required.
# Generate STRIPE_PRICE_ID after creating the $128/mo product in your Stripe dashboard.
STRIPE_SECRET_KEY     = os.environ.get("STRIPE_SECRET_KEY", "")
STRIPE_WEBHOOK_SECRET = os.environ.get("STRIPE_WEBHOOK_SECRET", "")
STRIPE_PRICE_ID       = os.environ.get("STRIPE_PRICE_ID", "")

# --- Email (transactional) ---
# Set SMTP env vars to enable password-reset and invite emails.
# If FMM_SMTP_HOST is unset the app works without email — admins use the CLI.
SMTP_HOST     = os.environ.get("FMM_SMTP_HOST", "")
SMTP_PORT     = int(os.environ.get("FMM_SMTP_PORT", "587"))
SMTP_USER     = os.environ.get("FMM_SMTP_USER", "")
SMTP_PASSWORD = os.environ.get("FMM_SMTP_PASSWORD", "")
SMTP_FROM     = os.environ.get("FMM_SMTP_FROM", "noreply@findmoney.java1kind.xyz")
APP_BASE_URL  = os.environ.get("FMM_BASE_URL", "https://findmoney.java1kind.xyz")

# --- Rate limits ---
# Password reset requests per email per window (prevents oracle/spam).
RESET_MAX_PER_WINDOW   = int(os.environ.get("FMM_RESET_MAX_PER_WINDOW", "3"))
RESET_WINDOW_SECONDS   = int(os.environ.get("FMM_RESET_WINDOW_SECONDS", str(60 * 60)))  # 1 hour
RESET_TOKEN_TTL        = int(os.environ.get("FMM_RESET_TOKEN_TTL", str(60 * 30)))       # 30 min
# Registration attempts per IP per window.
REGISTER_MAX_PER_WINDOW = int(os.environ.get("FMM_REGISTER_MAX_PER_WINDOW", "10"))
REGISTER_WINDOW_SECONDS = int(os.environ.get("FMM_REGISTER_WINDOW_SECONDS", str(60 * 60)))
