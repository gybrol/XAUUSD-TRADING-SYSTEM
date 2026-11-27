"""MQL5 rounding helpers.

MQL5 ``MathRound`` and ``NormalizeDouble`` round halves away from zero; Python's
``round`` rounds halves to even. Prices, spreads and volumes go through these so
the results match the EA.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal


def mql_round(value: float) -> int:
    """MathRound: nearest integer, halves away from zero."""
    return int(Decimal(repr(value)).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def normalize_double(value: float, digits: int) -> float:
    """NormalizeDouble(value, digits)."""
    q = Decimal(1).scaleb(-digits)
    return float(Decimal(repr(value)).quantize(q, rounding=ROUND_HALF_UP))
