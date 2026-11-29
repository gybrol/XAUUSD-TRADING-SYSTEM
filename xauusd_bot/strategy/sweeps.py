"""Liquidity sweep detection: port of M36.1 lines 596-720.

* ``SweepBook.detect``   DetectSweeps (604-640): M1, M5, M15, M30, H1; each closed candle
                         is evaluated once per timeframe against every level.
* ``SweepBook.register`` RegisterSweep (642-707): duplicate suppression across
                         timeframes, 16-slot ring, event ID ``LEVEL_PERIOD_TF_time``.
* ``SweepBook.expire``   ExpireSweeps (709-720): inactive after ``sweep_max_age_bars``.

Parity notes (analysis report): the first timeframe to see an excursion keeps it,
usually M1 (D2); several levels swept by one candle create several events and the
candidate later takes the last one (D5); event IDs can collide for levels sharing a
name (D5); when the ring is full the oldest event is overwritten even if active (D15).
Switches in ``config/defect_fixes.py`` (all off by default) fix D2 and the D5 ID collision.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from ..config.defect_fixes import NONE, DefectFixes
from ..config.trading_parameters import M36Parameters
from ..core.models import LiquidityLevel, Timeframe
from .logbook import LogBook
from .market_view import MarketView

MAX_SWEEPS = 16  # line 59
SWEEP_PRICE_TOLERANCE_POINTS = 3.0  # line 650
SWEEP_TIMEFRAMES = (Timeframe.M1, Timeframe.M5, Timeframe.M15, Timeframe.M30, Timeframe.H1)  # line 600


def source_points(level_name: str) -> int:
    """LiquidityQualityPoints (2240-2248): substring match on the level name."""
    if "PDH" in level_name or "PDL" in level_name:
        return 15
    if "ASIAN" in level_name:
        return 13
    if "H1 SWING" in level_name:
        return 11
    if "M15 SWING" in level_name:
        return 8
    return 0


def period_enum_name(tf: Timeframe) -> str:
    """EnumToString(ENUM_TIMEFRAMES), e.g. PERIOD_M5."""
    return f"PERIOD_{tf.value}"


@dataclass(slots=True)
class SweepEvent:
    """SweepEvent struct (79-92)."""

    event_id: str
    level_name: str
    level_price: float
    candle_high: float
    candle_low: float
    candle_close: float
    candle_time: int
    confirmed_at: int
    timeframe: Timeframe
    bearish_sweep: bool
    active: bool

    def to_dict(self) -> dict:
        d = asdict(self)
        d["timeframe"] = self.timeframe.value
        d["direction"] = "BEARISH" if self.bearish_sweep else "BULLISH"
        return d


class SweepBook:
    def __init__(self, params: M36Parameters, point: float, fixes: DefectFixes = NONE):
        self.params = params
        self.point = point
        self.fixes = fixes
        self.sweeps: list[SweepEvent] = []  # g_sweeps[0 .. g_sweepCount-1]
        self.last_evaluated: dict[Timeframe, int] = {tf: 0 for tf in SWEEP_TIMEFRAMES}  # static in DetectSweeps

    def detect(self, market: MarketView, levels: list[LiquidityLevel], tf_ready: dict[Timeframe, bool],
               book: LogBook) -> None:
        for tf in SWEEP_TIMEFRAMES:
            if not tf_ready.get(tf, False):
                continue
            r = market.rates(tf, 4)
            if len(r) < 4:
                continue
            candle_time = r[1].time
            if self.last_evaluated[tf] == candle_time:
                continue
            self.last_evaluated[tf] = candle_time
            c = r[1]
            for lv in levels:
                bearish = lv.is_high and c.high > lv.price and c.close < lv.price
                bullish = (not lv.is_high) and c.low < lv.price and c.close > lv.price
                if bearish or bullish:
                    self.register(lv, c, tf, bearish, book)

    def register(self, level: LiquidityLevel, candle, tf: Timeframe, bearish: bool, book: LogBook) -> None:
        new_seconds = max(tf.seconds, 60)
        new_start = candle.time
        new_end = new_start + new_seconds
        tolerance = self.point * SWEEP_PRICE_TOLERANCE_POINTS

        for s in self.sweeps:
            if s.level_name != level.name or s.bearish_sweep != bearish or abs(s.level_price - level.price) > tolerance:
                continue
            old_seconds = max(s.timeframe.seconds, 60)
            old_start = s.candle_time
            old_end = old_start + old_seconds
            sync_gap = max(new_seconds, old_seconds)
            if (self.fixes.d2_m1_does_not_suppress_entry_timeframes and s.timeframe == Timeframe.M1
                    and tf != Timeframe.M1):
                continue  # D2 fix: M1 can never trade, so its observation must not take the excursion
            if new_start <= old_end + sync_gap and old_start <= new_end + sync_gap:
                book.log_event(
                    f"Duplicate timeframe observation suppressed for {level.name} @ {book.px(level.price)} "
                    f"({period_enum_name(tf)} linked to {period_enum_name(s.timeframe)})"
                )
                return

        event_id = f"{level.name}_{period_enum_name(tf)}_{candle.time}"
        if self.fixes.d5_strongest_sweep_source and any(s.event_id == event_id for s in self.sweeps):
            event_id += f"@{book.px(level.price)}"  # D5 fix: two levels sharing a name, same candle
        event = SweepEvent(
            event_id=event_id,
            level_name=level.name,
            level_price=level.price,
            candle_high=candle.high,
            candle_low=candle.low,
            candle_close=candle.close,
            candle_time=candle.time,
            confirmed_at=candle.time + tf.seconds,
            timeframe=tf,
            bearish_sweep=bearish,
            active=True,
        )
        if len(self.sweeps) < MAX_SWEEPS:
            self.sweeps.append(event)
        else:
            slot = 0
            for i in range(1, MAX_SWEEPS):
                if self.sweeps[i].candle_time < self.sweeps[slot].candle_time:
                    slot = i
            self.sweeps[slot] = event

        direction = "BEARISH SWEEP above high" if bearish else "BULLISH SWEEP below low"
        book.log_event(
            f"SWEEP_ID={event.event_id} | {direction} | {level.name} @ {book.px(level.price)} | "
            f"canonical TF {period_enum_name(tf)} | {book.ts(candle.time)}"
        )

    def expire(self, market: MarketView) -> None:
        for s in self.sweeps:
            if not s.active:
                continue
            shift = market.bar_shift(s.timeframe, s.candle_time)
            if shift < 0 or shift > self.params.sweep_max_age_bars:
                s.active = False
