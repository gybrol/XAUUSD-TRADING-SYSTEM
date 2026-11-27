"""One consistent view of all nine timeframes for a single engine cycle.

M36.1 calls CopyRates and iBarShift many times per timer cycle. In Python each
timeframe is fetched once per cycle and every lookup is served from that copy:

* ``rates(tf, count)`` behaves like ``CopyRates(symbol, tf, 0, count)``: the newest
  ``count`` bars, newest first, shift 0 = forming bar.
* ``bar_shift(tf, time)`` behaves like ``iBarShift(symbol, tf, time, false)``.

Parity note: iBarShift in MQL5 searches the terminal's whole history. Here it
searches the bars loaded this cycle (at least ``InpBarsToLoad`` = 500). For a time
older than the loaded bars it returns ``len(series)``, a shift beyond every
expiry limit in M36.1 (3, 20, 30 bars), so the outcome (expired) is the same;
only the shift number printed in an expiry log line can differ.
"""

from __future__ import annotations

from collections.abc import Callable

from ..core.models import ALL_TIMEFRAMES, Timeframe
from ..core.series import Series


class MarketView:
    def __init__(self, series_by_tf: dict[Timeframe, Series]):
        self._series = series_by_tf

    @classmethod
    def load(cls, fetch: Callable[[Timeframe, int], Series], count: int) -> "MarketView":
        return cls({tf: fetch(tf, count) for tf in ALL_TIMEFRAMES})

    def full(self, tf: Timeframe) -> Series:
        return self._series.get(tf, Series(()))

    def rates(self, tf: Timeframe, count: int) -> Series:
        s = self.full(tf)
        if count >= len(s):
            return s
        return Series(s.oldest_first()[len(s) - count:])

    def bar_shift(self, tf: Timeframe, time: int) -> int:
        s = self.full(tf)
        if not len(s):
            return -1
        if time < s[len(s) - 1].time:
            return len(s)
        return s.bar_shift(time, exact=False)


def load_count(params) -> int:
    """Bars to fetch per timeframe so every M36.1 CopyRates call can be served."""
    return max(
        params.bars_to_load,
        100,  # UpdateSetupCandidates line 1118
        params.structure_lookback + params.atr_period + 20,  # AnalyzeOneTimeframe line 740
        params.swing_lookback + params.swing_left_bars + params.swing_right_bars + 5,
        params.atr_period + 10,
        80,  # scoring helpers lines 2293, 2340
    )
