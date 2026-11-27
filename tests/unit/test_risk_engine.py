"""Phase 4 risk engine: CalculateRiskPreview, daily guard, exposure, volume (M36.1 1377-1935)."""

import pytest
from _trading import MAGIC, M5, Market, account, spec

from xauusd_bot.config.trading_parameters import M36Parameters
from xauusd_bot.core.models import DealInfo, OrderInfo, PositionInfo, TickSnapshot
from xauusd_bot.core.mqlmath import mql_round, normalize_double
from xauusd_bot.risk.daily_guard import daily_guard_status
from xauusd_bot.risk.exposure import (ExposureAuditor, external_symbol_exposure, manual_exposure_allows_direction,
                                      manual_exposure_breakdown, other_ea_exposure, our_open_exposure)
from xauusd_bot.risk.preview import PASSED, calculate_risk_preview
from xauusd_bot.risk.volume import normalize_volume_to_step
from xauusd_bot.strategy.analysis import calculate_atr


def pos(ticket, magic, buy=True, symbol="XAUUSDm", profit=0.0, swap=0.0):
    return PositionInfo(ticket, symbol, magic, buy, 0.1, 2650.0, profit=profit, swap=swap)


def order(ticket, magic, type_, symbol="XAUUSDm"):
    return OrderInfo(ticket, symbol, magic, type_)


# --- Full preview -----------------------------------------------------------
def test_valid_preview_numbers():
    mk = Market()
    mk.step()
    rp = mk.strategy.risk[M5]
    r = mk.sc.market().rates(M5, 19)
    atr = calculate_atr(r, len(r), 14, 1)
    assert rp.valid and rp.reason == PASSED
    assert rp.entry == 97.9  # sell at bid
    assert rp.stop_loss == normalize_double(101.5 + 0.25 * atr, 3) == 101.78  # sweep high + 0.25 ATR
    assert rp.take_profit == 89.0  # nearest opposing low below entry
    assert rp.spread_points == 20
    # risk 0.5% of 10,000 = 50; loss per lot (101.7804 - 97.9) x 100 = 388.04 -> 0.1288 lots -> 0.12
    assert rp.volume == 0.12 and rp.risk_money == pytest.approx(46.56, abs=0.01)
    assert rp.reward_risk == pytest.approx(8.9 / (101.5 + 0.25 * atr - 97.9))


def test_valid_preview_makes_setup_ready_and_adds_reward_risk_points():
    mk = Market()
    mk.step()
    sel = mk.strategy.selection
    assert sel.scores[M5].reward_risk == 3 and sel.scores[M5].final == 89
    assert sel.ready == M5 and sel.reason == "READY: M5 | QUALITY 89/100 | RISK CHECK PASSED"
    mk.step()
    previews = [m for _, _, m in mk.sc.events if m.startswith("Risk preview")]
    assert previews == ["Risk preview M5 SETUP_PDH_PERIOD_M5_1795582800 | lots 0.12 | RR 2.29 | DRY RUN, NO ORDER"]


@pytest.mark.parametrize("change, reason", [
    (dict(deals_today=None), "DAILY HISTORY UNAVAILABLE - BLOCKED"),
    (dict(positions=[pos(5, 0, buy=True)]), "MANUAL BUY EXPOSURE CONFLICTS WITH EA SELL - BLOCKED"),
    (dict(positions=[pos(5, 0, buy=True), pos(6, 0, buy=False)]), "MANUAL BUY AND SELL EXPOSURE BOTH PRESENT - BLOCKED"),
    (dict(orders=[order(7, 0, 2)]), "MANUAL BUY EXPOSURE CONFLICTS WITH EA SELL - BLOCKED"),
    (dict(positions=[pos(5, 777)]), "OTHER EA SYMBOL EXPOSURE - BLOCKED: OTHER EA POSITION #5 MAGIC 777"),
    (dict(tick=None), "NO LIVE TICK"),
    (dict(spec=spec(point=0.0)), "INVALID POINT SIZE"),
    (dict(tick=TickSnapshot(1, 1, 97.9, 98.001)), "SPREAD LIMIT EXCEEDED"),
    (dict(levels=[]), "NO OPPOSING LIQUIDITY TARGET"),
    (dict(calc_profit=lambda *a: None), "BROKER PROFIT CALCULATION FAILED"),
    (dict(calc_profit=lambda *a: 5.0), "STOP LOSS DOES NOT PRODUCE A VALID LOSS"),
    (dict(account=account(equity=500.0)), "RISK BUDGET BELOW MINIMUM LOT REQUIREMENT"),
    (dict(account=account(equity=0.0)), "INVALID RISK PERCENT OR ACCOUNT EQUITY"),
    (dict(calc_margin=lambda *a: None), "MARGIN CALCULATION FAILED"),
    (dict(account=account(margin_free=5.0)), "INSUFFICIENT FREE MARGIN"),
    (dict(spec=spec(trade_stops_level=10_000)), "BROKER MINIMUM STOP DISTANCE"),
])
def test_preview_blocking_reasons(change, reason):
    mk = Market()
    mk.step(**change)
    rp = mk.strategy.risk[M5]
    assert not rp.valid and rp.reason == reason
    assert mk.strategy.selection.ready is None


def test_spread_exactly_at_limit_passes():
    mk = Market(spread_points=100)
    mk.step()
    assert mk.strategy.risk[M5].valid and mk.strategy.risk[M5].spread_points == 100


def test_reward_risk_below_minimum():
    mk = Market()
    from xauusd_bot.core.models import LevelSource, LiquidityLevel
    mk.step(levels=[LiquidityLevel("ASIAN LOW", 95.0, 0, LevelSource.ASIAN_SESSION, False)])
    assert mk.strategy.risk[M5].reason == "REWARD/RISK BELOW MINIMUM"


def test_risk_percent_above_five_is_refused():
    mk = Market(params=M36Parameters(risk_percent=5.5))
    mk.step()
    assert mk.strategy.risk[M5].reason == "INVALID RISK PERCENT OR ACCOUNT EQUITY"


def test_same_direction_manual_exposure_is_compatible():
    mk = Market()
    mk.step(positions=[pos(5, 0, buy=False)], orders=[order(8, 0, 3)])
    assert mk.strategy.risk[M5].valid


def test_manual_exposure_ignored_when_switch_off():
    mk = Market(params=M36Parameters(block_on_manual_exposure=False))
    mk.step(positions=[pos(5, 0, buy=True)])
    assert mk.strategy.risk[M5].valid


def test_exposure_on_other_symbols_is_ignored():
    mk = Market()
    mk.step(positions=[pos(5, 0, buy=True, symbol="EURUSDm"), pos(6, 777, symbol="EURCADm")])
    assert mk.strategy.risk[M5].valid


def test_opposing_setup_blocks_preview():
    mk = Market()
    mk.step()
    rp = mk.strategy.risk[M5]
    ok = calculate_risk_preview(M5, mk.strategy.analysis, rp, mk.inputs(), mk.sc.market(), True)
    assert not ok and rp.reason == "SYMBOL-WIDE DIRECTION CONFLICT - WAIT FOR RESOLUTION"


def test_setup_not_ready_reason():
    mk = Market()
    mk.strategy.analysis[M5].setup_phase = "FVG TOUCHED - WAIT REJECTION"
    rp = mk.strategy.risk[M5]
    assert not calculate_risk_preview(M5, mk.strategy.analysis, rp, mk.inputs(), mk.sc.market(), False)
    assert rp.reason == "SETUP NOT READY"


# --- Daily guard -------------------------------------------------------------
def deal(ticket, entry=0, profit=0.0, magic=MAGIC, symbol="XAUUSDm", type_=1, commission=0.0, swap=0.0, fee=0.0):
    return DealInfo(ticket, symbol, magic, type_, entry, profit, swap, commission, fee)


def test_daily_loss_limit_uses_day_start_balance():
    p = M36Parameters()
    # balance now 9,700 after a realised -300: day start 10,000, limit 3% = 300 -> reached
    g = daily_guard_status([deal(1, 0), deal(2, 1, profit=-290.0, commission=-10.0)], [], "XAUUSDm", 9_700.0, p)
    assert not g.ok and g.reason == "DAILY LOSS LIMIT REACHED"
    assert g.daily_limit_money == pytest.approx(300.0) and g.trades_today == 1


def test_open_position_loss_counts_towards_limit():
    p = M36Parameters()
    g = daily_guard_status([], [pos(9, MAGIC, profit=-299.0, swap=-0.5)], "XAUUSDm", 10_000.0, p)
    assert g.ok and g.daily_net == pytest.approx(-299.5)
    g = daily_guard_status([], [pos(9, MAGIC, profit=-300.0)], "XAUUSDm", 10_000.0, p)
    assert g.reason == "DAILY LOSS LIMIT REACHED"


def test_max_trades_per_day_counts_entries_only():
    p = M36Parameters()
    deals = [deal(1, 0), deal(2, 1), deal(3, 0), deal(4, 1), deal(5, 2)]
    g = daily_guard_status(deals, [], "XAUUSDm", 10_000.0, p)
    assert g.trades_today == 3 and g.reason == "MAXIMUM DAILY TRADES REACHED"


def test_other_magic_symbol_and_balance_deals_ignored():
    p = M36Parameters()
    deals = [deal(1, 0, magic=0, profit=-5000), deal(2, 0, symbol="EURUSDm", profit=-5000),
             deal(3, 0, type_=2, profit=-5000)]
    g = daily_guard_status(deals, [pos(4, 0, profit=-5000)], "XAUUSDm", 10_000.0, p)
    assert g.ok and g.trades_today == 0 and g.daily_net == 0.0


def test_invalid_guard_configuration():
    g = daily_guard_status([], [], "XAUUSDm", 0.0, M36Parameters())
    assert g.reason == "INVALID DAILY GUARD CONFIGURATION - BLOCKED"


# --- Volume ------------------------------------------------------------------
@pytest.mark.parametrize("raw, expected", [(0.1289, 0.12), (0.01, 0.01), (0.0099, 0.0), (500.0, 200.0),
                                           (0.12999999999, 0.13), (0.12999, 0.12), (0.13, 0.13)])
def test_normalize_volume_to_step(raw, expected):
    assert normalize_volume_to_step(raw, spec()) == expected


def test_normalize_volume_with_coarse_step():
    assert normalize_volume_to_step(0.29, spec(volume_min=0.1, volume_step=0.1)) == 0.2


def test_mql_rounding_is_half_away_from_zero():
    assert mql_round(2.5) == 3 and mql_round(-2.5) == -3 and round(2.5) == 2
    assert normalize_double(1.0005, 3) == 1.001


# --- Exposure classification -------------------------------------------------
def test_external_exposure_details_match_ea_format():
    positions = [pos(11, 0, buy=True), pos(12, 777, buy=False), pos(13, MAGIC)]
    orders = [order(21, 0, 3)]
    e = external_symbol_exposure(positions, orders, "XAUUSDm", MAGIC)
    assert (e.position_count, e.order_count, e.manual_positions, e.other_ea_positions, e.manual_orders) == (2, 1, 1, 1, 1)
    assert e.details == ("manual positions=1 orders=1; other-EA positions=1 orders=0 | "
                         "POSITION SELL #12 OTHER_EA magic=777;POSITION BUY #11 MANUAL magic=0;"
                         "ORDER ORDER_TYPE_SELL_LIMIT #21 MANUAL magic=0;")


def test_exposure_audit_records_changes_only():
    class Book:
        def __init__(self):
            self.records = []

        def record_lifecycle(self, *args):
            self.records.append(args)

    book, auditor = Book(), ExposureAuditor()
    none = external_symbol_exposure([], [], "XAUUSDm", MAGIC)
    some = external_symbol_exposure([pos(1, 0)], [], "XAUUSDm", MAGIC)
    for e in (none, none, some, some, none):
        auditor.audit(e, book)
    assert [r[1] for r in book.records] == ["EXTERNAL_EXPOSURE_CLEARED", "EXTERNAL_EXPOSURE_DETECTED_OR_CHANGED",
                                            "EXTERNAL_EXPOSURE_CLEARED"]
    assert book.records[0] == ("SYMBOL_EXPOSURE", "EXTERNAL_EXPOSURE_CLEARED", "NONE|P=0|O=0")


def test_manual_breakdown_and_other_helpers():
    positions = [pos(1, 0, buy=True), pos(2, 0, buy=False), pos(3, 777)]
    orders = [order(4, 0, 2), order(5, 0, 5), order(6, 0, 0)]
    b = manual_exposure_breakdown(positions, orders, "XAUUSDm")
    assert (b.buy_positions, b.sell_positions, b.buy_pending, b.sell_pending) == (1, 1, 1, 1)
    assert b.pending_types == "ORDER_TYPE_SELL_STOP; ORDER_TYPE_BUY_LIMIT"
    assert other_ea_exposure(positions, orders, "XAUUSDm", MAGIC) == (True, "OTHER EA POSITION #3 MAGIC 777")
    assert other_ea_exposure([], [order(9, 55, 2)], "XAUUSDm", MAGIC) == (True, "OTHER EA PENDING ORDER #9 MAGIC 55")
    assert our_open_exposure([pos(1, MAGIC)], [], "XAUUSDm", MAGIC)
    assert not our_open_exposure([pos(1, MAGIC, symbol="EURUSDm")], [], "XAUUSDm", MAGIC)
    ok, reason = manual_exposure_allows_direction([pos(1, 0, buy=True)], [], "XAUUSDm", False, True)
    assert ok and reason == "MANUAL EXPOSURE SAME DIRECTION - COMPATIBLE (position#1 )"
