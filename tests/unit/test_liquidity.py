"""U1-U4: liquidity map parity with M36.1 lines 429-594."""

from _helpers import bar, flat_bars, rates_fn, set_shift, ts

from xauusd_bot.config.trading_parameters import M36Parameters
from xauusd_bot.core.models import LevelSource, Timeframe
from xauusd_bot.core.series import Series
from xauusd_bot.strategy.liquidity import (
    MAX_LEVELS,
    _Builder,
    asian_in_session,
    asian_session_complete,
    build_liquidity_map,
    find_swings,
)

POINT = 0.001
DIGITS = 3
ONLY_SWINGS = dict(use_previous_day_levels=False, use_asian_session_levels=False)
H1_ONLY = dict(ONLY_SWINGS, use_m15_swing_levels=False)
NOW = ts(2026, 11, 25, 12)  # a Wednesday
SWING_COUNT = 150 + 3 + 3 + 5  # line 560


def h1_bars(n=SWING_COUNT):
    return flat_bars(NOW - n * 3600, 3600, n)


def levels_for(bars, **params):
    p = M36Parameters(**(H1_ONLY | params))
    return build_liquidity_map(p, rates_fn({Timeframe.H1: bars}), NOW, POINT, DIGITS)


# U1 swings ---------------------------------------------------------------
def test_swing_high_and_low_detected_with_source_and_time():
    bars = h1_bars()
    set_shift(bars, 10, high=105.0)
    set_shift(bars, 15, low=95.0)
    lv = levels_for(bars)
    assert [(x.name, x.price, x.is_high, x.source) for x in lv] == [
        ("H1 SWING HIGH", 105.0, True, LevelSource.H1_SWING),
        ("H1 SWING LOW", 95.0, False, LevelSource.H1_SWING),
    ]
    assert lv[0].formed == bars[-1 - 10].time


def test_equal_highs_are_not_swings():
    bars = h1_bars()
    set_shift(bars, 10, high=105.0)
    set_shift(bars, 11, high=105.0)
    assert levels_for(bars) == []


def test_pivot_needs_three_closed_newer_bars():
    # Shift 3: newer bars are 2, 1 and the forming bar 0, so it is never evaluated (loop starts at R+1 = 4).
    bars = h1_bars()
    set_shift(bars, 3, high=110.0)
    assert levels_for(bars) == []
    # Shift 4 has three closed newer bars and qualifies.
    bars = h1_bars()
    set_shift(bars, 4, high=110.0)
    assert [x.price for x in levels_for(bars)] == [110.0]


def test_forming_bar_never_used():
    bars = h1_bars()
    set_shift(bars, 0, high=200.0, low=1.0)
    set_shift(bars, 8, high=105.0)
    # The forming bar is higher than the pivot but is not one of its newer bars (shifts 5-7).
    assert [x.price for x in levels_for(bars)] == [105.0]


def test_only_nearest_four_per_side():
    bars = h1_bars()
    for s in (10, 20, 30, 40, 50, 60):
        set_shift(bars, s, high=100.0 + s)
    highs = [x.price for x in levels_for(bars)]
    assert highs == [110.0, 120.0, 130.0, 140.0]


def test_find_swings_discovery_order():
    bars = h1_bars()
    set_shift(bars, 12, low=90.0)
    set_shift(bars, 6, high=101.0)
    out = find_swings(Series(bars), SWING_COUNT, 3, 3)
    assert out == [("HIGH", 6), ("LOW", 12)]


def test_insufficient_bars_gives_no_swing_levels():
    bars = h1_bars(SWING_COUNT - 1)
    set_shift(bars, 10, high=105.0)
    assert levels_for(bars) == []


# U2 de-duplication ----------------------------------------------------------
def test_same_side_level_within_two_points_dropped_and_earlier_source_wins():
    bars = h1_bars()
    set_shift(bars, 10, high=105.0)
    m15 = flat_bars(NOW - SWING_COUNT * 900, 900, SWING_COUNT)
    set_shift(m15, 10, high=105.002)  # 2 points away -> dropped
    set_shift(m15, 20, high=105.003)  # 3 points away -> kept
    p = M36Parameters(**ONLY_SWINGS)
    lv = build_liquidity_map(p, rates_fn({Timeframe.H1: bars, Timeframe.M15: m15}), NOW, POINT, DIGITS)
    assert [(x.name, x.price) for x in lv] == [("H1 SWING HIGH", 105.0), ("M15 SWING HIGH", 105.003)]


def test_opposite_side_at_same_price_not_deduplicated():
    b = _Builder(M36Parameters(), POINT, DIGITS, [])
    b.add_level("A", 105.0, 1, LevelSource.H1_SWING, True)
    b.add_level("B", 105.0, 2, LevelSource.H1_SWING, False)
    b.add_level("C", 105.0015, 3, LevelSource.M15_SWING, True)  # same side within 2 points
    assert [(x.name, x.is_high) for x in b.levels] == [("A", True), ("B", False)]


def test_add_level_rounds_to_digits_and_ignores_non_positive():
    b = _Builder(M36Parameters(), POINT, DIGITS, [])
    b.add_level("A", 2000.12345, 1, LevelSource.H1_SWING, True)
    b.add_level("Z", 0.0, 1, LevelSource.H1_SWING, False)
    assert [x.price for x in b.levels] == [2000.123]


def test_max_levels_cap():
    b = _Builder(M36Parameters(), POINT, DIGITS, [])
    for i in range(40):
        b.add_level(f"L{i}", 100.0 + i, i, LevelSource.M15_SWING, True)
    assert len(b.levels) == MAX_LEVELS == 32


# U3 previous day ------------------------------------------------------------
def test_pdh_pdl_from_d1_shift_1_not_forming_bar():
    d1 = [
        bar(ts(2026, 11, 23), 2010.0, 1990.0),
        bar(ts(2026, 11, 24), 2050.0, 1980.0),  # shift 1: completed previous day
        bar(ts(2026, 11, 25), 2100.0, 1900.0),  # shift 0: forming today
    ]
    p = M36Parameters(use_asian_session_levels=False, use_h1_swing_levels=False, use_m15_swing_levels=False)
    lv = build_liquidity_map(p, rates_fn({Timeframe.D1: d1}), NOW, POINT, DIGITS)
    assert [(x.name, x.price, x.formed) for x in lv] == [
        ("PDH", 2050.0, ts(2026, 11, 24)),
        ("PDL", 1980.0, ts(2026, 11, 24)),
    ]


def test_pdh_on_monday_is_friday_when_no_sunday_bar():
    d1 = [
        bar(ts(2026, 11, 19), 2010.0, 1990.0),
        bar(ts(2026, 11, 20), 2030.0, 1970.0),  # Friday
        bar(ts(2026, 11, 23), 2100.0, 1900.0),  # Monday, forming
    ]
    p = M36Parameters(use_asian_session_levels=False, use_h1_swing_levels=False, use_m15_swing_levels=False)
    lv = build_liquidity_map(p, rates_fn({Timeframe.D1: d1}), ts(2026, 11, 23, 9), POINT, DIGITS)
    assert lv[0].price == 2030.0 and lv[0].formed == ts(2026, 11, 20)


def test_pdh_needs_three_d1_bars():
    d1 = [bar(ts(2026, 11, 24), 2050.0, 1980.0), bar(ts(2026, 11, 25), 2100.0, 1900.0)]
    p = M36Parameters(use_asian_session_levels=False, use_h1_swing_levels=False, use_m15_swing_levels=False)
    assert build_liquidity_map(p, rates_fn({Timeframe.D1: d1}), NOW, POINT, DIGITS) == []


# U4 Asian session -----------------------------------------------------------
def _m15_day(now):
    """M15 bars from yesterday 20:00 up to and including the forming bar at ``now``."""
    day = ts(2026, 11, 25)
    bars = []
    t = day - 4 * 3600
    while t <= now:
        h = 2000.0
        lo = 1999.0
        if t == day - 3600:  # yesterday 23:00: outside today's date
            h, lo = 2100.0, 1900.0
        elif t == day + 2 * 3600:  # 02:00 in session
            h = 2010.0
        elif t == day + 4 * 3600 + 900:  # 04:15 in session
            lo = 1990.0
        elif t == day + 6 * 3600:  # 06:00: end hour is exclusive
            h, lo = 2050.0, 1950.0
        bars.append(bar(t, h, lo))
        t += 900
    return bars


def _asian(now, **kw):
    p = M36Parameters(use_previous_day_levels=False, use_h1_swing_levels=False, use_m15_swing_levels=False, **kw)
    return build_liquidity_map(p, rates_fn({Timeframe.M15: _m15_day(now)}), now, POINT, DIGITS)


def test_asian_levels_not_published_before_session_end():
    assert _asian(ts(2026, 11, 25, 5, 30)) == []


def test_asian_levels_after_session_end_exclude_end_hour_and_yesterday():
    lv = _asian(ts(2026, 11, 25, 7))
    assert [(x.name, x.price, x.formed) for x in lv] == [
        ("ASIAN HIGH", 2010.0, ts(2026, 11, 25)),
        ("ASIAN LOW", 1990.0, ts(2026, 11, 25)),
    ]


def test_asian_invalid_hours_give_no_levels():
    assert _asian(ts(2026, 11, 25, 7), asian_start_hour=6, asian_end_hour=6) == []
    assert _asian(ts(2026, 11, 25, 7), asian_start_hour=24) == []


def test_asian_session_rules():
    assert asian_in_session(0, 0, 6) and asian_in_session(5, 0, 6) and not asian_in_session(6, 0, 6)
    assert asian_in_session(23, 22, 2) and asian_in_session(1, 22, 2) and not asian_in_session(2, 22, 2)
    assert asian_session_complete(6, 0, 6) and not asian_session_complete(5, 0, 6)
    assert asian_session_complete(2, 22, 2) and not asian_session_complete(22, 22, 2)


# Build order ----------------------------------------------------------------
def test_build_order_pd_asian_h1_m15():
    now = ts(2026, 11, 25, 7)
    d1 = [bar(ts(2026, 11, 23), 1.0, 0.5), bar(ts(2026, 11, 24), 3000.0, 1000.0), bar(ts(2026, 11, 25), 1, 0.5)]
    h1 = flat_bars(now - SWING_COUNT * 3600, 3600, SWING_COUNT, 2500.0, 2499.0)
    set_shift(h1, 10, high=2600.0)
    m15 = _m15_day(now)
    m15 = flat_bars(m15[0].time - SWING_COUNT * 900, 900, SWING_COUNT) + m15
    set_shift(m15, 40, high=2200.0)
    p = M36Parameters()
    lv = build_liquidity_map(
        p, rates_fn({Timeframe.D1: d1, Timeframe.H1: h1, Timeframe.M15: m15}), now, POINT, DIGITS
    )
    assert [x.source for x in lv] == sorted(x.source for x in lv)
    assert {x.source for x in lv} == set(LevelSource)
