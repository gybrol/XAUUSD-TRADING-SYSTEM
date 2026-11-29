"""Backtest runner: replays history through the real engine in FULL_AUTO on a simulated broker.

Nothing in the strategy, risk engine or executor is re-implemented here. The only
differences from a live run are listed in ``KNOWN_DIFFERENCES`` and printed in every report.
"""

from __future__ import annotations

import logging
import tempfile
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..config.defect_fixes import NONE, DefectFixes
from ..config.trading_parameters import M36Parameters, changed_from_defaults
from ..core.models import Candle, SymbolSpec, Timeframe
from ..database.repository import Repository
from ..engine.runner import Engine
from ..execution.modes import TradingMode
from ..risk.preview import PASSED
from ..strategy.lifecycle import ENTRY_TIMEFRAMES, PHASE_REJECTION_CONFIRMED
from .replay import ReplayProvider
from .simulator import SimBroker

PHASE_ORDER_EXECUTED = "ORDER EXECUTED"  # set by the executor after an accepted order

KNOWN_DIFFERENCES = [
    "The replay runs one engine cycle per M1 bar (at each minute's open); M36.1 runs every second.",
    "Prices inside a minute are not known: SL and TP are checked on M1 high/low; if both are inside one bar the SL "
    "is assumed (pessimistic) and the trade is marked ambiguous.",
    "Spread is fixed or taken from each M1 bar's recorded spread; real spreads vary within the minute.",
    "Swap is not modelled. Commission and slippage are the values given on the command line.",
    "Broker profit and margin use the contract size and leverage given here, not the broker's own calculation.",
    "enable_auto_trading is switched on for the simulation only (it is how the EA's execution path is reached).",
]


@dataclass
class BacktestConfig:
    symbol: str = "XAUUSDm"
    balance: float = 10_000.0
    leverage: int = 200
    spread_points: int | None = None  # None = per-bar spread from the data
    commission_per_lot: float = 0.0
    slippage_points: int = 0
    allow_setup_reentry: bool = False
    digits: int = 3
    point: float = 0.001
    contract_size: float = 100.0
    volume_min: float = 0.01
    volume_max: float = 200.0
    volume_step: float = 0.01
    stops_level: int = 0

    def spec(self) -> SymbolSpec:
        return SymbolSpec(self.symbol, self.digits, self.point, self.volume_min, self.volume_max, self.volume_step,
                          self.stops_level, 0, self.contract_size, self.contract_size * self.point, self.point, 4,
                          "FULL", 3, "USD", "USD", "backtest")


@dataclass
class BacktestResult:
    start: int
    end: int
    steps: int
    seconds: float
    config: dict[str, Any]
    parameters_changed: dict[str, Any]
    broker: SimBroker
    equity: list[tuple[int, float]]
    setups: dict[str, dict[str, Any]]
    order_results: list[dict[str, Any]]
    lifecycle_events: Counter = field(default_factory=Counter)
    strategy_log: list[tuple[int, str, str]] = field(default_factory=list)  # (server time, category, message)
    trading: bool = True
    defect_fixes_on: list[str] = field(default_factory=list)


STRATEGY_LOG_CATEGORIES = ["SETUP", "SWEEP", "OBSERVATION", "LIFECYCLE"]


def run_backtest(params: M36Parameters, bars: dict[Timeframe, list[Candle]], start: int, end: int,
                 cfg: BacktestConfig | None = None, progress=None, trading: bool = True,
                 fixes: DefectFixes = NONE) -> BacktestResult:
    """``trading=False`` replays in SIGNAL_ONLY mode with the profile's own enable_auto_trading
    (for comparing signals with an M36.1 Strategy Tester run that does not trade)."""
    cfg = cfg or BacktestConfig()
    # Only enable_auto_trading is ever changed, and only for a trading replay. (Console output is
    # quietened through the log level, not print_events, so the parameters stay M36.1's own.)
    sim_params = params.model_copy(update={"enable_auto_trading": True}) if trading else params
    broker = SimBroker(cfg.symbol, cfg.spec(), cfg.balance, cfg.leverage, cfg.commission_per_lot,
                       cfg.slippage_points)
    provider = ReplayProvider(cfg.symbol, bars, cfg.spec(), broker, cfg.spread_points)
    repo = Repository(":memory:")
    lifecycle: Counter = Counter()
    engine = Engine(sim_params, provider, repo, parameters_source="backtest", data_dir=Path(tempfile.mkdtemp()),
                    mode=TradingMode.FULL_AUTO if trading else TradingMode.SIGNAL_ONLY,
                    allow_setup_reentry=cfg.allow_setup_reentry, light=True, fixes=fixes)
    log_level = logging.getLogger("xauusd_bot").level
    logging.getLogger("xauusd_bot").setLevel(logging.WARNING)

    first = provider.index_at(start)
    last = provider.index_at(end)
    if first < 1 or first >= last:
        raise ValueError("no M1 bars inside the test period, or no history before it")
    provider.set_index(first)
    setups: dict[str, dict[str, Any]] = {}
    equity: list[tuple[int, float]] = []
    t0 = time.monotonic()
    steps = 0
    try:
        while True:
            engine.cycle()
            steps += 1
            _track_setups(engine, setups, provider.now)
            if steps % 60 == 1:
                equity.append((provider.now, broker.account().equity))
            if progress and steps % 5000 == 0:
                progress(steps, last - first)
            if provider.i + 1 >= last:
                break
            closed = provider.advance()
            spread_price = provider.spread_points() * cfg.point
            broker.process_bar(closed, spread_price)
    finally:
        logging.getLogger("xauusd_bot").setLevel(log_level)
    broker.close_all(provider.now)
    equity.append((provider.now, broker.account().equity))
    rows = repo.all_events(STRATEGY_LOG_CATEGORIES)
    log = [(e["server_time"] or 0, e["category"], e["message"]) for e in rows]
    lifecycle.update(e["event"] for e in rows if e["category"] == "LIFECYCLE")
    orders = repo.recent_orders(100_000)
    for o in orders:
        if o["status"] == "ACCEPTED" and o["setup_id"] in setups:
            setups[o["setup_id"]]["outcome"] = "TRADED"
    return BacktestResult(
        start=start, end=end, steps=steps, seconds=round(time.monotonic() - t0, 1),
        config=cfg.__dict__ | {"spread": "per-bar from data" if cfg.spread_points is None else cfg.spread_points},
        parameters_changed={k: {"m36_1": a, "used": b} for k, (a, b) in changed_from_defaults(params).items()},
        broker=broker, equity=equity, setups=setups, order_results=orders,
        lifecycle_events=lifecycle, strategy_log=log, trading=trading, defect_fixes_on=fixes.enabled(),
    )


def _track_setups(engine: Engine, setups: dict[str, dict[str, Any]], now: int) -> None:
    """Remember every fully confirmed setup and the last risk-engine reason it got."""
    st = engine.strategy
    if st is None:
        return
    for tf in ENTRY_TIMEFRAMES:
        a = st.analysis[tf]
        if not a.candidate_id:
            continue
        rec = setups.get(a.candidate_id)
        executed_now = rec is None and a.setup_phase == PHASE_ORDER_EXECUTED  # confirmed and sent in one cycle
        if (a.candidate_active and a.setup_phase == PHASE_REJECTION_CONFIRMED) or executed_now:
            rp = st.risk[tf]
            sb = st.selection.scores.get(tf)
            score = sb.final if sb else 0
            reason = rp.reason
            if reason == PASSED and st.selection.ready != tf:
                # Risk checks passed but the quality engine did not make it READY: say why.
                why = sb.zero_reason if sb and sb.zero_reason else st.selection.reason
                reason = f"RISK PASSED, NOT READY: {why} (quality {score}/100)"
            if rec is None:
                rec = setups[a.candidate_id] = {"setup_id": a.candidate_id, "timeframe": tf.value,
                                                "direction": "SELL" if a.candidate_bearish else "BUY",
                                                "confirmed_at": now, "outcome": "", "last_reason": "",
                                                "best_score": 0, "reasons": Counter()}
            rec["last_reason"] = reason
            rec["reasons"][reason] += 1
            rec["best_score"] = max(rec["best_score"], score)
