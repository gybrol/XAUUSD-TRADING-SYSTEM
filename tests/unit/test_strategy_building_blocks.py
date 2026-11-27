"""ATR, single-timeframe analysis, pivots, sweeps, expiry and the market view."""

from _scenario import POINT, Scenario, c

from xauusd_bot.config.trading_parameters import M36Parameters
from xauusd_bot.core.models import LevelSource, LiquidityLevel, Timeframe
from xauusd_bot.core.series import Series
from xauusd_bot.strategy.analysis import (
    TFAnalysis,
    analyze_one_timeframe,
    calculate_atr,
    find_latest_confirmed_swing,
    update_confirmed_structure,
)
from xauusd_bot.strategy.logbook import LogBook, mql_time
from xauusd_bot.strategy.market_view import MarketView, load_count
from xauusd_bot.strategy.sweeps import SweepBook

M5 = Timeframe.M5
P = M36Parameters()


def flat(n, start=0, period=300, price=100.0):
    return [c(start + i * period, price, price + 0.5, price - 0.5, price) for i in range(n)]


def test_atr_is_simple_mean_of_true_range_including_start_bar():
    bars = flat(20)
    bars[-2] = c(bars[-2].time, 100.0, 103.0, 99.0, 102.0)  # shift 1: TR 4
    s = Series(bars)
    assert calculate_atr(s, len(s), 14, 1) == (4.0 + 13 * 1.0) / 14
    assert calculate_atr(s, len(s), 14, 6) == 0.0  # needs start+period+1 bars


def test_analysis_last_bar_displacement_structure_and_fvg_strings():
    bars = flat(40)
    bars.append(c(40 * 300, 100.0, 100.6, 99.4, 100.0))
    bars.append(c(41 * 300, 100.2, 103.0, 100.1, 102.9))  # big bullish body, close above 12-bar high
    bars.append(c(42 * 300, 102.9, 103.0, 102.9, 103.0))  # forming
    a = TFAnalysis()
    analyze_one_timeframe(a, Series(bars), P, POINT, "M5", LogBook("X", 3))
    assert a.displacement == "BULLISH" and a.displacement_time == 41 * 300
    assert a.structure == "BULLISH BOS"
    # bullish FVG: newest low 100.1 vs oldest (shift 3) high 100.5 -> no gap
    assert a.fvg == "NONE"


def test_informational_fvg_needs_two_points():
    bars = flat(40)
    bars += [c(40 * 300, 100.0, 100.5, 99.5, 100.4), c(41 * 300, 100.4, 101.0, 100.4, 100.9),
             c(42 * 300, 100.9, 101.2, 100.501, 101.1), c(43 * 300, 101.1, 101.1, 101.1, 101.1)]
    a = TFAnalysis()
    analyze_one_timeframe(a, Series(bars), P, POINT, "M5", LogBook("X", 3))
    assert a.fvg == "NONE"  # 1 point gap
    # 100.502 - 100.5 is 0.00199999... in binary floating point, below 2 points in MQL5 too.
    bars[-2] = c(42 * 300, 100.9, 101.2, 100.503, 101.1)
    a = TFAnalysis()
    analyze_one_timeframe(a, Series(bars), P, POINT, "M5", LogBook("X", 3))
    assert a.fvg == "BULLISH" and (a.fvg_lower, a.fvg_upper) == (100.5, 100.503)


def test_analysis_runs_once_per_closed_bar():
    a = TFAnalysis()
    s = Series(flat(40))
    analyze_one_timeframe(a, s, P, POINT, "M5", LogBook("X", 3))
    a.structure = "MARKER"
    analyze_one_timeframe(a, s, P, POINT, "M5", LogBook("X", 3))
    assert a.structure == "MARKER"


def test_latest_confirmed_pivot_and_structure_break():
    bars = flat(30)
    bars[-1 - 6] = c(bars[-7].time, 100.0, 102.0, 99.5, 100.0)  # pivot high at shift 6
    bars[-1 - 1] = c(bars[-2].time, 100.0, 102.6, 99.8, 102.5)  # shift 1 closes above it
    bars[-1 - 10] = c(bars[-11].time, 100.0, 100.5, 98.0, 100.0)  # a confirmed pivot low is also required
    s = Series(bars)
    found, price, t = find_latest_confirmed_swing(s, len(s), True, P)
    assert found and price == 102.0 and t == bars[-7].time
    a = TFAnalysis()
    update_confirmed_structure(a, s, P)
    assert a.choch == "BULLISH STRUCTURE BREAK" and a.structure_break_time == bars[-2].time


def test_detect_evaluates_each_closed_candle_once_and_only_sweep_timeframes():
    pdh = LiquidityLevel("PDH", 101.0, 0, LevelSource.PREVIOUS_DAY, True)
    bars = flat(10) + [c(10 * 300, 100.0, 101.5, 99.8, 100.6), c(11 * 300, 100.6, 100.6, 100.6, 100.6)]
    m = MarketView({M5: Series(bars), Timeframe.H4: Series(bars)})
    sb = SweepBook(P, POINT)
    ready = {M5: True, Timeframe.H4: True}
    b = LogBook("X", 3)
    sb.detect(m, [pdh], ready, b)
    sb.detect(m, [pdh], ready, b)
    assert len(sb.sweeps) == 1 and sb.sweeps[0].timeframe == M5
    s = sb.sweeps[0]
    assert (s.candle_high, s.candle_low, s.candle_close, s.confirmed_at) == (101.5, 99.8, 100.6, 11 * 300)


def test_wick_without_close_back_is_not_a_sweep():
    pdh = LiquidityLevel("PDH", 101.0, 0, LevelSource.PREVIOUS_DAY, True)
    bars = flat(10) + [c(10 * 300, 100.0, 101.5, 99.8, 101.2), c(11 * 300, 101, 101, 101, 101)]
    sb = SweepBook(P, POINT)
    sb.detect(MarketView({M5: Series(bars)}), [pdh], {M5: True}, LogBook("X", 3))
    assert sb.sweeps == []


def test_not_ready_timeframe_skipped():
    pdh = LiquidityLevel("PDH", 101.0, 0, LevelSource.PREVIOUS_DAY, True)
    bars = flat(10) + [c(10 * 300, 100.0, 101.5, 99.8, 100.6), c(11 * 300, 100.6, 100.6, 100.6, 100.6)]
    sb = SweepBook(P, POINT)
    sb.detect(MarketView({M5: Series(bars)}), [pdh], {M5: False}, LogBook("X", 3))
    assert sb.sweeps == []


def test_sweep_expires_after_three_bars():
    sc = Scenario()
    sc.step()
    sc.close_bar(M5, 100.0, 101.5, 99.8, 100.6)
    sc.step()
    sc.close_flat(M5, 2)
    sc.step()
    assert sc.strategy.sweeps.sweeps[0].active  # shift 3
    sc.close_flat(M5)
    sc.step()
    assert not sc.strategy.sweeps.sweeps[0].active  # shift 4


def test_market_view_rates_and_bar_shift():
    bars = flat(10)
    m = MarketView({M5: Series(bars)})
    r = m.rates(M5, 4)
    assert len(r) == 4 and r[0].time == bars[-1].time
    assert m.bar_shift(M5, bars[-1].time) == 0
    assert m.bar_shift(M5, bars[-3].time + 10) == 2
    assert m.bar_shift(M5, -5) == 10  # older than loaded history: beyond any expiry
    assert m.bar_shift(Timeframe.H1, 0) == -1
    assert load_count(P) == 500


def test_mql_time_format():
    assert mql_time(1_795_564_800 + 3661) == "2026.11.25 01:01"
    assert mql_time(1_795_564_800 + 3661, True) == "2026.11.25 01:01:01"
