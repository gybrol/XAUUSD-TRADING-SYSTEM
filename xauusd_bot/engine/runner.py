"""Engine: the single process that talks to MT5 and the only one that can send orders.

Cycle (every ``timer_seconds``, as M36.1 OnTimer lines 368-385):
  1. Ensure the MT5 connection (reconnect with backoff).
  2. Scan all nine timeframes (ScanAllTimeframes).
  3. Rebuild the liquidity map when 5 s of server time have passed (line 372).
  4. Read broker state: positions, pending orders, today's deals, account.
  5. Strategy: sweeps, analysis, setup lifecycle, risk previews, quality selection.
  6. ExecuteSelectedCandidate, in the configured trading mode (execution/executor.py).
  7. GetExternalSymbolExposure + AuditExposureChanges.
  8. Publish one snapshot to SQLite for the API and both dashboards.

All timeframes are fetched once per cycle into a MarketView, so every step of a
cycle sees the same bars. Order sending itself lives only in
``mt5_connector/order_execution.py`` (MT5) and ``execution/paper.py`` (synthetic).
"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any

from .. import PHASE, REFERENCE_EA, __version__
from ..audit.event_logger import EventLogger
from ..audit.performance import closed_trades, performance, breakdown, trade_context
from ..config.defect_fixes import NONE, DefectFixes
from ..config.trading_parameters import M36Parameters, changed_from_defaults
from ..core.clock import ServerOffset, format_server, measure_server_offset, server_day_start
from ..core.models import LiquidityLevel, SymbolSpec, TickSnapshot, Timeframe
from ..database.repository import Repository, utc_now_iso
from ..execution.executor import Executor
from ..execution.modes import TradingMode
from ..risk.exposure import (ExposureAuditor, external_symbol_exposure, manual_exposure_breakdown,
                             other_ea_exposure, our_open_exposure)
from ..risk.preview import RiskInputs
from ..market.provider import MarketDataProvider
from ..market.scanner import TimeframeScanner
from ..strategy.engine import M36Strategy
from ..strategy.liquidity import build_liquidity_map, diff_levels
from ..strategy.market_view import MarketView, load_count

log = logging.getLogger(__name__)

LEVEL_REBUILD_SECONDS = 5  # line 372
CHART_TIMEFRAMES = (Timeframe.M1, Timeframe.M5, Timeframe.M15, Timeframe.M30, Timeframe.H1, Timeframe.H4)
CHART_BARS = 300
HISTORY_DAYS = 30
HISTORY_REFRESH_SECONDS = 60


class Engine:
    def __init__(
        self,
        params: M36Parameters,
        provider: MarketDataProvider,
        repo: Repository,
        parameters_source: str = "m36_1_parity",
        data_dir: Path = Path("data"),
        mode: TradingMode = TradingMode.SIGNAL_ONLY,
        approval_timeout_seconds: int = 60,
        allow_setup_reentry: bool = False,
        light: bool = False,
        fixes: DefectFixes = NONE,
        app_controls: bool = False,
    ):
        """``light=True`` (backtests): same trading pipeline, but no snapshot, chart, performance
        or candle-validation work, which only feed the dashboards."""
        self.params = params
        self.fixes = fixes
        self.provider = provider
        self.repo = repo
        self.events = EventLogger(repo, params.print_events)
        self.light = light
        self.scanner = TimeframeScanner(params, validate=not light)
        self.parameters_source = parameters_source
        self.levels: list[LiquidityLevel] = []
        self.last_level_build = 0
        self.snapshot_id = 0
        self.offset: ServerOffset | None = None
        self._last_tick_msc = 0
        self._was_connected: bool | None = None
        self._last_validation: dict[str, list[str]] = {}
        self._started = False
        self.data_dir = data_dir
        self.strategy: M36Strategy | None = None
        self.market: MarketView | None = None
        self.mode = mode
        self.executor = Executor(params, mode, repo, provider, provider.symbol, approval_timeout_seconds,
                                 sink=self._execution_sink, allow_setup_reentry=allow_setup_reentry,
                                 app_controls=app_controls)
        self.exposure_auditor = ExposureAuditor()
        self._account = None
        self._terminal = None
        self._guard_reason = "DAILY GUARD OK"
        self._performance: dict[str, Any] | None = None
        self._history_read_at = -HISTORY_REFRESH_SECONDS
        self._last_result_seen = None

    # ------------------------------------------------------------------
    def start(self) -> None:
        self.executor.refresh_app_controls()
        changed = changed_from_defaults(self.params)
        self.events.event(
            "SYSTEM", "ENGINE_START",
            f"XAUUSD bot {__version__} ({PHASE}) mirroring EA {REFERENCE_EA}; data source {self.provider.source_name}; "
            f"symbol {self.provider.symbol}. Trading mode {self.executor.mode.value}; InpEnableAutoTrading="
            f"{self.params.enable_auto_trading}; demo accounts only.",
        )
        if changed:
            self.events.event(
                "CONFIG", "PARAMETERS_CHANGED_FROM_M36_1",
                f"{len(changed)} parameter(s) differ from M36.1 defaults",
                {k: {"m36_1": a, "current": b} for k, (a, b) in changed.items()},
                level=logging.WARNING,
            )
        else:
            self.events.event("CONFIG", "PARAMETERS_M36_1_PARITY", "All 42 parameters equal the M36.1 defaults")
        if self.fixes.enabled():
            self.events.event("CONFIG", "DEFECT_FIXES_ON",
                              f"M36.1 defect fixes switched on: {', '.join(self.fixes.enabled())}",
                              self.fixes.model_dump(), level=logging.WARNING)
        self._started = True

    def _connection_ok(self) -> bool:
        ok = self.provider.is_connected() or self.provider.connect()
        if ok != self._was_connected:
            if ok:
                self.events.event("CONNECTION", "CONNECTED", f"Connected; symbol {self.provider.symbol} selected")
            else:
                self.events.event(
                    "CONNECTION", "DISCONNECTED", self.provider.last_error() or "not connected", level=logging.WARNING
                )
            self._was_connected = ok
        return ok

    def cycle(self, utc_now: float | None = None) -> dict[str, Any]:
        if not self._started:
            self.start()
        connected = self._connection_ok()
        snapshot = self._light_snapshot() if self.light else self._base_snapshot(connected)
        if not connected:
            self._publish(snapshot)
            return snapshot

        # 2. nine-timeframe scan, from one consistent fetch per timeframe
        market = MarketView.load(self.provider.rates, load_count(self.params))
        self.market = market
        new_bars = self.scanner.scan_all(market.rates)
        for tf, t in new_bars:
            # M36.1 line 424 wording
            self.events.event("DATA", "NEW_CLOSED_BAR", f"New {tf.value} closed candle at {format_server(t)[:16]}",
                              server_time=t)
        self._log_validation_changes()

        tick = self.provider.tick()
        spec = self.provider.symbol_spec()
        tick_is_new = bool(tick and tick.time_msc != self._last_tick_msc)
        if tick:
            self._last_tick_msc = tick.time_msc
        self.offset = measure_server_offset(tick.time if tick else None, tick_is_new, utc_now, self.offset)

        # TimeCurrent() equivalent: last tick time, else the newest M1 forming bar.
        server_now = tick.time if tick else self.scanner.status[Timeframe.M1].forming_bar

        # 3. liquidity map (OnInit builds immediately; then every 5 s of server time)
        if spec and (self.last_level_build == 0 or server_now - self.last_level_build >= LEVEL_REBUILD_SECONDS):
            self._rebuild_levels(market, server_now, spec)

        # 4. broker state, read once for the risk previews (None = unreadable: previews fail closed)
        risk_inputs = self._risk_inputs(tick, spec, server_now)

        # 5-6. strategy core, risk previews, selection, then execution
        if spec:
            if self.strategy is None:
                self.strategy = M36Strategy(
                    self.params, self.provider.symbol, spec.point, spec.digits, self._strategy_sink,
                    self.data_dir / f"XLS_M36_{self.provider.symbol}_lifecycle.csv", self.fixes,
                )
            self.strategy.step(market, self.levels,
                               {tf: st.ready for tf, st in self.scanner.status.items()}, server_now, risk_inputs)
            self.executor.run(self.strategy, self._account, self._terminal, spec, server_now)
        else:
            self.executor.process_commands()

        # 7. exposure audit, from a fresh read after any execution
        snapshot["exposure"] = self._exposure_part(server_now)
        if self.light:
            return snapshot
        snapshot["daily_guard"] = risk_inputs.daily_guard().to_dict() if risk_inputs else None
        if risk_inputs:
            self._audit_daily_guard(risk_inputs.daily_guard(), server_now)
        snapshot["performance"] = self._performance_part(server_now)

        snapshot.update(self._market_part(tick, spec, server_now))
        snapshot["trading"] = self.executor.status(self._account, self._terminal)
        if self.strategy is not None:
            snapshot["strategy"] = self.strategy.snapshot(market, tick)
        self._publish(snapshot)
        self.repo.save_chart(snapshot["snapshot_id"], {
            tf.value: [[c.time, c.open, c.high, c.low, c.close] for c in market.rates(tf, CHART_BARS).oldest_first()]
            for tf in CHART_TIMEFRAMES
        })
        return snapshot

    def _audit_daily_guard(self, guard, server_now: int) -> None:
        if guard.reason == self._guard_reason:
            return
        if guard.ok:
            self.events.event("RISK", "DAILY_GUARD_CLEARED", guard.reason, guard.to_dict(), server_time=server_now)
        else:
            self.events.event("RISK", "DAILY_GUARD_BLOCKED", guard.reason, guard.to_dict(), server_time=server_now,
                              level=logging.WARNING)
        self._guard_reason = guard.reason

    def _performance_part(self, server_now: int) -> dict[str, Any] | None:
        """Closed trades of this bot over 30 days, re-read once a minute (and after our own orders)."""
        if self.executor.last_result is not self._last_result_seen:  # an order was just sent
            self._last_result_seen = self.executor.last_result
            self._history_read_at = -HISTORY_REFRESH_SECONDS
        if server_now - self._history_read_at < HISTORY_REFRESH_SECONDS and self._performance is not None:
            return self._performance
        deals = self.provider.deals_between(server_now - HISTORY_DAYS * 86400, server_now + 86400)
        if deals is None:
            return self._performance
        trades = closed_trades(deals, self.provider.symbol, self.params.magic_number)
        perf = performance(trades, server_day_start(server_now))
        ctx = trade_context(self.repo.accepted_orders())
        self._performance = {"days": HISTORY_DAYS, "summary": perf.to_dict(), "breakdown": breakdown(trades, ctx),
                             "trades": [t.to_dict() | {k: ctx.get(t.position_id, {}).get(k) for k in
                                                       ("setup_id", "source")}
                                        for t in reversed(trades[-50:])]}
        self._history_read_at = server_now
        return self._performance

    def _risk_inputs(self, tick: TickSnapshot | None, spec: SymbolSpec | None, server_now: int) -> RiskInputs | None:
        positions, orders = self.provider.positions(), self.provider.orders()
        if positions is None or orders is None or self._account is None:
            return None
        # HistorySelect(day start, TimeCurrent()). The upper bound is widened by a day so a deal
        # stamped after the last tick is never missed (it can only make the guard stricter).
        day_start = server_day_start(server_now)
        deals = self.provider.deals_between(day_start, server_now + 86400)
        return RiskInputs(self.params, self.provider.symbol, tick, spec, self._account, positions, orders, deals,
                          self.levels, self.provider.calc_profit, self.provider.calc_margin)

    def _exposure_part(self, server_now: int) -> dict[str, Any] | None:
        positions, orders = self.provider.positions(), self.provider.orders()
        if positions is None or orders is None:
            return {"available": False}
        sym, magic = self.provider.symbol, self.params.magic_number
        ext = external_symbol_exposure(positions, orders, sym, magic)
        if self.strategy is not None:
            self.strategy.book.now = server_now
            self.exposure_auditor.audit(ext, self.strategy.book)
        other, other_details = other_ea_exposure(positions, orders, sym, magic)
        return {
            "available": True,
            "external": ext.to_dict(),
            "manual": manual_exposure_breakdown(positions, orders, sym).to_dict(),
            "other_ea": {"present": other, "details": other_details},
            "ours": our_open_exposure(positions, orders, sym, magic),
            "positions": [p.to_dict() for p in positions if p.symbol == sym],
            "orders": [o.to_dict() for o in orders if o.symbol == sym],
        }

    def _execution_sink(self, category: str, event: str, message: str, detail: Any) -> None:
        self.events.event(category, event, message, detail)

    def _strategy_sink(self, category: str, event: str, message: str, detail: Any) -> None:
        level = logging.INFO
        self.events.event(category, event, message, detail, server_time=self.strategy.book.now
                          if self.strategy else None, level=level)

    def _rebuild_levels(self, market: MarketView, server_now: int, spec: SymbolSpec) -> None:
        new = build_liquidity_map(self.params, market.rates, server_now, spec.point, spec.digits)
        added, removed = diff_levels(self.levels, new)
        if added or removed:
            self.events.event(
                "LIQUIDITY", "LIQUIDITY_MAP_CHANGED",
                f"{len(new)} levels; +{len(added)} / -{len(removed)}",
                {"added": [x.to_dict() for x in added], "removed": [x.to_dict() for x in removed]},
                server_time=server_now,
            )
        self.levels = new
        self.last_level_build = server_now

    def _log_validation_changes(self) -> None:
        for tf, st in self.scanner.status.items():
            issues = st.validation_issues
            if issues != self._last_validation.get(tf.value, []):
                if issues:
                    self.events.event("DATA", "CANDLE_VALIDATION", f"{tf.value}: " + "; ".join(issues), issues,
                                      level=logging.WARNING)
                elif tf.value in self._last_validation:
                    self.events.event("DATA", "CANDLE_VALIDATION_CLEARED", f"{tf.value}: no issues")
                self._last_validation[tf.value] = list(issues)

    # ------------------------------------------------------------------
    def _light_snapshot(self) -> dict[str, Any]:
        self.snapshot_id += 1
        self._account, self._terminal = self.provider.account(), self.provider.terminal()
        return {"snapshot_id": self.snapshot_id}

    def _base_snapshot(self, connected: bool) -> dict[str, Any]:
        self.snapshot_id += 1
        terminal = self.provider.terminal() if connected else None
        account = self.provider.account() if connected else None
        self._account, self._terminal = account, terminal
        return {
            "snapshot_id": self.snapshot_id,
            "created_utc": utc_now_iso(),
            "app_version": __version__,
            "reference_ea": REFERENCE_EA,
            "phase": PHASE,
            "data_source": self.provider.source_name,
            "trading": self.executor.status(account, terminal),
            "parameters": {
                "source": self.parameters_source,
                "changed_from_m36_1": {k: {"m36_1": a, "current": b} for k, (a, b) in
                                       changed_from_defaults(self.params).items()},
                "values": self.params.model_dump(),
                "defect_fixes_on": self.fixes.enabled(),
            },
            "connection": {
                "connected": connected,
                "error": "" if connected else self.provider.last_error(),
                "terminal": terminal.to_dict() if terminal else None,
            },
            "account": account.to_dict() if account else None,
            "symbol": self.provider.symbol,
            "scan_count": self.scanner.scan_count,
        }

    def _market_part(self, tick: TickSnapshot | None, spec: SymbolSpec | None, server_now: int) -> dict[str, Any]:
        tick_d = None
        if tick and spec:
            spread_pts = tick.spread_points(spec.point)
            tick_d = tick.to_dict() | {
                "spread_points": spread_pts,
                "spread_price": round(tick.ask - tick.bid, spec.digits),
                "time_text": format_server(tick.time),
                "max_spread_points": self.params.max_spread_points,
                "spread_within_m36_limit": spread_pts <= self.params.max_spread_points,
            }
        return {
            "symbol_spec": spec.to_dict() if spec else None,
            "tick": tick_d,
            "server_time": server_now,
            "server_time_text": format_server(server_now),
            "server_offset": self.offset.to_dict() if self.offset else None,
            "timeframes": [
                st.to_dict() | {
                    "last_closed_bar_text": format_server(st.last_closed_bar),
                    "validation": self.scanner.validation[tf].to_dict() if tf in self.scanner.validation else None,
                }
                for tf, st in self.scanner.status.items()
            ],
            "liquidity": {
                "built_at_server": self.last_level_build,
                "built_at_text": format_server(self.last_level_build),
                "count": len(self.levels),
                "levels": [lv.to_dict() | {"formed_text": format_server(lv.formed)} for lv in self.levels],
            },
        }

    def _publish(self, snapshot: dict[str, Any]) -> None:
        self.repo.save_snapshot(snapshot)

    # ------------------------------------------------------------------
    def run_forever(self, stop: threading.Event | None = None) -> None:
        stop = stop or threading.Event()
        self.start()
        try:
            while not stop.is_set():
                t0 = time.monotonic()
                try:
                    self.cycle()
                except Exception as exc:  # keep the service alive; log and continue
                    log.exception("engine cycle failed")
                    self.events.event("SYSTEM", "CYCLE_ERROR", f"{type(exc).__name__}: {exc}", level=logging.ERROR)
                stop.wait(max(0.0, self.params.timer_seconds - (time.monotonic() - t0)))
        finally:
            self.events.event("SYSTEM", "ENGINE_STOP", "Engine stopped")
            self.provider.shutdown()
