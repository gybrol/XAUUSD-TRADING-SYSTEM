"""U6 candle validation and the nine-timeframe scanner (ScanOneTimeframe parity)."""

from _helpers import bar, flat_bars, ts

from xauusd_bot.config.trading_parameters import M36Parameters
from xauusd_bot.core.models import Candle, Timeframe
from xauusd_bot.core.series import Series
from xauusd_bot.market.candle_validation import validate_series
from xauusd_bot.market.scanner import TimeframeScanner

MON = ts(2026, 11, 23, 10)


def test_clean_series_passes():
    rep = validate_series(Series(flat_bars(MON, 60, 50)), Timeframe.M1)
    assert rep.ok and rep.warnings == [] and rep.gap_count == 0


def test_bad_ohlc_duplicates_and_order_are_errors():
    bars = flat_bars(MON, 60, 10)
    bars[3] = Candle(bars[3].time, 100.0, 99.0, 99.5, 100.0)  # high < low
    bars[5] = bars[4]  # duplicate time
    bars[8], bars[7] = bars[7], bars[8]  # out of order
    rep = validate_series(Series(bars), Timeframe.M1)
    assert not rep.ok
    text = " ".join(rep.errors)
    assert "inconsistent OHLC" in text and "duplicate" in text and "out of chronological order" in text


def test_open_close_outside_range_is_error():
    bars = flat_bars(MON, 60, 5)
    bars[1] = Candle(bars[1].time, 101.0, 100.0, 99.0, 99.5)  # open above high
    assert not validate_series(Series(bars), Timeframe.M1).ok


def test_zero_range_and_misaligned_are_warnings():
    bars = flat_bars(MON, 60, 5)
    bars[1] = bar(bars[1].time, 100.0, 100.0)
    bars[2] = bar(bars[2].time + 7, 100.0, 99.0)
    rep = validate_series(Series(bars), Timeframe.M1)
    assert rep.ok
    assert any("zero-range" in w for w in rep.warnings)
    assert any("not aligned" in w for w in rep.warnings)


def test_forming_zero_range_bar_not_flagged():
    bars = flat_bars(MON, 60, 5)
    bars[-1] = bar(bars[-1].time, 100.0, 100.0)
    assert validate_series(Series(bars), Timeframe.M1).warnings == []


def test_gaps_split_into_weekend_and_intraday():
    fri = ts(2026, 11, 27, 22)
    bars = flat_bars(fri, 3600, 2) + flat_bars(ts(2026, 11, 30, 1), 3600, 3)  # weekend gap
    bars += flat_bars(ts(2026, 11, 30, 6), 3600, 2)  # 2h intraday gap
    rep = validate_series(Series(bars), Timeframe.H1)
    assert rep.weekend_gaps == 1 and rep.gap_count == 1 and rep.largest_gap_seconds == 2 * 3600


def test_empty_series_is_error():
    assert not validate_series(Series([]), Timeframe.M5).ok


# Scanner ------------------------------------------------------------------
def test_scanner_readiness_threshold_and_status_sequence():
    sc = TimeframeScanner(M36Parameters())
    assert sc.min_bars == 20  # max(20, 3+3+5)
    st = sc.status[Timeframe.M5]

    assert sc.scan_one(Timeframe.M5, Series(flat_bars(MON, 300, 19))) == 0
    assert not st.ready and st.status == "DATA LOADING"

    bars = flat_bars(MON, 300, 30)
    assert sc.scan_one(Timeframe.M5, Series(bars)) == 0
    assert st.ready and st.status == "INITIALIZED" and st.last_closed_bar == bars[-2].time

    assert sc.scan_one(Timeframe.M5, Series(bars)) == 0
    assert st.status == "SCANNING"

    bars2 = bars + flat_bars(bars[-1].time + 300, 300, 1)
    assert sc.scan_one(Timeframe.M5, Series(bars2)) == bars[-1].time
    assert st.status == "NEW CLOSED BAR" and st.forming_bar == bars2[-1].time


def test_scan_all_covers_nine_timeframes():
    sc = TimeframeScanner(M36Parameters())
    seen = []

    def rates(tf, count):
        seen.append((tf, count))
        return Series(flat_bars(MON - 30 * tf.seconds, tf.seconds, 30))

    sc.scan_all(rates)
    assert [tf for tf, _ in seen] == list(Timeframe)
    assert all(c == 500 for _, c in seen)
    assert all(s.ready for s in sc.status.values())
