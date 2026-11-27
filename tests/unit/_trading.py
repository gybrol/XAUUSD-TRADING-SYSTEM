"""Helpers for Phase 4 tests: a READY bearish M5 setup with a paper broker."""

from __future__ import annotations

from _scenario import T0, Scenario, run_bearish_m5_setup

from xauusd_bot.config.trading_parameters import M36Parameters
from xauusd_bot.core.models import (AccountSnapshot, LevelSource, LiquidityLevel, SymbolSpec, TerminalSnapshot,
                                    TickSnapshot, Timeframe)
from xauusd_bot.database.repository import Repository
from xauusd_bot.execution.executor import Executor
from xauusd_bot.execution.modes import TradingMode
from xauusd_bot.execution.paper import PaperBroker
from xauusd_bot.risk.preview import RiskInputs

M5 = Timeframe.M5
MAGIC = 9261109


def levels():
    return [LiquidityLevel("PDH", 101.0, T0 - 86400, LevelSource.PREVIOUS_DAY, True),
            LiquidityLevel("PDL", 89.0, T0 - 86400, LevelSource.PREVIOUS_DAY, False)]


def spec(**kw) -> SymbolSpec:
    base = dict(name="XAUUSDm", digits=3, point=0.001, volume_min=0.01, volume_max=200.0, volume_step=0.01,
                trade_stops_level=0, trade_freeze_level=0, trade_contract_size=100.0, trade_tick_value=0.1,
                trade_tick_size=0.001, trade_mode=4, trade_mode_text="FULL", filling_mode=1, currency_profit="USD",
                currency_margin="USD")
    return SymbolSpec(**(base | kw))


def account(demo: bool = True, equity: float = 10_000.0, balance: float = 10_000.0, margin_free: float = 10_000.0,
            allowed: bool = True) -> AccountSnapshot:
    return AccountSnapshot(1, "Exness-MT5Trial", "Exness", "t", "USD", 100, balance, equity, 0.0, margin_free, 0.0,
                           0 if demo else 2, "DEMO" if demo else "REAL", allowed, allowed)


def terminal(allowed: bool = True) -> TerminalSnapshot:
    return TerminalSnapshot(True, allowed, "Exness", "MetaTrader 5", 4755, "C:/MT5")


class Market:
    """A READY bearish M5 setup plus a paper broker and everything a cycle needs."""

    def __init__(self, params: M36Parameters | None = None, bid: float = 97.9, spread_points: int = 20):
        self.params = params or M36Parameters()
        self.sc = Scenario(params=self.params, levels=levels())
        run_bearish_m5_setup(self.sc)
        self.now = self.sc.closed[M5][-1].time + 300 + 30
        self.tick = TickSnapshot(self.now, self.now * 1000, bid, round(bid + spread_points * 0.001, 3))
        self.broker = PaperBroker("XAUUSDm", lambda: self.tick)
        self.spec = spec()
        self.account = account()
        self.terminal = terminal()
        self.deals = []
        self.repo = Repository(":memory:")

    @property
    def strategy(self):
        return self.sc.strategy

    def inputs(self, **kw) -> RiskInputs:
        args = dict(params=self.params, symbol="XAUUSDm", tick=self.tick, spec=self.spec, account=self.account,
                    positions=self.broker.positions(), orders=self.broker.orders(), deals_today=self.deals,
                    levels=self.sc.levels, calc_profit=self.broker.calc_profit, calc_margin=self.broker.calc_margin)
        return RiskInputs(**(args | kw))

    def step(self, **kw) -> None:
        m = self.sc.market()
        self.strategy.step(m, self.sc.levels, {tf: True for tf in self.sc.closed}, self.now, self.inputs(**kw))

    def executor(self, mode: TradingMode, clock=None, **kw) -> Executor:
        events = self.sc.events
        return Executor(self.params, mode, self.repo, self.broker, "XAUUSDm", clock=clock or (lambda: 1000.0),
                        sink=lambda c, e, m, d: events.append((c, e, m)), **kw)

    def run(self, ex: Executor) -> None:
        self.step()
        ex.run(self.strategy, self.account, self.terminal, self.spec, self.now)
