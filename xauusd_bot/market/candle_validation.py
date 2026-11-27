"""Candle validation for the nine scanned timeframes.

M36.1 performs no explicit candle validation; this is a Phase 1 safety addition that
only *reports* problems. It never alters or drops bars, so strategy parity is kept.

Errors: data that would make strategy calculations wrong (bad OHLC, duplicate or
out-of-order times). Warnings: unusual but possible data (zero-range bars,
misaligned bar times). Info: session gaps, which are normal for gold (daily
break, weekends).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..core.clock import server_parts
from ..core.models import Timeframe
from ..core.series import Series

_ALIGNED = {Timeframe.M1, Timeframe.M5, Timeframe.M15, Timeframe.M30, Timeframe.H1, Timeframe.H4, Timeframe.D1}


@dataclass(slots=True)
class ValidationReport:
    timeframe: Timeframe
    bars: int
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    gap_count: int = 0
    largest_gap_seconds: int = 0
    weekend_gaps: int = 0

    @property
    def ok(self) -> bool:
        return not self.errors

    def issues(self) -> list[str]:
        return [f"ERROR: {e}" for e in self.errors] + [f"WARNING: {w}" for w in self.warnings]

    def to_dict(self) -> dict:
        return {
            "timeframe": self.timeframe.value,
            "bars": self.bars,
            "ok": self.ok,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "gap_count": self.gap_count,
            "largest_gap_seconds": self.largest_gap_seconds,
            "weekend_gaps": self.weekend_gaps,
        }


def _spans_weekend(t0: int, t1: int) -> bool:
    """True if the interval (t0, t1) contains any part of a server-time Saturday or Sunday."""
    t = t0
    while t < t1:
        if server_parts(t).day_of_week in (0, 6):
            return True
        t += 3600 * 6
    return server_parts(t1).day_of_week in (0, 6)


def validate_series(series: Series, tf: Timeframe, max_listed: int = 5) -> ValidationReport:
    rep = ValidationReport(tf, len(series))
    bars = series.oldest_first()
    if not bars:
        rep.errors.append("no bars returned")
        return rep

    bad_ohlc = dup = order = zero = misaligned = 0
    period = tf.seconds
    for idx, c in enumerate(bars):
        closed = idx < len(bars) - 1  # last element is the forming bar
        if min(c.open, c.high, c.low, c.close) <= 0 or c.high < c.low or c.high < max(c.open, c.close) or c.low > min(
            c.open, c.close
        ):
            bad_ohlc += 1
            if bad_ohlc <= max_listed:
                rep.errors.append(f"inconsistent OHLC at bar {c.time} (O={c.open} H={c.high} L={c.low} C={c.close})")
        if closed and c.high == c.low:
            zero += 1
        if tf in _ALIGNED and c.time % period != 0:
            misaligned += 1
        if idx:
            prev = bars[idx - 1].time
            if c.time == prev:
                dup += 1
            elif c.time < prev:
                order += 1
            elif tf in (Timeframe.M1, Timeframe.M5, Timeframe.M15, Timeframe.M30, Timeframe.H1, Timeframe.H4):
                gap = c.time - prev
                if gap > period:
                    if _spans_weekend(prev, c.time):
                        rep.weekend_gaps += 1
                    else:
                        rep.gap_count += 1
                        rep.largest_gap_seconds = max(rep.largest_gap_seconds, gap - period)

    if dup:
        rep.errors.append(f"{dup} duplicate bar time(s)")
    if order:
        rep.errors.append(f"{order} bar(s) out of chronological order")
    if bad_ohlc > max_listed:
        rep.errors.append(f"... {bad_ohlc} bars with inconsistent OHLC in total")
    if zero:
        rep.warnings.append(f"{zero} closed zero-range bar(s)")
    if misaligned:
        rep.warnings.append(f"{misaligned} bar time(s) not aligned to the {tf.value} period")
    return rep
