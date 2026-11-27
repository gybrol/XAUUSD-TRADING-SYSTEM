"""Series indexing, iBarShift equivalent, server-time helpers and offset measurement."""

import pytest
from _helpers import bar, flat_bars, ts

from xauusd_bot.core.clock import measure_server_offset, server_day_start, server_parts
from xauusd_bot.core.models import Timeframe, TickSnapshot
from xauusd_bot.core.series import Series


def test_series_is_newest_first():
    bars = [bar(t, 1, 0) for t in (100, 200, 300)]
    s = Series(bars)
    assert [s[i].time for i in range(3)] == [300, 200, 100]
    assert s.oldest_first()[0].time == 100
    with pytest.raises(IndexError):
        s[3]
    with pytest.raises(IndexError):
        s[-1]


def test_bar_shift_matches_ibarshift():
    s = Series(flat_bars(0, 60, 5))  # times 0..240, shift 0 = 240
    assert s.bar_shift(240) == 0
    assert s.bar_shift(180) == 1
    assert s.bar_shift(200) == 1  # inside bar 180, not exact
    assert s.bar_shift(200, exact=True) == -1
    assert s.bar_shift(-1) == -1
    assert s.bar_shift(10_000) == 0


def test_period_seconds():
    assert Timeframe.M15.seconds == 900 and Timeframe.MN1.seconds == 2592000


def test_server_parts_and_day_start():
    t = ts(2026, 11, 27, 13, 45)
    p = server_parts(t)
    assert (p.year, p.mon, p.day, p.hour, p.min) == (2026, 11, 27, 13, 45)
    assert p.date_key == 20261127
    assert p.day_of_week == 5  # Friday, MqlDateTime convention (Sunday = 0)
    assert server_day_start(t) == ts(2026, 11, 27)


def test_offset_from_new_tick_rounded_to_quarter_hour():
    utc = ts(2026, 11, 27, 10)
    off = measure_server_offset(utc + 2 * 3600 + 3, True, utc_now=utc)
    assert off.seconds == 7200 and off.reliable and off.text == "UTC+02:00"
    zero = measure_server_offset(utc - 2, True, utc_now=utc)
    assert zero.seconds == 0 and zero.text == "UTC+00:00"


def test_stale_tick_never_creates_estimate():
    utc = ts(2026, 11, 29, 10)  # Sunday; last tick from Friday
    off = measure_server_offset(ts(2026, 11, 27, 21), False, utc_now=utc)
    assert off.seconds is None and not off.reliable
    prev = measure_server_offset(utc, True, utc_now=utc)
    assert measure_server_offset(ts(2026, 11, 27, 21), False, utc_now=utc, previous=prev) is prev


def test_implausible_offset_rejected():
    utc = ts(2026, 11, 27, 10)
    off = measure_server_offset(utc + 20 * 3600, True, utc_now=utc)
    assert off.seconds is None and not off.reliable


def test_spread_points_like_m36():
    t = TickSnapshot(0, 0, 2650.100, 2650.260)
    assert t.spread_points(0.001) == 160
    assert t.spread_points(0.01) == 16
