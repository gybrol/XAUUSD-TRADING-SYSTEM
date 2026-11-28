"""Replay provider: serves historical bars to the real engine as if they were live.

The engine, strategy, risk engine and executor are the same code that runs live; only the
provider changes. The replay advances one M1 bar per engine cycle. At step ``i`` the
server time is the open of M1 bar ``i``:
  * closed bars are every bar that ended at or before that time;
  * the forming bar of each timeframe is built from the M1 bars of its period so far plus
    the open of bar ``i`` (the first tick of the new minute);
  * the tick is that open (bid) plus the spread.

Difference from live (documented in the report): M36.1 runs every second, the replay once
per minute, so anything the EA would do between two minute opens happens at the next one.
"""

from __future__ import annotations

from bisect import bisect_left

from ..core.models import ALL_TIMEFRAMES, Candle, SymbolSpec, TickSnapshot, Timeframe
from ..core.series import Series
from ..market.synthetic import _bucket
from .simulator import SimBroker


class ReplayProvider:
    source_name = "BACKTEST"

    def __init__(self, symbol: str, bars: dict[Timeframe, list[Candle]], spec: SymbolSpec, broker: SimBroker,
                 spread_points: int | None = None):
        """``spread_points=None`` uses each M1 bar's recorded spread (MT5 stores it per bar)."""
        self.symbol = symbol
        self.bars = bars
        self.spec = spec
        self.broker = broker
        self.fixed_spread = spread_points
        self.m1 = bars[Timeframe.M1]
        self.times = {tf: [c.time for c in bars[tf]] for tf in ALL_TIMEFRAMES}
        self.i = 0
        self._forming: dict[Timeframe, Candle] = {}

    # Replay control -----------------------------------------------------
    def index_at(self, server_time: int) -> int:
        return bisect_left(self.times[Timeframe.M1], server_time)

    def set_index(self, i: int) -> None:
        """Jump to M1 bar ``i`` (used once at the start of a test)."""
        self.i = i
        self._agg = {}
        for tf in ALL_TIMEFRAMES:
            start = _bucket(self.now, tf)
            j = bisect_left(self.times[Timeframe.M1], start)
            part = self.m1[j:i]
            self._agg[tf] = (start, part[0].open, max(c.high for c in part), min(c.low for c in part)) if part \
                else (start, None, None, None)
        self._forming = {}
        self.broker.tick_now = self.tick()

    def advance(self) -> Candle:
        """Close M1 bar ``i`` and move to ``i + 1``. Returns the bar that just closed."""
        closed = self.m1[self.i]
        self.i += 1
        now = self.now
        for tf, (start, o, h, l_) in self._agg.items():
            new_start = _bucket(now, tf)
            if new_start != start:
                start, o, h, l_ = new_start, None, None, None
            if closed.time >= start:
                o = closed.open if o is None else o
                h = closed.high if h is None else max(h, closed.high)
                l_ = closed.low if l_ is None else min(l_, closed.low)
            self._agg[tf] = (start, o, h, l_)
        self._forming = {}
        self.broker.tick_now = self.tick()
        return closed

    @property
    def now(self) -> int:
        return self.m1[self.i].time

    def spread_points(self) -> int:
        return self.fixed_spread if self.fixed_spread is not None else self.m1[self.i].spread

    def _forming_bar(self, tf: Timeframe) -> Candle:
        bar = self._forming.get(tf)
        if bar is None:
            start, o, h, l_ = self._agg[tf]
            op = self.m1[self.i].open
            bar = Candle(start, op if o is None else o, op if h is None else max(h, op),
                         op if l_ is None else min(l_, op), op)
            self._forming[tf] = bar
        return bar

    # Provider protocol -------------------------------------------------
    def connect(self) -> bool:
        return True

    def shutdown(self) -> None:
        return None

    def is_connected(self) -> bool:
        return True

    def last_error(self) -> str:
        return ""

    def rates(self, tf: Timeframe, count: int) -> Series:
        forming = self._forming_bar(tf)
        k = bisect_left(self.times[tf], forming.time)  # bars that opened before the forming one are closed
        closed = self.bars[tf][max(0, k - (count - 1)):k]
        return Series(closed + [forming])

    def tick(self) -> TickSnapshot:
        bar = self.m1[self.i]
        ask = round(bar.open + self.spread_points() * self.spec.point, self.spec.digits)
        return TickSnapshot(bar.time, bar.time * 1000, bar.open, ask)

    def symbol_spec(self) -> SymbolSpec:
        return self.spec

    def account(self):
        return self.broker.account()

    def terminal(self):
        return self.broker.terminal()

    def positions(self):
        return self.broker.positions()

    def orders(self):
        return self.broker.orders()

    def deals_between(self, server_from: int, server_to: int):
        return self.broker.deals_between(server_from, server_to)

    def calc_profit(self, is_sell: bool, volume: float, price_open: float, price_close: float):
        return self.broker.calc_profit(is_sell, volume, price_open, price_close)

    def calc_margin(self, is_sell: bool, volume: float, price: float):
        return self.broker.calc_margin(is_sell, volume, price)

    def send_market_order(self, request):
        return self.broker.send_market_order(request)
