"""Nine-timeframe scanner: port of ScanAllTimeframes / ScanOneTimeframe (lines 387-427).

The scanner runs on every timer cycle for M1..MN1 regardless of any chart, exactly
as M36.1 does. It also attaches the candle-validation report.
"""

from __future__ import annotations

from collections.abc import Callable

from ..config.trading_parameters import M36Parameters
from ..core.models import ALL_TIMEFRAMES, Timeframe, TimeframeStatus
from ..core.series import Series
from .candle_validation import ValidationReport, validate_series

RatesFn = Callable[[Timeframe, int], Series]


class TimeframeScanner:
    def __init__(self, params: M36Parameters, validate: bool = True):
        self.params = params
        self.validate = validate  # backtests skip the (report-only) candle validation for speed
        self.status: dict[Timeframe, TimeframeStatus] = {tf: TimeframeStatus(tf) for tf in ALL_TIMEFRAMES}
        self.validation: dict[Timeframe, ValidationReport] = {}
        self.scan_count = 0

    @property
    def min_bars(self) -> int:
        # line 401: MathMax(20, InpSwingLeftBars + InpSwingRightBars + 5)
        return max(20, self.params.swing_left_bars + self.params.swing_right_bars + 5)

    def scan_all(self, rates: RatesFn) -> list[tuple[Timeframe, int]]:
        """Scan every TF. Returns [(tf, closed_bar_time)] for TFs with a new closed bar."""
        new_bars = []
        for tf in ALL_TIMEFRAMES:
            t = self.scan_one(tf, rates(tf, self.params.bars_to_load))
            if t:
                new_bars.append((tf, t))
        self.scan_count += 1
        return new_bars

    def scan_one(self, tf: Timeframe, rates: Series) -> int:
        st = self.status[tf]
        copied = len(rates)
        st.bars_available = copied
        if copied < self.min_bars:
            st.ready = False
            st.status = "DATA LOADING"
            st.validation_issues = []
            return 0

        if self.validate:
            report = validate_series(rates, tf)
            self.validation[tf] = report
            st.validation_issues = report.issues()

        closed_time = rates[1].time
        st.ready = True
        st.last_closed_close = rates[1].close
        st.forming_bar = rates[0].time
        st.status = "SCANNING"
        if st.last_closed_bar == 0:
            st.last_closed_bar = closed_time
            st.status = "INITIALIZED"
            return 0
        if closed_time > st.last_closed_bar:
            st.last_closed_bar = closed_time
            st.status = "NEW CLOSED BAR"
            return closed_time
        return 0
