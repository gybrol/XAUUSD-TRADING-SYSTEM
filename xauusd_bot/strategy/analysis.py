"""Per-timeframe closed-candle analysis: port of M36.1 lines 723-990.

* ``calculate_atr``                 CalculateATR (833-847): simple mean of true range,
                                    over ``period`` bars starting at ``start_shift`` (inclusive).
* ``analyze_one_timeframe``         AnalyzeOneTimeframe (737-831): last-bar displacement,
                                    last-bar range break ("BULLISH BOS"/"BEARISH BOS"),
                                    informational FVG and OTE. Runs for M1..H4 only.
* ``update_confirmed_structure``    UpdateConfirmedStructure (962-990): close beyond the
                                    latest confirmed pivot; feeds opposite-BOS invalidation.

Parity: D1, W1 and MN1 are never analysed (line 731), so their ``structure`` stays
"WAITING". This is defect D1 in the analysis report and is reproduced on purpose.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from ..config.trading_parameters import M36Parameters
from ..core.models import Timeframe
from ..core.series import Series


@dataclass(slots=True)
class TFAnalysis:
    """TFAnalysis struct (lines 109-144), initialised as in OnInit (303-344)."""

    structure: str = "WAITING"
    displacement: str = "WAITING"
    fvg: str = "NONE"
    fvg_upper: float = 0.0
    fvg_lower: float = 0.0
    fvg_time: int = 0
    ote: str = "UNAVAILABLE"
    ote_upper: float = 0.0
    ote_lower: float = 0.0
    last_analyzed_bar: int = 0
    displacement_time: int = 0
    structure_break_time: int = 0
    choch: str = "WAITING"
    setup_phase: str = "IDLE"
    candidate_active: bool = False
    candidate_bearish: bool = False
    candidate_sweep_time: int = 0
    candidate_sweep_confirmed_at: int = 0
    candidate_fvg_time: int = 0
    candidate_fvg_upper: float = 0.0
    candidate_fvg_lower: float = 0.0
    candidate_age: int = 0
    candidate_displacement_time: int = 0
    candidate_structure_time: int = 0
    candidate_last_processed_bar: int = 0
    candidate_rejection_time: int = 0
    candidate_id: str = ""
    candidate_sweep_id: str = ""
    candidate_source_level: str = ""
    candidate_liquidity_price: float = 0.0
    candidate_sweep_high: float = 0.0
    candidate_sweep_low: float = 0.0
    candidate_source_tf: Timeframe | None = None  # PERIOD_CURRENT in OnInit

    def to_dict(self) -> dict:
        d = asdict(self)
        d["candidate_source_tf"] = self.candidate_source_tf.value if self.candidate_source_tf else None
        return d


def calculate_atr(r: Series, copied: int, period: int, start_shift: int) -> float:
    """CalculateATR (833-847)."""
    if copied < start_shift + period + 1:
        return 0.0
    total = 0.0
    for i in range(start_shift, start_shift + period):
        prev_close = r[i + 1].close
        tr1 = r[i].high - r[i].low
        tr2 = abs(r[i].high - prev_close)
        tr3 = abs(r[i].low - prev_close)
        total += max(tr1, max(tr2, tr3))
    return total / period


def analyze_one_timeframe(a: TFAnalysis, r: Series, p: M36Parameters, point: float, tf_name: str, book) -> None:
    """AnalyzeOneTimeframe (737-831). ``r`` = CopyRates(tf, need); ``book`` = LogBook."""
    copied = len(r)
    if copied < p.atr_period + p.structure_lookback + 8:
        return
    if a.last_analyzed_bar == r[1].time:
        return
    a.last_analyzed_bar = r[1].time

    atr = calculate_atr(r, copied, p.atr_period, 1)
    if atr <= 0:
        return

    candle_range = r[1].high - r[1].low
    body = abs(r[1].close - r[1].open)
    body_ratio = body / candle_range if candle_range > 0 else 0.0

    a.displacement = "NO"
    if body >= atr * p.displacement_atr_multiple and body_ratio >= p.min_body_to_range:
        a.displacement = "BULLISH" if r[1].close > r[1].open else "BEARISH"
        a.displacement_time = r[1].time
        book.log_event(f"UNLINKED MARKET OBSERVATION: Displacement {a.displacement} on {tf_name} at {book.ts(r[1].time)}")

    prior_high, prior_low = float("-inf"), float("inf")
    end = min(copied - 1, p.structure_lookback + 1)
    for j in range(2, end + 1):
        prior_high = max(prior_high, r[j].high)
        prior_low = min(prior_low, r[j].low)

    if r[1].close > prior_high:
        a.structure = "BULLISH BOS"
        book.log_event(f"UNLINKED MARKET STRUCTURE OBSERVATION: Bullish structure break on {tf_name} "
            "(not a setup confirmation unless SETUP_ID log appears)")
    elif r[1].close < prior_low:
        a.structure = "BEARISH BOS"
        book.log_event(f"UNLINKED MARKET STRUCTURE OBSERVATION: Bearish structure break on {tf_name} "
            "(not a setup confirmation unless SETUP_ID log appears)")
    else:
        a.structure = "NO BREAK"

    a.fvg, a.fvg_upper, a.fvg_lower, a.fvg_time = "NONE", 0.0, 0.0, 0
    if r[1].low > r[3].high:
        if r[1].low - r[3].high >= point * 2.0:
            a.fvg, a.fvg_upper, a.fvg_lower, a.fvg_time = "BULLISH", r[1].low, r[3].high, r[1].time
    elif r[1].high < r[3].low:
        if r[3].low - r[1].high >= point * 2.0:
            a.fvg, a.fvg_upper, a.fvg_lower, a.fvg_time = "BEARISH", r[3].low, r[1].high, r[1].time
    if a.fvg != "NONE":
        book.log_event(f"UNLINKED MARKET OBSERVATION: {a.fvg} FVG on {tf_name} "
            f"[{book.px(a.fvg_lower)} - {book.px(a.fvg_upper)}]")

    _calculate_ote(a, r, copied, p)


def _calculate_ote(a: TFAnalysis, r: Series, copied: int, p: M36Parameters) -> None:
    """CalculateOTE (849-883). Informational only."""
    n = min(p.structure_lookback, copied - 3)
    hi, lo = float("-inf"), float("inf")
    for i in range(1, n + 1):
        hi = max(hi, r[i].high)
        lo = min(lo, r[i].low)
    if hi <= lo:
        a.ote = "UNAVAILABLE"
        return
    rng = hi - lo
    if r[1].close > lo + rng * 0.5:
        a.ote_lower, a.ote_upper, a.ote = hi - rng * 0.79, hi - rng * 0.62, "BULLISH ZONE"
    else:
        a.ote_lower, a.ote_upper, a.ote = lo + rng * 0.62, lo + rng * 0.79, "BEARISH ZONE"


def find_latest_confirmed_swing(r: Series, copied: int, want_high: bool, p: M36Parameters):
    """FindLatestConfirmedSwing (934-960). Returns (found, price, time)."""
    start = p.pivot_right_bars + 1
    finish = min(copied - p.pivot_left_bars - 1, p.swing_lookback)
    for i in range(start, finish + 1):
        pivot = True
        for j in range(1, p.pivot_left_bars + 1):
            if want_high and r[i].high <= r[i + j].high:
                pivot = False
            if not want_high and r[i].low >= r[i + j].low:
                pivot = False
        for j in range(1, p.pivot_right_bars + 1):
            if want_high and r[i].high <= r[i - j].high:
                pivot = False
            if not want_high and r[i].low >= r[i - j].low:
                pivot = False
        if pivot:
            return True, (r[i].high if want_high else r[i].low), r[i].time
    return False, 0.0, 0


def update_confirmed_structure(a: TFAnalysis, r: Series, p: M36Parameters) -> None:
    """UpdateConfirmedStructure (962-990)."""
    copied = len(r)
    has_high, swing_high, high_time = find_latest_confirmed_swing(r, copied, True, p)
    has_low, swing_low, low_time = find_latest_confirmed_swing(r, copied, False, p)
    a.choch = "NO CHoCH"
    a.structure_break_time = 0
    if not has_high or not has_low:
        return
    broke_high = r[1].close > swing_high and r[1].time > high_time
    broke_low = r[1].close < swing_low and r[1].time > low_time
    if broke_high:
        a.choch = "BULLISH STRUCTURE BREAK"
        a.structure_break_time = r[1].time
    elif broke_low:
        a.choch = "BEARISH STRUCTURE BREAK"
        a.structure_break_time = r[1].time


def htf_directional_priority(analysis: dict[Timeframe, TFAnalysis], p: M36Parameters) -> int:
    """GetHTFDirectionalPriority (1406-1426). +1 BUY, -1 SELL, 0 NEUTRAL.

    Parity: D1 and W1 ``structure`` is never computed (defect D1), so in practice
    only H1 (weight 1) and H4 (weight 2) can contribute.
    """
    if not p.use_htf_conflict_priority:
        return 0
    score = 0
    for tf, w in ((Timeframe.H1, 1), (Timeframe.H4, 2), (Timeframe.D1, 3), (Timeframe.W1, 4)):
        s = analysis[tf].structure
        if s == "BULLISH BOS":
            score += w
        elif s == "BEARISH BOS":
            score -= w
    if score >= 3:
        return 1
    if score <= -3:
        return -1
    return 0


def htf_priority_text(bias: int) -> str:
    """HTFPriorityText (1428-1434)."""
    return {1: "HTF PRIORITY: BUY", -1: "HTF PRIORITY: SELL"}.get(bias, "HTF PRIORITY: NEUTRAL")
