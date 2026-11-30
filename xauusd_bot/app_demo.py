"""``xauusd-bot app-demo``: try the phone / web app with no MT5, no broker and no account.

Generated prices (quiet sessions with a textbook liquidity-sweep setup every other day) are replayed
through the real engine, faster than real time, with the backtest's simulated broker filling orders in memory. The app server runs exactly as it does
with MT5, so every screen and button can be tried: scan, chart, manual trade, auto trading, stop.

Nothing here can reach a broker. The data source shows as SIMULATION in the app. Prices are not
real XAUUSD prices, and results say nothing about the strategy. A short spread (60 points) is used
so that simulated setups are not all blocked by M36.1's 100-point spread limit.
"""

from __future__ import annotations

import logging
import random
import tempfile
import threading
import time
from pathlib import Path

from .backtesting.replay import ReplayProvider
from .backtesting.runner import BacktestConfig
from .backtesting.simulator import SimBroker
from .config.trading_parameters import M36Parameters
from .core.models import Candle, Timeframe
from .database.repository import Repository
from .engine.runner import Engine
from .execution.modes import TradingMode
from .market.synthetic import aggregate

log = logging.getLogger(__name__)
DEMO_SPREAD_POINTS = 60
HOLD_SECONDS = 90  # Manual mode: how long the simulation waits for a tap on Trade or Skip


class DemoReplay(ReplayProvider):
    source_name = "SIMULATION"


DAY = 86400
# One M5 setup in M36.1's order (sweep, displacement, structure, FVG, away, rejection), as offsets
# from the level it sweeps: the same shape as the Phase 3/4 test scenario, so every step confirms.
PATTERN = [(-1.0, 0.5, -1.2, -0.4), (-0.5, -0.4, -2.5, -2.4), (-2.4, -2.3, -3.4, -3.2),
           (-3.2, -3.0, -4.0, -3.8), (-3.7, -3.1, -4.0, -3.5), (-3.0, -2.6, -3.2, -3.1)]


def _weekend(t: int) -> bool:
    return ((t // DAY) + 4) % 7 in (5, 6)  # 1970-01-01 was a Thursday


def demo_bars(seed: int, cycles: int = 12, anchor: float = 2650.0) -> tuple[dict[Timeframe, list[Candle]], list[int]]:
    """Generated M1 history: quiet days with small moves, and every other day a textbook sweep setup
    (alternately bearish at the previous day's high and bullish at its low), then the move to the
    opposite side. Returns the bars and the times of the setups (the replay slows down around them)."""
    rng = random.Random(seed)
    m1: list[Candle] = []
    setups: list[int] = []
    price = anchor

    def bar(t: int, o: float, c: float, wick: float = 0.04) -> None:
        h = max(o, c) + abs(rng.gauss(0, wick))
        l_ = min(o, c) - abs(rng.gauss(0, wick))
        m1.append(Candle(t, round(o, 3), round(h, 3), round(l_, 3), round(c, 3), 60))

    def quiet(t: int, until: int, centre: float) -> None:
        # Flat, like a dead session: no new swing points that could be swept by noise.
        nonlocal price
        price = round(centre, 3)
        while t < until:
            m1.append(Candle(t, price, round(price + 0.05, 3), round(price - 0.05, 3), price, 60))
            t += 60

    t = int(time.time()) // DAY * DAY - (cycles * 2 + 12) * DAY
    for _ in range(10):  # quiet history
        if not _weekend(t):
            quiet(t, t + DAY, anchor)
        t += DAY
    bearish = True
    for _ in range(cycles):
        while _weekend(t):
            t += DAY
        sign = 1.0 if bearish else -1.0
        level = round(price + sign * 1.0, 3)
        far = round(price - sign * 11.0, 3)
        # Day 1: sets the previous-day high/low the setup will use.
        quiet(t, t + 12 * 3600, price)
        m1.append(Candle(t + 12 * 3600, round(price, 3), round(max(price, level), 3), round(min(price, level), 3),
                         round(price, 3), 60))
        quiet(t + 12 * 3600 + 60, t + 14 * 3600, price)
        m1.append(Candle(t + 14 * 3600, round(price, 3), round(max(price, far), 3), round(min(price, far), 3),
                         round(price, 3), 60))
        quiet(t + 14 * 3600 + 60, t + DAY, price)
        t += DAY
        while _weekend(t):
            t += DAY
        # Day 2: the setup at 10:00, then the move towards the far level.
        start = t + 10 * 3600
        quiet(t, start, level - sign * 1.0)
        setups.append(start)
        # Offsets are mirrored for a bullish setup, so "h" is the extreme beyond the level either way.
        o, h, l_, c = (level + sign * x for x in PATTERN[0])
        # The sweep shows on M5 only (M1 bars that cross the level also close beyond it): M36.1 / D2.
        for k, (a, b) in enumerate([(o, h), (h, level + sign * 0.1), (level - sign * 0.1, l_), (l_, c), (c, c)]):
            m1.append(Candle(start + k * 60, round(a, 3), round(max(a, b), 3), round(min(a, b), 3), round(b, 3), 60))
        for j, (po, ph, pl, pc) in enumerate(PATTERN[1:], 1):
            o, h, l_, c = (level + sign * x for x in (po, ph, pl, pc))
            for k, (a, b) in enumerate([(o, h), (h, l_), (l_, c), (c, c), (c, c)]):
                m1.append(Candle(start + j * 300 + k * 60, round(a, 3), round(max(a, b), 3), round(min(a, b), 3),
                                 round(b, 3), 60))
        tt = start + len(PATTERN) * 300
        price = c
        target = far - sign * 0.5
        while (price - target) * sign > 0:
            nxt = price - sign * abs(rng.gauss(0.1, 0.03))
            bar(tt, price, nxt, 0.02)
            price = nxt
            tt += 60
        quiet(tt, t + DAY, price)
        t += DAY
        bearish = not bearish
    bars = {Timeframe.M1: m1}
    for tf in (Timeframe.M5, Timeframe.M15, Timeframe.M30, Timeframe.H1, Timeframe.H4, Timeframe.D1):
        bars[tf] = aggregate(m1, tf)
    bars[Timeframe.W1] = aggregate(bars[Timeframe.D1], Timeframe.W1)
    bars[Timeframe.MN1] = aggregate(bars[Timeframe.D1], Timeframe.MN1)
    return bars, setups


def build(repo: Repository, seed: int = 11, data_dir: Path | None = None
          ) -> tuple[Engine, DemoReplay, SimBroker, list[int]]:
    bars, setups = demo_bars(seed)
    cfg = BacktestConfig(spread_points=DEMO_SPREAD_POINTS)
    broker = SimBroker(cfg.symbol, cfg.spec(), cfg.balance, cfg.leverage)
    provider = DemoReplay(cfg.symbol, bars, cfg.spec(), broker, cfg.spread_points)
    provider.set_index(provider.index_at(bars[Timeframe.M1][0].time + 9 * DAY))
    # Simulation only: the M36.1 master switch is on so Manual and Auto can be tried. The mode itself
    # starts at SIGNAL_ONLY and is chosen in the app.
    params = M36Parameters(enable_auto_trading=True, print_events=False)
    engine = Engine(params, provider, repo, parameters_source="app-demo (simulation)",
                    data_dir=data_dir or Path(tempfile.mkdtemp()), mode=TradingMode.SIGNAL_ONLY, app_controls=True)
    return engine, provider, broker, setups


def step(engine: Engine, provider: DemoReplay, broker: SimBroker) -> bool:
    """One engine cycle, then the next M1 bar. False when the generated history has run out."""
    engine.cycle()
    if provider.i + 1 >= len(provider.m1):
        return False
    closed = provider.advance()
    broker.process_bar(closed, provider.spread_points() * provider.spec.point)
    return True


def run(repo: Repository, seconds_per_bar: float, stop: threading.Event, quiet_speedup: float = 20.0) -> None:
    """Replays at ``seconds_per_bar``, and ``quiet_speedup`` times faster when no setup is near."""
    engine, provider, broker, setups = build(repo)
    engine.start()
    while not stop.is_set():
        t0 = time.monotonic()
        if not step(engine, provider, broker):
            log.info("app-demo: end of generated history; starting again")
            engine, provider, broker, setups = build(repo, seed=int(time.time()) % 1000)
            engine.start()
        hold_until = time.monotonic() + HOLD_SECONDS
        # A READY trade waiting for your tap in Manual mode: the market pauses (the engine keeps
        # cycling on the same bar, as it does every second live) so there is time to decide.
        while not stop.is_set() and time.monotonic() < hold_until and _waiting_for_you(engine):
            stop.wait(1.0)
            engine.cycle()
        busy = any(-2 * 3600 <= provider.now - s <= 4 * 3600 for s in setups) or bool(broker.positions())
        wait = seconds_per_bar if busy else seconds_per_bar / quiet_speedup
        stop.wait(max(0.0, wait - (time.monotonic() - t0)))


def _waiting_for_you(engine: Engine) -> bool:
    pr = engine.executor.proposal
    return engine.executor.mode is TradingMode.MANUAL_APPROVAL and pr is not None and pr.approved_utc is None
