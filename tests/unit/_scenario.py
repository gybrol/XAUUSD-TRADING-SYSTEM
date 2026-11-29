"""Bar-by-bar scenario driver for strategy tests.

Each timeframe holds a list of *closed* bars; the market view always appends one
forming bar after them, as MT5 does. ``close_bar`` adds a closed bar and the
strategy step then sees it as shift 1.
"""

from __future__ import annotations

from xauusd_bot.config.trading_parameters import M36Parameters
from xauusd_bot.core.models import Candle, LevelSource, LiquidityLevel, Timeframe
from xauusd_bot.core.series import Series
from xauusd_bot.strategy.engine import M36Strategy
from xauusd_bot.strategy.market_view import MarketView

POINT = 0.001
DIGITS = 3
T0 = 1_795_564_800  # 2026-11-25 00:00 server time (Wednesday)


def c(t: int, o: float, h: float, l: float, cl: float) -> Candle:  # noqa: E741
    return Candle(t, o, h, l, cl)


class Scenario:
    def __init__(self, params: M36Parameters | None = None, levels=None, timeframes=(Timeframe.M5,),
                 base_bars: int | dict = 60, start: int = T0, fixes=None):
        self.params = params or M36Parameters()
        self.events: list[tuple[str, str, str]] = []
        self.levels = levels if levels is not None else [
            LiquidityLevel("PDH", 101.0, start - 86400, LevelSource.PREVIOUS_DAY, True)
        ]
        self.closed: dict[Timeframe, list[Candle]] = {}
        for tf in timeframes:
            n = base_bars[tf] if isinstance(base_bars, dict) else base_bars
            self.closed[tf] = [c(start + i * tf.seconds, 100.0, 100.5, 99.5, 100.0) for i in range(n)]
        extra = {"fixes": fixes} if fixes is not None else {}
        self.strategy = M36Strategy(self.params, "XAUUSDm", POINT, DIGITS,
                                    sink=lambda cat, ev, msg, det: self.events.append((cat, ev, msg)), **extra)

    def next_time(self, tf: Timeframe) -> int:
        return self.closed[tf][-1].time + tf.seconds

    def close_bar(self, tf: Timeframe, o: float, h: float, l: float, cl: float) -> int:  # noqa: E741
        t = self.next_time(tf)
        self.closed[tf].append(c(t, o, h, l, cl))
        return t

    def close_flat(self, tf: Timeframe, n: int = 1, price: float = 100.0) -> None:
        for _ in range(n):
            self.close_bar(tf, price, price + 0.5, price - 0.5, price)

    def market(self) -> MarketView:
        series = {}
        for tf, bars in self.closed.items():
            forming = c(bars[-1].time + tf.seconds, bars[-1].close, bars[-1].close, bars[-1].close, bars[-1].close)
            series[tf] = Series(bars + [forming])
        return MarketView(series)

    def step(self) -> None:
        m = self.market()
        now = max(m.full(tf)[0].time for tf in self.closed) + 30
        self.strategy.step(m, self.levels, {tf: True for tf in self.closed}, now)

    def a(self, tf: Timeframe = Timeframe.M5):
        return self.strategy.analysis[tf]

    def lifecycle(self) -> list[str]:
        return [ev for cat, ev, _ in self.events if cat == "LIFECYCLE"]

    def messages(self, contains: str) -> list[str]:
        return [msg for _, _, msg in self.events if contains in msg]


def run_bearish_m5_setup(sc: Scenario) -> dict[str, int]:
    """Drive a textbook bearish M5 setup to rejection. Returns the key bar times."""
    tf = Timeframe.M5
    sc.step()
    t = {}
    t["sweep"] = sc.close_bar(tf, 100.0, 101.5, 99.8, 100.6)  # wick above PDH 101, close below
    sc.step()
    t["displacement"] = sc.close_bar(tf, 100.5, 100.6, 98.5, 98.6)  # body 1.9, range 2.1
    sc.step()
    t["structure"] = sc.close_bar(tf, 98.6, 98.7, 97.6, 97.8)  # closes below prior 12-bar low 98.5
    sc.step()
    t["fvg"] = sc.close_bar(tf, 97.8, 98.0, 97.0, 97.2)  # high 98.0 < displacement low 98.5
    sc.step()
    t["away"] = sc.close_bar(tf, 97.3, 97.9, 97.0, 97.5)  # does not reach the FVG
    sc.step()
    t["rejection"] = sc.close_bar(tf, 98.0, 98.4, 97.8, 97.9)  # touches 98.0-98.5, upper wick 0.4 >= 1.2 x 0.1
    sc.step()
    return t
