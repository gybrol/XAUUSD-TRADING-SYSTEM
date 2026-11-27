"""Broker-based risk preview: port of CalculateRiskPreview (M36.1 lines 1706-1935).

Gate order is identical to the EA; the first failing check sets the reason:
  setup not ready -> daily guard -> manual exposure -> other-EA exposure -> opposing setup
  -> live tick -> point -> spread -> ATR data -> ATR value -> canonical sweep extreme
  -> nearest opposing liquidity target -> SL/TP side -> distances -> reward/risk
  -> risk %/equity -> broker loss for 1 lot -> minimum lot -> step rounding
  -> final loss within budget -> margin -> broker stop level.

Broker maths uses the broker's own functions (``order_calc_profit`` and
``order_calc_margin`` in MT5). If either is unavailable the preview fails closed.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from ..config.trading_parameters import M36Parameters
from ..core.models import (AccountSnapshot, DealInfo, LiquidityLevel, OrderInfo, PositionInfo, SymbolSpec,
                           TickSnapshot, Timeframe)
from ..core.mqlmath import mql_round, normalize_double
from ..strategy.analysis import TFAnalysis, calculate_atr
from ..strategy.lifecycle import PHASE_REJECTION_CONFIRMED, RiskPreview
from ..strategy.market_view import MarketView
from .daily_guard import DailyGuard, daily_guard_status
from .exposure import manual_exposure_allows_direction, other_ea_exposure
from .volume import normalize_volume_to_step

PASSED = "BROKER-BASED RISK CHECKS PASSED - DRY RUN ONLY"  # EA wording, kept for parity

# calc_profit(is_sell, volume, price_open, price_close) and calc_margin(is_sell, volume, price);
# both return None when the broker calculation fails.
CalcProfit = Callable[[bool, float, float, float], "float | None"]
CalcMargin = Callable[[bool, float, float], "float | None"]


@dataclass
class RiskInputs:
    """Broker state read once per cycle."""

    params: M36Parameters
    symbol: str
    tick: TickSnapshot | None
    spec: SymbolSpec | None
    account: AccountSnapshot | None
    positions: list[PositionInfo]
    orders: list[OrderInfo]
    deals_today: list[DealInfo] | None  # None = history unavailable
    levels: list[LiquidityLevel]
    calc_profit: CalcProfit
    calc_margin: CalcMargin
    _guard: DailyGuard | None = field(default=None, repr=False)

    def daily_guard(self) -> DailyGuard:
        if self._guard is None:
            balance = self.account.balance if self.account else 0.0
            self._guard = daily_guard_status(self.deals_today, self.positions, self.symbol, balance, self.params)
        return self._guard


def _reset(rp: RiskPreview) -> None:
    rp.valid = False
    rp.reason = "SETUP NOT READY"
    rp.entry = rp.stop_loss = rp.take_profit = rp.volume = rp.risk_money = rp.reward_risk = 0.0
    rp.spread_points = 0


def calculate_risk_preview(tf: Timeframe, analysis: dict[Timeframe, TFAnalysis], rp: RiskPreview,
                           ri: RiskInputs, market: MarketView, has_opposing_setup: bool) -> bool:
    p = ri.params
    a = analysis[tf]
    _reset(rp)
    if not a.candidate_active or a.setup_phase != PHASE_REJECTION_CONFIRMED:
        return False

    def fail(reason: str) -> bool:
        rp.reason = reason
        return False

    guard = ri.daily_guard()
    if not guard.ok:
        return fail(guard.reason)
    ok, manual_reason = manual_exposure_allows_direction(ri.positions, ri.orders, ri.symbol, a.candidate_bearish,
                                                         p.block_on_manual_exposure)
    if not ok:
        return fail(manual_reason)
    other, details = other_ea_exposure(ri.positions, ri.orders, ri.symbol, p.magic_number)
    if other:
        return fail("OTHER EA SYMBOL EXPOSURE - BLOCKED: " + details)
    if has_opposing_setup:
        return fail("SYMBOL-WIDE DIRECTION CONFLICT - WAIT FOR RESOLUTION")

    tick, spec = ri.tick, ri.spec
    if tick is None:
        return fail("NO LIVE TICK")
    point = spec.point if spec else 0.0
    if point <= 0:
        return fail("INVALID POINT SIZE")
    rp.spread_points = mql_round((tick.ask - tick.bid) / point)
    if rp.spread_points > p.max_spread_points:
        return fail("SPREAD LIMIT EXCEEDED")

    # CopyRates(tf, 0, ATR+5) must succeed; the ATR itself is iATR(period) on bar 1,
    # a simple average of true range, which calculate_atr reproduces.
    r = market.rates(tf, p.atr_period + 5)
    if len(r) < p.atr_period + 5:
        return fail("INSUFFICIENT ATR DATA")
    atr = calculate_atr(r, len(r), p.atr_period, 1)
    if atr <= 0:
        return fail("ATR VALUE UNAVAILABLE")

    sell = a.candidate_bearish
    rp.entry = tick.bid if sell else tick.ask
    extreme = a.candidate_sweep_high if sell else a.candidate_sweep_low
    if extreme <= 0:
        return fail("CANONICAL SWEEP EXTREME MISSING")
    buffer = atr * p.sl_atr_buffer
    rp.stop_loss = extreme + buffer if sell else extreme - buffer

    best = float("inf")
    for lv in ri.levels:
        if sell and not lv.is_high and lv.price < rp.entry:
            d = rp.entry - lv.price
            if d < best:
                best, rp.take_profit = d, lv.price
        if not sell and lv.is_high and lv.price > rp.entry:
            d = lv.price - rp.entry
            if d < best:
                best, rp.take_profit = d, lv.price
    if rp.take_profit <= 0:
        return fail("NO OPPOSING LIQUIDITY TARGET")

    if sell and not (rp.stop_loss > rp.entry and rp.take_profit < rp.entry):
        return fail("SELL SL/TP ON WRONG SIDE OF ENTRY")
    if not sell and not (rp.stop_loss < rp.entry and rp.take_profit > rp.entry):
        return fail("BUY SL/TP ON WRONG SIDE OF ENTRY")
    stop_distance = abs(rp.entry - rp.stop_loss)
    reward_distance = abs(rp.take_profit - rp.entry)
    if stop_distance <= 0 or reward_distance <= 0:
        return fail("INVALID SL OR TP DISTANCE")
    rp.reward_risk = reward_distance / stop_distance
    if rp.reward_risk < p.min_reward_risk:
        return fail("REWARD/RISK BELOW MINIMUM")

    equity = ri.account.equity if ri.account else 0.0
    rp.risk_money = equity * p.risk_percent / 100.0
    if p.risk_percent <= 0 or p.risk_percent > 5.0 or equity <= 0:
        return fail("INVALID RISK PERCENT OR ACCOUNT EQUITY")

    loss_one_lot = ri.calc_profit(sell, 1.0, rp.entry, rp.stop_loss)
    if loss_one_lot is None:
        return fail("BROKER PROFIT CALCULATION FAILED")
    loss_per_lot = abs(loss_one_lot)
    if loss_per_lot <= 0 or loss_one_lot >= 0:
        return fail("STOP LOSS DOES NOT PRODUCE A VALID LOSS")
    raw_volume = rp.risk_money / loss_per_lot
    if raw_volume < spec.volume_min:
        return fail("RISK BUDGET BELOW MINIMUM LOT REQUIREMENT")
    rp.volume = normalize_volume_to_step(raw_volume, spec)
    if rp.volume < spec.volume_min or rp.volume <= 0:
        return fail("RISK-SIZED VOLUME INVALID AFTER STEP ROUNDING")

    final_loss = ri.calc_profit(sell, rp.volume, rp.entry, rp.stop_loss)
    if final_loss is None:
        return fail("FINAL VOLUME LOSS CHECK FAILED")
    rp.risk_money = abs(final_loss)
    allowed = equity * p.risk_percent / 100.0
    if final_loss >= 0 or rp.risk_money > allowed + 0.01:
        return fail("FINAL LOT SIZE EXCEEDS RISK BUDGET")

    margin = ri.calc_margin(sell, rp.volume, rp.entry)
    if margin is None:
        return fail("MARGIN CALCULATION FAILED")
    if margin > (ri.account.margin_free if ri.account else 0.0):
        return fail("INSUFFICIENT FREE MARGIN")

    stops = spec.trade_stops_level * point
    if stop_distance < stops or abs(rp.take_profit - rp.entry) < stops:
        return fail("BROKER MINIMUM STOP DISTANCE")

    rp.entry = normalize_double(rp.entry, spec.digits)
    rp.stop_loss = normalize_double(rp.stop_loss, spec.digits)
    rp.take_profit = normalize_double(rp.take_profit, spec.digits)
    rp.valid = True
    rp.reason = PASSED
    return True
