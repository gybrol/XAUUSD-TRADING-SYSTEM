"""Known M36.1 defects, reproduced on purpose in parity mode.

Each test pins the EA's actual behaviour (analysis report section 5). If one of
these starts failing, the port has drifted from M36.1. A future approved fix will
be a separate switch, and these tests will then run with the switch off.
"""

from _scenario import Scenario, c, run_bearish_m5_setup

from xauusd_bot.config.trading_parameters import M36Parameters
from xauusd_bot.core.models import LevelSource, LiquidityLevel, Timeframe
from xauusd_bot.strategy.analysis import TFAnalysis, htf_directional_priority
from xauusd_bot.strategy.lifecycle import PHASE_REJECTION_CONFIRMED
from xauusd_bot.strategy.logbook import LogBook
from xauusd_bot.strategy.sweeps import SweepBook

M1, M5, M15 = Timeframe.M1, Timeframe.M5, Timeframe.M15
PDH = LiquidityLevel("PDH", 101.0, 0, LevelSource.PREVIOUS_DAY, True)
T = 1_795_597_200  # 2026-11-25 09:00


def book(sink=None):
    return LogBook("XAUUSDm", 3, sink)


def test_d1_daily_and_weekly_never_vote_in_htf_priority():
    sc = Scenario(timeframes=(Timeframe.D1, Timeframe.W1))
    sc.close_bar(Timeframe.D1, 100.0, 120.0, 99.0, 119.0)  # huge bullish break on D1
    sc.close_bar(Timeframe.W1, 100.0, 120.0, 99.0, 119.0)
    sc.step()
    assert sc.strategy.analysis[Timeframe.D1].structure == "WAITING"
    assert sc.strategy.analysis[Timeframe.W1].structure == "WAITING"
    assert sc.strategy.htf_bias() == 0


def test_d1_only_h1_and_h4_together_reach_the_threshold():
    an = {tf: TFAnalysis() for tf in Timeframe}
    p = M36Parameters()
    an[Timeframe.H4].structure = "BULLISH BOS"
    assert htf_directional_priority(an, p) == 0  # +2 only
    an[Timeframe.H1].structure = "BULLISH BOS"
    assert htf_directional_priority(an, p) == 1  # +3
    an[Timeframe.H1].structure = "BEARISH BOS"
    an[Timeframe.H4].structure = "BEARISH BOS"
    assert htf_directional_priority(an, p) == -1
    assert htf_directional_priority(an, M36Parameters(use_htf_conflict_priority=False)) == 0


def test_d2_first_timeframe_keeps_the_excursion_m5_suppressed():
    msgs = []
    sb, b = SweepBook(M36Parameters(), 0.001), book(lambda cat, ev, msg, det: msgs.append(msg))
    sb.register(PDH, c(T + 120, 100.0, 101.3, 100.2, 100.8), M1, True, b)  # 09:02 M1 sweep
    sb.register(PDH, c(T, 100.0, 101.3, 99.9, 100.5), M5, True, b)  # 09:00 M5 candle, same excursion
    sb.register(PDH, c(T, 100.0, 101.3, 99.0, 100.1), M15, True, b)
    assert [s.timeframe for s in sb.sweeps] == [M1]
    assert any("(PERIOD_M5 linked to PERIOD_M1)" in m for m in msgs)
    assert any("(PERIOD_M15 linked to PERIOD_M1)" in m for m in msgs)


def test_d2_suppression_window_extends_by_one_larger_period():
    sb, b = SweepBook(M36Parameters(), 0.001), book()
    sb.register(PDH, c(T - 600, 100.0, 101.3, 100.2, 100.8), M1, True, b)  # 08:50 M1
    sb.register(PDH, c(T, 100.0, 101.3, 99.9, 100.5), M15, True, b)  # 09:00 M15: 10 min later, still suppressed
    assert len(sb.sweeps) == 1


def test_d2_m1_candidate_starts_but_m5_does_not():
    sc = Scenario(timeframes=(M1, M5), base_bars={M1: 300, M5: 60}, start=T - 3600 * 5)  # both end at 09:00
    sc.step()
    sc.close_bar(M1, 100.0, 101.3, 100.2, 100.8)  # M1 wick sweep
    sc.step()
    for _ in range(4):
        sc.close_flat(M1)
    sc.close_bar(M5, 100.0, 101.3, 99.9, 100.5)  # M5 candle containing the same excursion
    sc.step()
    assert sc.strategy.analysis[M1].candidate_active
    assert not sc.strategy.analysis[M5].candidate_active
    assert sc.messages("Duplicate timeframe observation suppressed for PDH")


def test_d3_after_rejection_close_through_fvg_does_not_invalidate():
    sc = Scenario()
    run_bearish_m5_setup(sc)
    sc.close_bar(M5, 97.9, 99.0, 97.8, 98.9)  # closes above FVG upper 98.5
    sc.step()
    a = sc.a()
    assert a.candidate_active and a.setup_phase == PHASE_REJECTION_CONFIRMED
    assert "INVALIDATED" not in sc.lifecycle()


def test_d4_opposite_bos_invalidation_is_undone_while_sweep_active():
    sc2 = Scenario()
    # Confirmed pivots in the base data (UpdateConfirmedStructure needs a pivot high and a pivot low).
    bars = sc2.closed[M5]
    bars[-10] = c(bars[-10].time, 100.0, 100.8, 99.5, 100.0)
    bars[-15] = c(bars[-15].time, 100.0, 100.5, 98.0, 100.0)
    sc2.step()
    sweep_t = sc2.close_bar(M5, 100.0, 101.5, 99.8, 100.6)
    sc2.step()
    sc2.close_bar(M5, 100.6, 101.6, 100.5, 101.55)  # closes above the 12-bar high and the 100.8 pivot
    sc2.step()  # invalidated...
    first = sc2.lifecycle().count("INVALIDATED")
    sc2.step()  # ...recreated with the same ID from the still-active sweep, and invalidated again
    sc2.step()
    assert first >= 1
    assert sc2.lifecycle().count("INVALIDATED") > first
    assert sc2.a().candidate_id == f"SETUP_PDH_PERIOD_M5_{sweep_t}"


def test_d5_candle_sweeping_two_levels_uses_last_registered_source():
    m15_high = LiquidityLevel("M15 SWING HIGH", 101.2, 0, LevelSource.M15_SWING, True)
    sc = Scenario(levels=[PDH, m15_high])
    sc.step()
    sc.close_bar(M5, 100.0, 101.5, 99.8, 100.6)  # sweeps PDH 101.0 and the M15 swing 101.2
    sc.step()
    assert len(sc.strategy.sweeps.sweeps) == 2
    assert sc.a().candidate_source_level == "M15 SWING HIGH"  # weaker source wins


def test_d5_event_ids_collide_for_levels_sharing_a_name():
    a = LiquidityLevel("H1 SWING HIGH", 101.0, 0, LevelSource.H1_SWING, True)
    b2 = LiquidityLevel("H1 SWING HIGH", 101.2, 0, LevelSource.H1_SWING, True)
    sb, b = SweepBook(M36Parameters(), 0.001), book()
    candle = c(T, 100.0, 101.5, 99.8, 100.6)
    sb.register(a, candle, M5, True, b)
    sb.register(b2, candle, M5, True, b)
    assert len(sb.sweeps) == 2 and sb.sweeps[0].event_id == sb.sweeps[1].event_id


def test_d13_candidate_fvg_has_no_minimum_gap():
    sc = Scenario()
    sc.step()
    for bar in [(100.0, 101.5, 99.8, 100.6), (100.5, 100.6, 98.5, 98.6), (98.6, 98.7, 97.6, 97.8),
                (97.8, 98.4995, 97.0, 97.2)]:  # gap of half a point
        sc.close_bar(M5, *bar)
        sc.step()
    assert sc.a().setup_phase == "FVG FOUND - WAIT RETRACEMENT"


def test_d15_full_ring_overwrites_oldest_even_if_active():
    sb, b = SweepBook(M36Parameters(), 0.001), book()
    for i in range(17):
        lv = LiquidityLevel(f"L{i}", 100.0 + i, 0, LevelSource.M15_SWING, True)
        sb.register(lv, c(T + i * 3600, 100.0 + i, 100.5 + i, 99.0 + i, 99.5 + i), M5, True, b)
    assert len(sb.sweeps) == 16
    assert sb.sweeps[0].level_name == "L16" and all(s.active for s in sb.sweeps)
