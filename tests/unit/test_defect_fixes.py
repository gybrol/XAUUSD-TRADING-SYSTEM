"""Phase 9: M36.1 defect switches. Off = the pinned M36.1 behaviour (test_m36_defects_pinned.py); on = fixed."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from _scenario import Scenario, c, run_bearish_m5_setup

from xauusd_bot.config.defect_fixes import NONE, DefectFixes, load_defect_fixes
from xauusd_bot.config.trading_parameters import PARITY_PROFILE, M36Parameters
from xauusd_bot.core.models import LevelSource, LiquidityLevel, Timeframe
from xauusd_bot.strategy.lifecycle import PHASE_REJECTION_CONFIRMED
from xauusd_bot.strategy.logbook import LogBook
from xauusd_bot.strategy.sweeps import SweepBook, source_points

M1, M5, M15, M30 = Timeframe.M1, Timeframe.M5, Timeframe.M15, Timeframe.M30
PDH = LiquidityLevel("PDH", 101.0, 0, LevelSource.PREVIOUS_DAY, True)
T = 1_795_597_200  # 2026-11-25 09:00


def fix(**on) -> DefectFixes:
    return DefectFixes(**on)


def book(sink=None):
    return LogBook("XAUUSDm", 3, sink)


# --- the switches themselves -------------------------------------------------------------------------

def test_all_switches_off_by_default_and_in_the_parity_profile():
    assert NONE.enabled() == [] and load_defect_fixes().enabled() == []
    assert load_defect_fixes(PARITY_PROFILE) == DefectFixes()
    with pytest.raises(ValueError):
        DefectFixes(d99_unknown=True)


def test_profile_section_turns_switches_on(tmp_path):
    p = tmp_path / "profile.toml"
    p.write_text("[parameters]\n\n[defect_fixes]\nd3_fvg_checks_after_rejection = true\n", encoding="utf-8")
    assert load_defect_fixes(p).enabled() == ["d3_fvg_checks_after_rejection"]


def test_source_points_match_the_quality_engine():
    assert [source_points(n) for n in ("PDH", "PDL", "ASIAN HIGH", "H1 SWING LOW", "M15 SWING HIGH", "X")] == \
        [15, 15, 13, 11, 8, 0]


# --- D2 -------------------------------------------------------------------------------------------------

def test_d2_fix_m5_and_m15_register_after_m1():
    msgs = []
    sb = SweepBook(M36Parameters(), 0.001, fix(d2_m1_does_not_suppress_entry_timeframes=True))
    b = book(lambda cat, ev, msg, det: msgs.append(msg))
    sb.register(PDH, c(T + 120, 100.0, 101.3, 100.2, 100.8), M1, True, b)
    sb.register(PDH, c(T, 100.0, 101.3, 99.9, 100.5), M5, True, b)
    sb.register(PDH, c(T, 100.0, 101.3, 99.0, 100.1), M15, True, b)
    assert [s.timeframe for s in sb.sweeps] == [M1, M5]  # M15 still suppressed, by M5
    assert any("(PERIOD_M15 linked to PERIOD_M5)" in m for m in msgs)


def test_d2_fix_a_second_m1_observation_is_still_suppressed():
    sb = SweepBook(M36Parameters(), 0.001, fix(d2_m1_does_not_suppress_entry_timeframes=True))
    b = book()
    sb.register(PDH, c(T + 120, 100.0, 101.3, 100.2, 100.8), M1, True, b)
    sb.register(PDH, c(T + 180, 100.0, 101.3, 100.2, 100.8), M1, True, b)
    assert len(sb.sweeps) == 1


def test_d2_fix_m5_candidate_starts_after_an_m1_sweep():
    sc = Scenario(timeframes=(M1, M5), base_bars={M1: 300, M5: 60}, start=T - 3600 * 5,
                  fixes=fix(d2_m1_does_not_suppress_entry_timeframes=True))
    sc.step()
    sc.close_bar(M1, 100.0, 101.3, 100.2, 100.8)
    sc.step()
    for _ in range(4):
        sc.close_flat(M1)
    sc.close_bar(M5, 100.0, 101.3, 99.9, 100.5)
    sc.step()
    assert sc.strategy.analysis[M1].candidate_active and sc.strategy.analysis[M5].candidate_active
    assert sc.strategy.analysis[M5].candidate_source_tf == M5


# --- D3 -------------------------------------------------------------------------------------------------

def test_d3_fix_close_through_fvg_after_rejection_invalidates():
    sc = Scenario(fixes=fix(d3_fvg_checks_after_rejection=True))
    run_bearish_m5_setup(sc)
    assert sc.a().setup_phase == PHASE_REJECTION_CONFIRMED
    sc.close_bar(M5, 97.9, 99.0, 97.8, 98.9)  # closes above FVG upper 98.5
    sc.step()
    a = sc.a()
    assert not a.candidate_active and a.setup_phase == "FVG INVALIDATED"
    assert "INVALIDATED" in sc.lifecycle()
    assert not sc.strategy.risk[M5].valid


def test_d3_fix_bar_inside_the_fvg_keeps_the_setup():
    sc = Scenario(fixes=fix(d3_fvg_checks_after_rejection=True))
    run_bearish_m5_setup(sc)
    sc.close_bar(M5, 97.9, 98.3, 97.5, 97.7)  # stays below the FVG upper edge
    sc.step()
    assert sc.a().candidate_active and sc.a().setup_phase == PHASE_REJECTION_CONFIRMED


# --- D4 -------------------------------------------------------------------------------------------------

def d4_scenario(fixes):
    sc = Scenario(fixes=fixes)
    bars = sc.closed[M5]
    bars[-10] = c(bars[-10].time, 100.0, 100.8, 99.5, 100.0)
    bars[-15] = c(bars[-15].time, 100.0, 100.5, 98.0, 100.0)
    sc.step()
    sc.close_bar(M5, 100.0, 101.5, 99.8, 100.6)
    sc.step()
    sc.close_bar(M5, 100.6, 101.6, 100.5, 101.55)  # opposite break
    for _ in range(3):
        sc.step()
    return sc


def test_d4_fix_invalidated_candidate_is_not_recreated():
    sc = d4_scenario(fix(d4_no_recreate_after_invalidation=True))
    assert sc.lifecycle().count("INVALIDATED") == 1
    assert not sc.a().candidate_active and sc.a().setup_phase == "INVALIDATED - OPPOSITE BOS"


def test_d4_off_still_recreates():
    assert d4_scenario(NONE).lifecycle().count("INVALIDATED") > 1


def test_d4_fix_a_newer_sweep_still_starts_a_candidate():
    sc = d4_scenario(fix(d4_no_recreate_after_invalidation=True))
    sc.close_flat(M5, 3, price=100.0)
    sc.step()
    t = sc.close_bar(M5, 100.0, 101.4, 99.9, 100.4)  # a new sweep of PDH
    sc.step()
    assert sc.a().candidate_active and sc.a().candidate_id == f"SETUP_PDH_PERIOD_M5_{t}"


# --- D5 -------------------------------------------------------------------------------------------------

def test_d5_fix_strongest_source_wins():
    m15_high = LiquidityLevel("M15 SWING HIGH", 101.2, 0, LevelSource.M15_SWING, True)
    sc = Scenario(levels=[PDH, m15_high], fixes=fix(d5_strongest_sweep_source=True))
    sc.step()
    sc.close_bar(M5, 100.0, 101.5, 99.8, 100.6)
    sc.step()
    assert sc.a().candidate_source_level == "PDH"


def test_d5_fix_unique_ids_for_levels_sharing_a_name():
    a = LiquidityLevel("H1 SWING HIGH", 101.0, 0, LevelSource.H1_SWING, True)
    b2 = LiquidityLevel("H1 SWING HIGH", 101.2, 0, LevelSource.H1_SWING, True)
    sb = SweepBook(M36Parameters(), 0.001, fix(d5_strongest_sweep_source=True))
    candle = c(T, 100.0, 101.5, 99.8, 100.6)
    sb.register(a, candle, M5, True, book())
    sb.register(b2, candle, M5, True, book())
    ids = [s.event_id for s in sb.sweeps]
    assert ids == [f"H1 SWING HIGH_PERIOD_M5_{T}", f"H1 SWING HIGH_PERIOD_M5_{T}@101.200"]


# --- through the backtester -------------------------------------------------------------------------------

def test_d2_fix_makes_the_m1_first_sweep_tradeable_in_a_backtest():
    """History where an M1 bar shows the PDH sweep first: M36.1 never trades it, the D2 fix does."""
    sys.path.insert(0, str(Path(__file__).parent))
    from _backtest_data import SETUP_DAY, SETUP_START, m5_as_m1, setup_history

    from xauusd_bot.backtesting.historical_data import complete_from_m1
    from xauusd_bot.backtesting.runner import BacktestConfig, run_backtest

    m1 = setup_history()
    k = next(i for i, b in enumerate(m1) if b.time == SETUP_START)
    m1[k:k + 5] = m5_as_m1(SETUP_START, 100.0, 101.5, 99.8, 100.6)  # second M1 bar sweeps PDH by itself
    bars, _ = complete_from_m1({M1: m1})
    # Asian levels off: the same M5 candles also sweep the Asian range, which brings D5 and
    # superseding into play (see the next test).
    params = M36Parameters(use_asian_session_levels=False)
    args = (params, bars, SETUP_DAY + 9 * 3600, bars[M1][-1].time, BacktestConfig())
    off = run_backtest(*args)
    on = run_backtest(*args, fixes=fix(d2_m1_does_not_suppress_entry_timeframes=True))
    assert off.order_results == []
    assert [o["setup_id"] for o in on.order_results] == [f"SETUP_PDH_PERIOD_M5_{SETUP_START}"]
    assert on.defect_fixes_on == ["d2_m1_does_not_suppress_entry_timeframes"]

    # With Asian levels on, the D2 fix alone lets the M5 candle's Asian-low sweep take the candidate
    # (D5: last registered source), and a later Asian-high sweep supersedes it. No trade.
    args = (M36Parameters(), bars, SETUP_DAY + 9 * 3600, bars[M1][-1].time, BacktestConfig())
    d2_only = run_backtest(*args, fixes=fix(d2_m1_does_not_suppress_entry_timeframes=True))
    assert d2_only.order_results == []
    assert any(f"SETUP_ASIAN LOW_PERIOD_M5_{SETUP_START} | SUPERSEDED" in m for _, _, m in d2_only.strategy_log)


def test_d2_with_d5_on_the_original_history_is_superseded_by_a_later_m5_sweep():
    """docs/DEFECT_SWITCHES.md: D2 lets the M5 displacement candle register its Asian-high sweep,
    which supersedes the PDH setup (D15 is unchanged). M36.1 behaviour trades this history."""
    sys.path.insert(0, str(Path(__file__).parent))
    from _backtest_data import SETUP_DAY, SETUP_START, setup_history

    from xauusd_bot.backtesting.historical_data import complete_from_m1
    from xauusd_bot.backtesting.runner import BacktestConfig, run_backtest

    bars, _ = complete_from_m1({M1: setup_history()})
    args = (M36Parameters(), bars, SETUP_DAY + 9 * 3600, bars[M1][-1].time, BacktestConfig())
    assert len(run_backtest(*args).order_results) == 1
    both = run_backtest(*args, fixes=fix(d2_m1_does_not_suppress_entry_timeframes=True,
                                         d5_strongest_sweep_source=True))
    assert both.order_results == []
    assert any(f"SETUP_PDH_PERIOD_M5_{SETUP_START} | SUPERSEDED" in m for _, _, m in both.strategy_log)


# --- D6: an opposite M1 candidate no longer blocks M5/M15/M30 (decision: "Stop M1 blocking trades") ----------

def _quality_context(fixes):
    from test_quality_engine import activate, bare_context
    ctx = bare_context()
    ctx.fixes = fixes
    return ctx, activate


def test_d6_off_an_opposite_m1_candidate_blocks_m5_as_in_m36():
    ctx, activate = _quality_context(NONE)
    activate(ctx, M5, bearish=True)
    activate(ctx, M1, bearish=False)
    assert ctx.has_opposing_active_setup(M5)
    assert ctx.score(M5).final == 0 and ctx.score(M5).zero_reason.startswith("SYMBOL-WIDE DIRECTION CONFLICT")


def test_d6_on_m1_no_longer_blocks_but_entry_timeframes_still_block_each_other_and_m1():
    ctx, activate = _quality_context(fix(d6_m1_does_not_block_entry_timeframes=True))
    activate(ctx, M5, bearish=True)
    activate(ctx, M1, bearish=False)
    assert not ctx.has_opposing_active_setup(M5) and ctx.score(M5).final > 0
    assert ctx.has_opposing_active_setup(M1)  # M1 itself unchanged (and it never trades anyway)
    activate(ctx, M30, bearish=False)
    assert ctx.has_opposing_active_setup(M5) and ctx.has_opposing_active_setup(M30)  # real conflict stays


def _m5_ready_with_opposite_m1(fixes):
    from _trading import Market
    from test_execution import AUTO
    from xauusd_bot.execution.modes import TradingMode
    mk = Market(params=AUTO)
    mk.strategy.fixes = fixes
    a = mk.strategy.analysis[M1]
    a.candidate_active, a.candidate_bearish, a.setup_phase = True, False, "WAIT POST-SWEEP DISPLACEMENT"
    mk.run(mk.executor(TradingMode.FULL_AUTO))
    return mk


def test_d6_end_to_end_off_the_m5_sell_is_blocked():
    mk = _m5_ready_with_opposite_m1(NONE)
    assert mk.broker.sent == []
    assert mk.strategy.risk[M5].reason == "SYMBOL-WIDE DIRECTION CONFLICT - WAIT FOR RESOLUTION"
    assert mk.strategy.snapshot()["symbol_conflict"] is True


def test_d6_end_to_end_on_the_m5_sell_is_sent_and_m1_stays_display_only():
    mk = _m5_ready_with_opposite_m1(fix(d6_m1_does_not_block_entry_timeframes=True))
    assert len(mk.broker.sent) == 1 and mk.broker.sent[0].comment == "XLS M36 M5"
    assert mk.strategy.risk[M5].reason == "ORDER EXECUTED"
    assert mk.strategy.analysis[M1].candidate_active and mk.strategy.selection.scores[M1].final == 0
    assert mk.strategy.snapshot()["symbol_conflict"] is False
