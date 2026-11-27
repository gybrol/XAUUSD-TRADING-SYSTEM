"""Synthetic market data for demos and tests.

Lets you open the dashboards without an MT5 terminal (for example on a Mac or
before the VPS is ready). Every snapshot built from it is labelled
``data_source = "SYNTHETIC"`` and the dashboards show a warning banner.
The data is a seeded random walk: it has no relation to real XAUUSD prices.
"""

from __future__ import annotations

import random
from datetime import datetime, timezone

from ..core.models import AccountSnapshot, Candle, SymbolSpec, TerminalSnapshot, TickSnapshot, Timeframe
from ..core.series import Series
from ..execution.paper import PaperBroker


def _is_weekend(ts: int) -> bool:
    return datetime.fromtimestamp(ts, tz=timezone.utc).weekday() >= 5


def _bucket(ts: int, tf: Timeframe) -> int:
    if tf is Timeframe.MN1:
        d = datetime.fromtimestamp(ts, tz=timezone.utc)
        return int(datetime(d.year, d.month, 1, tzinfo=timezone.utc).timestamp())
    if tf is Timeframe.W1:
        # MT5 weekly bars open on Sunday 00:00 server time.
        day = ts - ts % 86400
        dow_sun0 = (datetime.fromtimestamp(day, tz=timezone.utc).weekday() + 1) % 7
        return day - dow_sun0 * 86400
    return ts - ts % tf.seconds


def aggregate(bars: list[Candle], tf: Timeframe) -> list[Candle]:
    out: list[Candle] = []
    for c in bars:
        b = _bucket(c.time, tf)
        if out and out[-1].time == b:
            p = out[-1]
            out[-1] = Candle(b, p.open, max(p.high, c.high), min(p.low, c.low), c.close, p.tick_volume + c.tick_volume)
        else:
            out.append(Candle(b, c.open, c.high, c.low, c.close, c.tick_volume))
    return out


class SyntheticProvider:
    source_name = "SYNTHETIC"

    def __init__(
        self,
        symbol: str = "XAUUSDm",
        end_time: int | None = None,
        m1_days: int = 12,
        history_days: int = 730,
        seed: int = 7,
        start_price: float = 2650.0,
        digits: int = 3,
        paper_trading: bool = False,
        spread_points: int = 160,
    ):
        """``paper_trading`` reports a demo account with trading permitted, so the execution
        pipeline can run against the in-memory paper broker. Default off: monitoring only."""
        self.paper_trading = paper_trading
        self.spread = spread_points
        self.symbol = symbol
        self.digits = digits
        self.point = 10.0**-digits
        now = int(datetime.now(tz=timezone.utc).timestamp()) if end_time is None else end_time
        self.end_time = now - now % 60
        rng = random.Random(seed)
        price = start_price

        # Older history as D1 bars (weekdays), then M1 for the most recent days.
        m1_start = self.end_time - m1_days * 86400
        m1_start -= m1_start % 86400
        daily: list[Candle] = []
        t = m1_start - history_days * 86400
        while t < m1_start:
            if not _is_weekend(t):
                o = price
                c = max(100.0, o + rng.gauss(0, 18))
                h = max(o, c) + abs(rng.gauss(0, 8))
                l_ = min(o, c) - abs(rng.gauss(0, 8))
                daily.append(Candle(t, round(o, digits), round(h, digits), round(l_, digits), round(c, digits), 1000))
                price = c
            t += 86400

        m1: list[Candle] = []
        t = m1_start
        while t <= self.end_time:
            if not _is_weekend(t):
                o = price
                c = max(100.0, o + rng.gauss(0, 0.45))
                h = max(o, c) + abs(rng.gauss(0, 0.25))
                l_ = min(o, c) - abs(rng.gauss(0, 0.25))
                m1.append(Candle(t, round(o, digits), round(h, digits), round(l_, digits), round(c, digits), 60))
                price = c
            t += 60

        self._bars: dict[Timeframe, list[Candle]] = {Timeframe.M1: m1}
        for tf in (Timeframe.M5, Timeframe.M15, Timeframe.M30, Timeframe.H1, Timeframe.H4):
            self._bars[tf] = aggregate(m1, tf)
        d1 = daily + aggregate(m1, Timeframe.D1)
        self._bars[Timeframe.D1] = d1
        self._bars[Timeframe.W1] = aggregate(d1, Timeframe.W1)
        self._bars[Timeframe.MN1] = aggregate(d1, Timeframe.MN1)
        self._last = m1[-1]
        self.paper = PaperBroker(symbol, self.tick, contract_size=100.0, leverage=100, balance=10_000.0)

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
        return Series(self._bars[tf][-count:])

    def tick(self) -> TickSnapshot | None:
        bid = self._last.close
        ask = round(bid + self.spread * self.point, self.digits)
        t = self._last.time + 59
        return TickSnapshot(t, t * 1000, bid, ask)

    def symbol_spec(self) -> SymbolSpec | None:
        return SymbolSpec(
            name=self.symbol,
            digits=self.digits,
            point=self.point,
            volume_min=0.01,
            volume_max=200.0,
            volume_step=0.01,
            trade_stops_level=0,
            trade_freeze_level=0,
            trade_contract_size=100.0,
            trade_tick_value=0.1,
            trade_tick_size=self.point,
            trade_mode=4,
            trade_mode_text="FULL",
            filling_mode=2,
            currency_profit="USD",
            currency_margin="USD",
            description="SYNTHETIC DATA - not a real market",
        )

    def account(self) -> AccountSnapshot | None:
        return AccountSnapshot(
            login=0,
            server="SYNTHETIC",
            company="SYNTHETIC",
            name="Synthetic demo",
            currency="USD",
            leverage=100,
            balance=10000.0,
            equity=10000.0,
            margin=0.0,
            margin_free=10000.0,
            profit=0.0,
            trade_mode=0,
            trade_mode_text="DEMO",
            trade_allowed=self.paper_trading,
            trade_expert=self.paper_trading,
        )

    def terminal(self) -> TerminalSnapshot | None:
        return TerminalSnapshot(True, self.paper_trading, "SYNTHETIC", "Synthetic provider", 0, "")

    # Broker state and paper execution ------------------------------------
    def positions(self):
        return self.paper.positions()

    def orders(self):
        return self.paper.orders()

    def deals_between(self, server_from: int, server_to: int):
        return self.paper.deals_between(server_from, server_to)

    def calc_profit(self, is_sell: bool, volume: float, price_open: float, price_close: float):
        return self.paper.calc_profit(is_sell, volume, price_open, price_close)

    def calc_margin(self, is_sell: bool, volume: float, price: float):
        return self.paper.calc_margin(is_sell, volume, price)

    def send_market_order(self, request):
        return self.paper.send_market_order(request)
