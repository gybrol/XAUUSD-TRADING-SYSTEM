"""Execution: port of ExecuteSelectedCandidate (M36.1 lines 1937-2033) with the three modes.

Gate order for sending, as the EA:
  InpEnableAutoTrading -> demo-only -> terminal/EA/account permission -> our existing exposure
  -> 30 s retry pause after a broker rejection -> candidate still active, score >= 70,
  preview valid -> manual exposure re-check -> other-EA exposure re-check -> send.

Added safety layers (not in M36.1, documented in the README):
  * mode: SIGNAL_ONLY (default) never sends; MANUAL_APPROVAL sends only an approved setup;
  * pause switch on the dashboards blocks new orders;
  * this build refuses any non-DEMO account, even if ``demo_account_only`` is set to false;
  * idempotency: at most one order per setup ID (orders table written before sending), unless
    ``allow_setup_reentry`` is on, which restores the EA's re-entry after the first trade has closed;
  * EXECUTION_BLOCKED is recorded once per setup and reason, not every second.

Positions are never modified or closed: M36.1 has no trade management, and neither has this.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Any, Protocol

from ..config.trading_parameters import M36Parameters
from ..core.models import AccountSnapshot, OrderInfo, PositionInfo, SymbolSpec, TerminalSnapshot
from ..database.repository import DuplicateOrderError, Repository
from ..risk.exposure import manual_exposure_allows_direction, other_ea_exposure, our_open_exposure
from .modes import TradingMode
from .orders import OrderRequest, OrderResult, filling_by_symbol
from . import app_control
from .stop_control import STOP_REASON, is_stopped, resume_trading, stop_all_trading, stop_info

log = logging.getLogger(__name__)

RETRY_PAUSE_SECONDS = 30  # line 1969


class TradingBroker(Protocol):
    def positions(self) -> list[PositionInfo] | None: ...

    def orders(self) -> list[OrderInfo] | None: ...

    def send_market_order(self, request: OrderRequest) -> OrderResult: ...


@dataclass(slots=True)
class Proposal:
    """A READY setup waiting for a person's decision (MANUAL_APPROVAL mode)."""

    setup_id: str
    timeframe: str
    side: str
    volume: float
    entry: float
    stop_loss: float
    take_profit: float
    reward_risk: float
    risk_money: float
    quality: int
    created_utc: float
    approved_utc: float | None = None
    approval_command: int | None = None

    def same_trade(self, volume: float, stop_loss: float, take_profit: float) -> bool:
        return (abs(self.volume - volume) < 1e-9 and abs(self.stop_loss - stop_loss) < 1e-9
                and abs(self.take_profit - take_profit) < 1e-9)

    def to_dict(self) -> dict:
        return asdict(self)


class Executor:
    def __init__(self, params: M36Parameters, mode: TradingMode, repo: Repository, broker: TradingBroker,
                 symbol: str, approval_timeout_seconds: int = 60, clock: Callable[[], float] = time.time,
                 sink: Callable[[str, str, str, Any], None] | None = None, allow_setup_reentry: bool = False,
                 app_controls: bool = False):
        """``app_controls=True``: the trading mode and confidence threshold set from the phone / web app
        (execution/app_control.py) apply. They can change the mode, and only raise the quality bar."""
        self.p = params
        self.mode = mode
        self.app_controls = app_controls
        self.repo = repo
        self.broker = broker
        self.symbol = symbol
        self.approval_timeout = approval_timeout_seconds
        self.clock = clock
        self.sink = sink
        self.allow_setup_reentry = allow_setup_reentry
        self.proposal: Proposal | None = None
        self.rejected_setups: set[str] = set()
        self.last_rejected_setup = ""
        self.last_rejected_attempt = 0
        self._blocked_logged: set[tuple[str, str]] = set()
        self._signalled: set[str] = set()
        self.last_result: dict | None = None

    # ------------------------------------------------------------------
    def refresh_app_controls(self) -> None:
        """Pick up a mode chosen in the app. Leaving MANUAL_APPROVAL drops any waiting approval."""
        if not self.app_controls:
            return
        new = app_control.mode_override(self.repo)
        if new is not None and new is not self.mode:
            if self.mode is TradingMode.MANUAL_APPROVAL:
                self._drop_proposal(f"mode changed to {new.value}")
                self.proposal = None
            self.mode = new

    @property
    def min_confidence(self) -> int:
        """Quality needed before MANUAL_APPROVAL proposes or FULL_AUTO sends (never below M36.1's 70)."""
        if not self.app_controls:
            return self.p.minimum_quality_score
        return app_control.confidence(self.repo, self.p.minimum_quality_score)

    @property
    def paused(self) -> bool:
        """True while the emergency STOP ALL TRADING latch is set (execution/stop_control.py)."""
        return is_stopped(self.repo)

    def _event(self, event: str, message: str, detail: Any = None) -> None:
        if self.sink:
            self.sink("EXECUTION", event, message, detail)

    def blockers(self, account: AccountSnapshot | None, terminal: TerminalSnapshot | None) -> list[str]:
        """Everything that currently prevents any order from being sent, for the dashboards."""
        out = []
        if self.mode is TradingMode.SIGNAL_ONLY:
            out.append("Mode SIGNAL_ONLY: signals only, orders are never sent")
        if not self.p.enable_auto_trading:
            out.append("InpEnableAutoTrading is false in the strategy profile")
        if self.paused:
            out.append(STOP_REASON)
        if account is None or not account.is_demo:
            out.append("Account is not DEMO: this build refuses live accounts")
        if not (terminal and terminal.trade_allowed and account and account.trade_expert and account.trade_allowed):
            out.append("Terminal, EA or account trading permission is disabled")
        return out

    # ------------------------------------------------------------------
    def process_commands(self) -> None:
        self.refresh_app_controls()
        for cmd in self.repo.pending_commands():
            kind, setup_id, payload = cmd["kind"], cmd["setup_id"], cmd["payload"]
            if kind == "PAUSE":  # STOP ALL TRADING (the API has normally set the latch already)
                stop_all_trading(self.repo, "dashboard", (payload or {}).get("reason", ""))
                self._drop_proposal("STOP ALL TRADING")
                self._done(cmd, "DONE", "STOP ALL TRADING: no new orders will be sent until trading is resumed")
            elif kind == "RESUME":
                ok, message = resume_trading(self.repo, "dashboard", (payload or {}).get("confirm"))
                self._done(cmd, "DONE" if ok else "REFUSED", message)
            elif kind == "REJECT":
                if setup_id:
                    self.rejected_setups.add(setup_id)
                if self.proposal and self.proposal.setup_id == setup_id:
                    self.proposal = None
                self._done(cmd, "DONE", f"Setup {setup_id} rejected; it will not be proposed again this session")
            elif kind == "APPROVE":
                self._approve(cmd, setup_id, payload)

    def _approve(self, cmd: dict, setup_id: str | None, payload: dict) -> None:
        if self.mode is not TradingMode.MANUAL_APPROVAL:
            self._done(cmd, "REFUSED", f"Approvals are only used in MANUAL_APPROVAL mode (mode is {self.mode.value})")
            return
        pr = self.proposal
        if pr is None or pr.setup_id != setup_id:
            self._done(cmd, "STALE", f"Setup {setup_id} is not the setup waiting for approval")
            return
        try:
            volume, sl, tp = float(payload["volume"]), float(payload["stop_loss"]), float(payload["take_profit"])
        except (KeyError, TypeError, ValueError):
            self._done(cmd, "REFUSED", "Approval must carry the volume, stop loss and take profit that were shown")
            return
        if not pr.same_trade(volume, sl, tp):
            self._done(cmd, "STALE", "The risk preview changed after it was shown; review it again")
            return
        pr.approved_utc = self.clock()
        pr.approval_command = cmd["id"]
        self._done(cmd, "DONE", f"Setup {setup_id} approved; valid for {self.approval_timeout} s")

    def _done(self, cmd: dict, status: str, result: str) -> None:
        self.repo.complete_command(cmd["id"], status, result)
        self._event(f"COMMAND_{cmd['kind']}_{status}", result, {"command_id": cmd["id"], "setup_id": cmd["setup_id"]})

    # ------------------------------------------------------------------
    def run(self, strategy, account: AccountSnapshot | None, terminal: TerminalSnapshot | None,
            spec: SymbolSpec | None, server_now: int) -> None:
        """Called once per cycle after SelectBestQualityTimeframe."""
        self.process_commands()
        sel = strategy.selection
        if sel.ready is None:
            self._drop_proposal("setup is no longer READY")
            return
        tf = sel.ready
        a = strategy.analysis[tf]
        rp = strategy.risk[tf]
        score = sel.scores[tf].final
        setup_id = a.candidate_id
        side = "SELL" if a.candidate_bearish else "BUY"

        if setup_id not in self._signalled:  # every mode publishes the READY signal once
            self._signalled.add(setup_id)
            strategy.book.log_event(
                f"SETUP_ID={setup_id} | READY SIGNAL {side} | {tf.value} | quality {score}/100 | entry "
                f"{strategy.book.px(rp.entry)} SL {strategy.book.px(rp.stop_loss)} TP {strategy.book.px(rp.take_profit)}"
                f" | lots {rp.volume:.2f} | RR {rp.reward_risk:.2f} | mode {self.mode.value}")

        if self.mode is TradingMode.SIGNAL_ONLY:
            return
        if score < self.min_confidence:  # app confidence threshold; equals M36.1's 70 without the app
            self._drop_proposal(f"quality {score} is below the confidence threshold {self.min_confidence}")
            self._blocked(strategy, setup_id, f"Quality {score}/100 is below the app confidence threshold "
                                              f"{self.min_confidence}/100")
            return
        if self.mode is TradingMode.MANUAL_APPROVAL:
            if setup_id in self.rejected_setups:
                return
            pr = self.proposal
            if pr is None or pr.setup_id != setup_id or not pr.same_trade(rp.volume, rp.stop_loss, rp.take_profit):
                if pr is not None and pr.approved_utc is not None:
                    self._event("APPROVAL_CANCELLED", f"{pr.setup_id}: risk preview changed after approval")
                self.proposal = Proposal(setup_id, tf.value, side, rp.volume, rp.entry, rp.stop_loss, rp.take_profit,
                                         rp.reward_risk, rp.risk_money, score, self.clock())
                self._event("APPROVAL_REQUESTED", f"{setup_id}: {side} {rp.volume:.2f} lots waiting for approval",
                            self.proposal.to_dict())
                return
            if pr.approved_utc is None:
                return
            if self.clock() - pr.approved_utc > self.approval_timeout:
                pr.approved_utc = None
                self._event("APPROVAL_EXPIRED", f"{setup_id}: approval older than {self.approval_timeout} s")
                return
        self._execute(strategy, tf, a, rp, score, account, terminal, spec, server_now)

    def _drop_proposal(self, why: str) -> None:
        if self.proposal is not None:
            if self.proposal.approved_utc is not None:
                self._event("APPROVAL_CANCELLED", f"{self.proposal.setup_id}: {why}")
            self.proposal = None

    def _blocked(self, strategy, setup_id: str, reason: str) -> None:
        key = (setup_id, reason)
        if key in self._blocked_logged:
            return
        self._blocked_logged.add(key)
        strategy.book.record_lifecycle(setup_id, "EXECUTION_BLOCKED", reason)

    def _execute(self, strategy, tf, a, rp, score, account, terminal, spec, server_now) -> None:
        p = self.p
        setup_id = a.candidate_id
        if not p.enable_auto_trading:  # line 1939
            return
        if self.paused:
            self._drop_proposal("STOP ALL TRADING")
            self._blocked(strategy, setup_id, STOP_REASON)
            return
        if account is None or not account.is_demo:
            self._blocked(strategy, setup_id, "Demo-account-only safeguard is enabled" if p.demo_account_only
                          else "Live accounts are refused in this build until demo validation is complete")
            return
        if not (terminal and terminal.trade_allowed and account.trade_expert and account.trade_allowed):
            self._blocked(strategy, setup_id, "Terminal, EA or account trading permission is disabled")
            return
        positions, orders = self.broker.positions(), self.broker.orders()
        if positions is None or orders is None:
            self._blocked(strategy, setup_id, "Positions or orders could not be read - blocked")
            return
        if our_open_exposure(positions, orders, self.symbol, p.magic_number):
            self._blocked(strategy, setup_id, "This EA already has an open position or pending order on symbol")
            return
        if setup_id == self.last_rejected_setup and server_now - self.last_rejected_attempt < RETRY_PAUSE_SECONDS:
            return
        if not a.candidate_active or score < p.minimum_quality_score or not rp.valid:
            return
        ok, reason = manual_exposure_allows_direction(positions, orders, self.symbol, a.candidate_bearish,
                                                      p.block_on_manual_exposure)
        if not ok:
            rp.valid, rp.reason = False, reason
            return
        other, details = other_ea_exposure(positions, orders, self.symbol, p.magic_number)
        if other:
            rp.valid, rp.reason = False, "OTHER EA EXPOSURE - BLOCKED: " + details
            return
        if spec is None:
            self._blocked(strategy, setup_id, "Symbol specification unavailable - blocked")
            return

        sell = a.candidate_bearish
        request = OrderRequest(
            symbol=self.symbol, is_sell=sell, volume=rp.volume, stop_loss=rp.stop_loss, take_profit=rp.take_profit,
            deviation_points=p.max_deviation_points, magic=p.magic_number, comment=f"XLS M36 {tf.value}",
            filling=filling_by_symbol(spec.filling_mode), setup_id=setup_id,
        )
        earlier = self.repo.live_orders_for_setup(setup_id)
        if any(o["status"] == "SENDING" for o in earlier):
            self._blocked(strategy, setup_id, "An earlier order for this setup has an unknown outcome - check the terminal")
            return
        if earlier and not self.allow_setup_reentry:
            self._blocked(strategy, setup_id, "An order was already sent for this setup ID (idempotency guard)")
            return
        attempt = len(earlier) + 1
        try:
            order_id = self.repo.begin_order(setup_id, tf.value, "SELL" if sell else "BUY", rp.volume, rp.stop_loss,
                                             rp.take_profit, self.mode.value,
                                             request.to_dict() | {"planned_risk_money": rp.risk_money,
                                                                  "planned_reward_risk": rp.reward_risk,
                                                                  "planned_entry": rp.entry,
                                                                  "spread_points_at_send": rp.spread_points,
                                                                  "point": spec.point},
                                             server_now, attempt)
        except DuplicateOrderError:
            self._blocked(strategy, setup_id, "An order was already sent for this setup ID (idempotency guard)")
            return
        t_send = time.monotonic()
        try:
            result = self.broker.send_market_order(request)
        except Exception as exc:  # outcome unknown: keep the SENDING row so the setup is never resent
            log.exception("order send raised")
            self.repo.add_order_detail(order_id, send_ms=round((time.monotonic() - t_send) * 1000, 1))
            self.repo.finish_order(order_id, "SENDING", None, None, None, None,
                                   f"send raised {type(exc).__name__}: {exc}; outcome unknown, check the terminal")
            strategy.book.record_lifecycle(setup_id, "ORDER_OUTCOME_UNKNOWN", f"{type(exc).__name__}: {exc}")
            rp.valid, rp.reason = False, "ORDER OUTCOME UNKNOWN - CHECK TERMINAL"
            strategy.selection.ready = None
            return
        self.repo.add_order_detail(order_id, send_ms=round((time.monotonic() - t_send) * 1000, 1))
        self.last_result = result.to_dict() | {"setup_id": setup_id}
        side = "SELL" if sell else "BUY"
        if result.accepted:
            self.repo.finish_order(order_id, "ACCEPTED", result.retcode, result.deal, result.order, result.price,
                                   result.comment)
            strategy.book.record_lifecycle(setup_id, "ORDER_ACCEPTED",
                                           f"{side} {rp.volume:.2f} lots; ticket/deal={result.deal}; "
                                           f"retcode={result.retcode}")
            how = "AUTOMATIC" if self.mode is TradingMode.FULL_AUTO else "APPROVED"
            strategy.book.log_event(f"SETUP_ID={setup_id} | {how} {side} EXECUTED | {tf.value} | quality "
                                    f"{score}/100")
            a.candidate_active = False
            a.setup_phase = "ORDER EXECUTED"
            rp.valid, rp.reason = False, "ORDER EXECUTED"
            strategy.selection.ready = None
            self.proposal = None
        else:
            fail = f"retcode={result.retcode} | {result.comment}"
            self.repo.finish_order(order_id, "REJECTED", result.retcode, result.deal, result.order, result.price, fail)
            strategy.book.record_lifecycle(setup_id, "ORDER_REJECTED", fail)
            self.last_rejected_setup = setup_id
            self.last_rejected_attempt = server_now
            rp.valid, rp.reason = False, "BROKER REJECTED ORDER: " + fail
            strategy.book.log_event(f"SETUP_ID={setup_id} | ORDER REJECTED | {fail}")
            if self.proposal is not None:
                self.proposal.approved_utc = None  # a new approval is needed after a rejection

    # ------------------------------------------------------------------
    def status(self, account: AccountSnapshot | None, terminal: TerminalSnapshot | None) -> dict:
        self.refresh_app_controls()
        blockers = self.blockers(account, terminal)
        pr = self.proposal
        return {
            "order_code_present": True,
            "mode": self.mode.value,
            "enable_auto_trading": self.p.enable_auto_trading,
            "demo_account_only": self.p.demo_account_only,
            "account_is_demo": bool(account and account.is_demo),
            "paused": self.paused,
            "stop": stop_info(self.repo),
            "can_send": not blockers,
            "blockers": blockers,
            "approval_timeout_seconds": self.approval_timeout,
            "allow_setup_reentry": self.allow_setup_reentry,
            "app_controls": self.app_controls,
            "min_confidence": self.min_confidence,
            "proposal": None if pr is None else pr.to_dict() | {
                "approved": pr.approved_utc is not None,
                "rejected": pr.setup_id in self.rejected_setups,
            },
            "last_result": self.last_result,
            "orders": self.repo.recent_orders(20),
        }
