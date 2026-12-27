"""Decimal-based money handling with currency-aware rounding.

Every monetary amount in reconciliation is a Decimal, never a float. This
prevents the rounding errors that accumulate when float arithmetic is used
for financial calculations. No external dependencies (no pycountry).

Copyright (c) Devin B. Royal. All Rights Reserved.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation

# ISO 4211 currency exponent sets. Most currencies use 2 decimal places;
# these are the exceptions. Stripe represents UGX/ISK in hundredths.
ZERO_DECIMAL = {
    "BIF", "CLP", "DJF", "GNF", "JPY", "KMF", "KRW", "MGA", "PYG", "RWF",
    "UGX", "VND", "VUV", "XAF", "XOF", "XPF",
}
THREE_DECIMAL = {"BHD", "JOD", "KWD", "OMR", "TND"}


def money(value) -> Decimal:
    """Parse a value into a validated Decimal amount.

    Raises ValueError on non-finite values, absurd magnitudes, or excessive
    precision (more than 6 decimal places in the source).
    """
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError("Invalid amount") from None
    if not amount.is_finite() or abs(amount) >= Decimal("1000000000000000000") \
            or amount.as_tuple().exponent < -6:
        raise ValueError("Invalid amount precision or range")
    return amount


def round_currency(value, code: str) -> Decimal:
    """Round to the correct number of decimal places for the currency."""
    digits = 0 if code in ZERO_DECIMAL else 3 if code in THREE_DECIMAL else 2
    return Decimal(str(value)).quantize(Decimal(1).scaleb(-digits))


def minor_units(value: int, code: str) -> Decimal:
    """Convert integer minor units (e.g. Stripe cents) to a Decimal amount."""
    digits = 3 if code in THREE_DECIMAL else 0 if code in ZERO_DECIMAL and code != "UGX" else 2
    return money(value) / (Decimal(10) ** digits)


def json_safe(value):
    """Convert Decimals to strings for JSON serialization."""
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict):
        return {k: json_safe(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [json_safe(v) for v in value]
    return value
