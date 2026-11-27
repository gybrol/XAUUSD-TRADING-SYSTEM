"""Candle fixture builders for unit tests."""

from __future__ import annotations

from datetime import datetime, timezone

from xauusd_bot.core.models import Candle, Timeframe
from xauusd_bot.core.series import Series


def ts(y: int, mo: int, d: int, h: int = 0, mi: int = 0) -> int:
    """Server-time timestamp (server wall clock encoded as UTC, like MT5)."""
    return int(datetime(y, mo, d, h, mi, tzinfo=timezone.utc).timestamp())


def bar(t: int, high: float, low: float, open_: float | None = None, close: float | None = None) -> Candle:
    o = (high + low) / 2 if open_ is None else open_
    c = (high + low) / 2 if close is None else close
    return Candle(t, o, high, low, c)


def flat_bars(start: int, period: int, n: int, high: float = 100.0, low: float = 99.0) -> list[Candle]:
    return [bar(start + i * period, high, low) for i in range(n)]


def set_shift(bars: list[Candle], shift: int, high: float | None = None, low: float | None = None) -> None:
    """Modify the bar at MQL5 shift ``shift`` (0 = newest) in an oldest-first list."""
    i = len(bars) - 1 - shift
    b = bars[i]
    h = b.high if high is None else high
    lo = b.low if low is None else low
    bars[i] = bar(b.time, h, lo)


def rates_fn(data: dict[Timeframe, list[Candle]]):
    """rates(tf, count) like CopyRates(symbol, tf, 0, count)."""

    def rates(tf: Timeframe, count: int) -> Series:
        return Series(data.get(tf, [])[-count:])

    return rates
