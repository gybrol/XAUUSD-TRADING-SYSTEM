"""Liquidity reference map: line-by-line port of M36.1 lines 429-594.

Parity notes (see the M36.1 analysis report, defects D14/D15):
  * Build order is PDH/PDL, Asian, H1 swings, M15 swings. Order matters because a
    later level within 2 points of an earlier same-side level is dropped.
  * PDH/PDL come from D1 shift 1, the last completed server-time D1 bar. On Monday
    that is Friday (or Sunday, if the broker prints Sunday D1 bars).
  * Asian levels use today's server-date bars only and are published only after
    the session has ended. Before the end hour there are no Asian levels.
  * Swings use strict inequalities (equal highs are not swings), skip the forming
    bar, need ``swing_right_bars`` closed bars on the newer side, and keep only the
    nearest 4 highs and 4 lows per timeframe.
  * If fewer bars than requested are available, the EA's GetRates() fails and that
    source produces no levels. This is reproduced.

This module is pure: it receives a ``rates`` callable and never imports MetaTrader5.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ..config.trading_parameters import M36Parameters
from ..core.clock import server_parts
from ..core.models import LevelSource, LiquidityLevel, Timeframe
from ..core.series import Series

MAX_LEVELS = 32  # line 58
MAX_SWINGS_PER_SIDE = 4  # lines 567, 583, 588
LEVEL_DEDUP_POINTS = 2.0  # line 443

# rates(tf, count) must behave like CopyRates(symbol, tf, 0, count): newest-first
# Series, shift 0 is the forming bar, may contain fewer than ``count`` bars.
RatesFn = Callable[[Timeframe, int], Series]


@dataclass(slots=True)
class _Builder:
    params: M36Parameters
    point: float
    digits: int
    levels: list[LiquidityLevel]

    def add_level(self, name: str, price: float, formed: int, source: LevelSource, is_high: bool) -> None:
        """AddLevel (lines 436-458)."""
        if price <= 0 or len(self.levels) >= MAX_LEVELS:
            return
        tolerance = self.point * LEVEL_DEDUP_POINTS
        for lv in self.levels:
            if abs(lv.price - price) <= tolerance and lv.is_high == is_high:
                return
        self.levels.append(LiquidityLevel(name, round(price, self.digits), formed, source, is_high))


def _get_rates(rates: RatesFn, tf: Timeframe, count: int) -> Series | None:
    """GetRates (lines 460-465): fails unless the full count is copied."""
    r = rates(tf, count)
    return r if len(r) >= count else None


def _previous_day(b: _Builder, rates: RatesFn) -> None:
    """BuildPreviousDayLevels (lines 481-493)."""
    if not b.params.use_previous_day_levels:
        return
    d1 = _get_rates(rates, Timeframe.D1, 3)
    if d1 is None:
        return
    b.add_level("PDH", d1[1].high, d1[1].time, LevelSource.PREVIOUS_DAY, True)
    b.add_level("PDL", d1[1].low, d1[1].time, LevelSource.PREVIOUS_DAY, False)


def asian_in_session(hour: int, start: int, end: int) -> bool:
    """Session membership test (lines 527-531). End hour is exclusive."""
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


def asian_session_complete(now_hour: int, start: int, end: int) -> bool:
    """Lines 546-548."""
    if start < end:
        return now_hour >= end
    return end <= now_hour < start


def _asian(b: _Builder, rates: RatesFn, now_server: int) -> None:
    """BuildAsianLevels (lines 495-554)."""
    p = b.params
    if not p.use_asian_session_levels:
        return
    start, end = p.asian_start_hour, p.asian_end_hour
    if start < 0 or start > 23 or end < 0 or end > 23 or start == end:
        return

    need = min(p.bars_to_load, 500)
    m15 = rates(Timeframe.M15, need)
    copied = len(m15)
    if copied < 10:
        return

    now = server_parts(now_server)
    today_key = now.date_key
    high, low = float("-inf"), float("inf")
    first_time = 0
    found = False

    for i in range(copied - 1, 0, -1):  # oldest -> newest, skip forming bar 0
        bar = server_parts(m15[i].time)
        if bar.date_key != today_key:
            continue
        if not asian_in_session(bar.hour, start, end):
            continue
        if not found:
            first_time = m15[i].time
            found = True
        high = max(high, m15[i].high)
        low = min(low, m15[i].low)

    if found and asian_session_complete(now.hour, start, end):
        b.add_level("ASIAN HIGH", high, first_time, LevelSource.ASIAN_SESSION, True)
        b.add_level("ASIAN LOW", low, first_time, LevelSource.ASIAN_SESSION, False)


def find_swings(r: Series, count: int, left: int, right: int, max_per_side: int = MAX_SWINGS_PER_SIDE):
    """Swing scan of BuildSwingLevels (lines 564-593).

    Returns a list of (kind, shift) in discovery order, kind = "HIGH" or "LOW".
    Discovery runs from the newest confirmed pivot (shift right+1) backwards.
    """
    out: list[tuple[str, int]] = []
    added_high = added_low = 0
    i = right + 1
    while i < count - left and (added_high < max_per_side or added_low < max_per_side):
        swing_high = swing_low = True
        for j in range(1, left + 1):  # older bars
            if r[i].high <= r[i + j].high:
                swing_high = False
            if r[i].low >= r[i + j].low:
                swing_low = False
        for j in range(1, right + 1):  # newer bars
            if r[i].high <= r[i - j].high:
                swing_high = False
            if r[i].low >= r[i - j].low:
                swing_low = False
        if swing_high and added_high < max_per_side:
            out.append(("HIGH", i))
            added_high += 1
        if swing_low and added_low < max_per_side:
            out.append(("LOW", i))
            added_low += 1
        i += 1
    return out


def _swings(b: _Builder, rates: RatesFn, tf: Timeframe, source: LevelSource, label: str) -> None:
    """BuildSwingLevels (lines 556-594)."""
    p = b.params
    count = min(p.swing_lookback + p.swing_left_bars + p.swing_right_bars + 5, p.bars_to_load)
    r = _get_rates(rates, tf, count)
    if r is None:
        return
    for kind, i in find_swings(r, count, p.swing_left_bars, p.swing_right_bars):
        if kind == "HIGH":
            b.add_level(f"{label} SWING HIGH", r[i].high, r[i].time, source, True)
        else:
            b.add_level(f"{label} SWING LOW", r[i].low, r[i].time, source, False)


def build_liquidity_map(
    params: M36Parameters, rates: RatesFn, now_server: int, point: float, digits: int
) -> list[LiquidityLevel]:
    """BuildLiquidityMap (lines 467-479), without chart drawing.

    ``now_server`` is the equivalent of TimeCurrent(): the latest server time known
    to the terminal (use the symbol's last tick time).
    """
    b = _Builder(params, point, digits, [])
    _previous_day(b, rates)
    _asian(b, rates, now_server)
    if params.use_h1_swing_levels:
        _swings(b, rates, Timeframe.H1, LevelSource.H1_SWING, "H1")
    if params.use_m15_swing_levels:
        _swings(b, rates, Timeframe.M15, LevelSource.M15_SWING, "M15")
    return b.levels


def diff_levels(old: list[LiquidityLevel], new: list[LiquidityLevel]) -> tuple[list[LiquidityLevel], list[LiquidityLevel]]:
    """Levels added and removed between two builds (for the audit log)."""
    key = lambda lv: (lv.name, lv.price, lv.is_high, lv.formed)  # noqa: E731
    old_keys = {key(x) for x in old}
    new_keys = {key(x) for x in new}
    return [x for x in new if key(x) not in old_keys], [x for x in old if key(x) not in new_keys]
