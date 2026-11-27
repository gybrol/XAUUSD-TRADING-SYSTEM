"""Human-readable explanations: port of QualityBreakdown (2406-2450) and
SetupDiagnostic (2509-2602).

Every active candidate gets:
  * a score line with each category against its maximum and the 70 minimum,
  * a NEXT line naming the first missing confirmation or the blocking gate,
  * a DETAIL line with the live measurement behind the current wait
    (last candle's body/ATR, distance to the FVG, wick/body ratio, risk reason).
"""

from __future__ import annotations

from ..core.models import TickSnapshot, Timeframe
from .analysis import calculate_atr
from .lifecycle import PHASE_REJECTION_CONFIRMED, body_or_minimum, find_post_sweep_displacement
from .logbook import mql_time
from .quality import QualityContext, ScoreBreakdown


def next_step_text(ctx: QualityContext, tf: Timeframe, final_score: int) -> str:
    a = ctx.analysis[tf]
    rp = ctx.risk[tf]
    if a.candidate_displacement_time == 0:
        return f"NEXT: {'BEARISH' if a.candidate_bearish else 'BULLISH'} DISPLACEMENT ON CLOSED CANDLE"
    if a.candidate_structure_time == 0:
        return "NEXT: CLOSED-CANDLE STRUCTURE BREAK"
    if a.candidate_fvg_time == 0:
        return "NEXT: VALID POST-STRUCTURE FVG"
    if a.candidate_rejection_time == 0:
        return "NEXT: FVG RETRACEMENT AND REJECTION"
    if not rp.valid:
        return "NEXT: RISK / STOP / TARGET VALIDATION"
    if final_score < ctx.p.minimum_quality_score:
        return "NEXT: QUALITY SCORE BELOW ENTRY THRESHOLD"
    return "NEXT: ALL CONFIRMATIONS PASSED - VALIDATION ONLY"


def quality_breakdown(ctx: QualityContext, tf: Timeframe, b: ScoreBreakdown) -> str:
    """QualityBreakdown (2406-2450), same layout as the EA dashboard."""
    a = ctx.analysis[tf]
    if not a.candidate_active:
        return "QUALITY DETAIL: no active candidate"
    return (
        f"SCORE /100: HTF {b.htf}/10 | LIQ {b.liquidity}/15 | SWEEP {b.sweep}/15 | DISP {b.displacement}/15"
        f" | STRUCT {b.structure}/15 | FVG {b.fvg}/10 | RETEST {b.retracement}/10 | REJECT {b.rejection}/5"
        f" | RR {b.reward_risk}/5 | MIN {ctx.p.minimum_quality_score}/100\n" + next_step_text(ctx, tf, b.final)
    )


def setup_diagnostic(ctx: QualityContext, tf: Timeframe, tick: TickSnapshot | None, point: float,
                     digits: int) -> str:
    """SetupDiagnostic (2509-2602)."""
    p = ctx.p
    a = ctx.analysis[tf]
    phase = a.setup_phase
    r = ctx.market.rates(tf, max(p.atr_period + 5, 40))
    copied = len(r)
    if copied < 5:
        return f"DETAIL: BLOCKED - insufficient {tf.value} candle history"
    px = lambda v: f"{v:.{digits}f}"  # noqa: E731

    shift = ctx.market.bar_shift(tf, a.candidate_sweep_time)
    remaining = p.setup_expiry_bars - shift
    age_text = f"AGE {max(0, shift)}/{p.setup_expiry_bars} bars; remaining {max(0, remaining)}"

    if phase == "WAIT POST-SWEEP DISPLACEMENT":
        found, q_time, body_atr, body_ratio, scan_reason = find_post_sweep_displacement(
            a, tf, r, ctx.market, p, tf.value)
        if found:
            return (f"DISP FOUND IN HISTORY - ENGINE UPDATE PENDING | {mql_time(q_time)} | ATR {body_atr:.2f} | "
                    f"BODY {body_ratio:.2f} | {age_text}")
        atr = calculate_atr(r, copied, p.atr_period, 1)
        body = abs(r[1].close - r[1].open)
        rng = max(r[1].high - r[1].low, point)
        last_body_atr = body / atr if atr > 0 else 0.0
        last_body_ratio = body / rng
        direction_ok = r[1].close < r[1].open if a.candidate_bearish else r[1].close > r[1].open
        if not direction_ok:
            blocker = "DIRECTION"
        elif atr <= 0:
            blocker = "ATR UNAVAILABLE"
        elif last_body_atr < p.displacement_atr_multiple:
            blocker = "ATR SIZE"
        elif last_body_ratio < p.min_body_to_range:
            blocker = "BODY QUALITY"
        else:
            blocker = scan_reason
        return (f"DISP WAIT - {blocker} | LAST ATR {last_body_atr:.2f}/{p.displacement_atr_multiple:.2f} | "
                f"BODY {last_body_ratio:.2f}/{p.min_body_to_range:.2f} | {max(0, remaining)} bars left")

    if phase == "WAIT POST-DISPLACEMENT STRUCTURE":
        return (f"DETAIL: displacement confirmed; waiting for a closed-candle "
                f"{'BEARISH' if a.candidate_bearish else 'BULLISH'} break of the prior structure | {age_text}")

    if phase == "STRUCTURE CONFIRMED - WAIT FVG":
        return ("DETAIL: structure confirmed; no qualifying 3-candle FVG formed after sweep + displacement + "
                f"structure yet | {age_text}")

    if phase in ("WAIT FVG RETRACEMENT", "FVG FOUND - WAIT RETRACEMENT"):
        price = 0.0
        if tick is not None:
            price = tick.bid if a.candidate_bearish else tick.ask
        if price > a.candidate_fvg_upper:
            dist = price - a.candidate_fvg_upper
        elif price < a.candidate_fvg_lower:
            dist = a.candidate_fvg_lower - price
        else:
            dist = 0.0
        return (f"DETAIL: FVG [{px(a.candidate_fvg_lower)} - {px(a.candidate_fvg_upper)}] | current price "
                f"{px(price)} | distance to zone {px(dist)} | {age_text}")

    if phase == "FVG TOUCHED - WAIT REJECTION":
        body = body_or_minimum(r[1], point)
        if a.candidate_bearish:
            wick = r[1].high - max(r[1].open, r[1].close)
        else:
            wick = min(r[1].open, r[1].close) - r[1].low
        return (f"DETAIL: zone touched; rejection wick/body {wick / body:.2f} / required "
                f"{p.rejection_wick_body_ratio:.2f} with a {'bearish' if a.candidate_bearish else 'bullish'} "
                f"close | {age_text}")

    if phase == PHASE_REJECTION_CONFIRMED:
        return f"DETAIL: rejection confirmed; risk engine result: {ctx.risk[tf].reason}"

    return f"DETAIL: {phase} | {age_text}"
