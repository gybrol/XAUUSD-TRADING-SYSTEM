"""Quality scoring and timeframe selection: port of M36.1 lines 2196-2507.

Score (0-100) = HTF 10 + liquidity 15 + sweep 15 + displacement 15 + structure 15
              + FVG 10 + retracement 10 + rejection 5 + reward/risk 5.
The nine maxima add up to 100 (analysis report, section 4).

Then, exactly as CalculateSetupQuality (2383-2404):
  * an M1 candidate scores 0 unless an M5 or M15 candidate in the same direction has
    structure confirmed (HasHigherTimeframeParent);
  * any candidate scores 0 while an opposite-direction candidate is active on another
    entry timeframe (HasOpposingActiveSetup).

SelectBestQualityTimeframe (2452-2507) picks the best developing candidate for
display and, separately, the best *ready* candidate: not M1, rejection confirmed,
risk preview valid, score >= InpMinimumQualityScore. Ties go to M5 > M15 > M30 > M1.

Until the Phase 4 risk engine exists, every risk preview is invalid, so reward/risk
scores 0 and no candidate can become READY. This is stated on the dashboards.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..config.defect_fixes import NONE, DefectFixes
from ..config.trading_parameters import M36Parameters
from ..core.models import ALL_TIMEFRAMES, Timeframe
from .analysis import TFAnalysis, calculate_atr, htf_directional_priority
from .lifecycle import ENTRY_TIMEFRAMES, PHASE_REJECTION_CONFIRMED, RiskPreview
from .market_view import MarketView
from .sweeps import SweepEvent, source_points

QUALITY_AUDIT_COUNT = 6  # line 189

TIMEFRAME_PREFERENCE = {Timeframe.M5: 35, Timeframe.M15: 32, Timeframe.M30: 25, Timeframe.M1: 10}  # 2199-2207


def timeframe_preference_score(tf: Timeframe) -> int:
    return TIMEFRAME_PREFERENCE.get(tf, 0)


@dataclass(slots=True)
class ScoreBreakdown:
    htf: int = 0
    liquidity: int = 0
    sweep: int = 0
    displacement: int = 0
    structure: int = 0
    fvg: int = 0
    retracement: int = 0
    rejection: int = 0
    reward_risk: int = 0
    raw_total: int = 0
    final: int = 0
    zero_reason: str = ""  # why the final score was forced to 0, if it was

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__slots__}


class QualityContext:
    """Everything the scoring functions read, for one cycle."""

    def __init__(self, params: M36Parameters, analysis: dict[Timeframe, TFAnalysis],
                 risk: dict[Timeframe, RiskPreview], sweeps: list[SweepEvent], market: MarketView,
                 fixes: DefectFixes = NONE):
        self.p = params
        self.fixes = fixes
        self.analysis = analysis
        self.risk = risk
        self.sweeps = sweeps
        self.market = market

    # Individual categories ---------------------------------------------
    def liquidity_points(self, tf: Timeframe) -> int:
        """LiquidityQualityPoints (2240-2248): substring match on the source level name."""
        return source_points(self.analysis[tf].candidate_source_level)

    def sweep_points(self, tf: Timeframe) -> int:
        """SweepQualityPoints (2250-2283): first event with the candidate's sweep ID."""
        a = self.analysis[tf]
        if not a.candidate_active:
            return 0
        level = a.candidate_liquidity_price
        for s in self.sweeps:
            if s.event_id != a.candidate_sweep_id:
                continue
            if a.candidate_bearish:
                penetration = s.candle_high - level
                reclaim = level - s.candle_close
            else:
                penetration = level - s.candle_low
                reclaim = s.candle_close - level
            break
        else:
            return 0
        if penetration <= 0.0 or reclaim <= 0.0:
            return 0
        ratio = reclaim / (penetration + reclaim)
        points = 8
        if ratio >= 0.75:
            points += 7
        elif ratio >= 0.50:
            points += 5
        elif ratio >= 0.25:
            points += 3
        return min(15, points)

    def _rates_80(self, tf: Timeframe):
        return self.market.rates(tf, max(self.p.atr_period + 10, 80))

    def displacement_points(self, tf: Timeframe) -> int:
        """DisplacementQualityPoints (2285-2312). Returns 8 when data is short (as the EA)."""
        stamp = self.analysis[tf].candidate_displacement_time
        if stamp <= 0:
            return 0
        rates = self._rates_80(tf)
        copied = len(rates)
        if copied < self.p.atr_period + 5:
            return 8
        shift = self.market.bar_shift(tf, stamp)
        if shift < 1 or shift + self.p.atr_period >= copied:
            return 8
        atr = calculate_atr(rates, copied, self.p.atr_period, shift)
        rng = rates[shift].high - rates[shift].low
        if atr <= 0 or rng <= 0:
            return 8
        body = abs(rates[shift].close - rates[shift].open)
        body_atr = body / atr
        body_ratio = body / rng
        points = 8
        if body_atr >= 1.50:
            points += 4
        elif body_atr >= self.p.displacement_atr_multiple:
            points += 2
        if body_ratio >= 0.75:
            points += 3
        elif body_ratio >= self.p.min_body_to_range:
            points += 1
        return min(15, points)

    def structure_points(self, tf: Timeframe) -> int:
        """StructureQualityPoints (2314-2328)."""
        a = self.analysis[tf]
        if a.candidate_displacement_time <= 0 or a.candidate_structure_time <= a.candidate_displacement_time:
            return 0
        d_shift = self.market.bar_shift(tf, a.candidate_displacement_time)
        s_shift = self.market.bar_shift(tf, a.candidate_structure_time)
        if d_shift < 1 or s_shift < 1 or s_shift >= d_shift:
            return 10
        return 15 if d_shift - s_shift <= 3 else 12

    def fvg_points(self, tf: Timeframe) -> int:
        """FVGQualityPoints (2330-2348). Returns 6 when data is short (as the EA)."""
        a = self.analysis[tf]
        if a.candidate_fvg_time <= 0:
            return 0
        size = a.candidate_fvg_upper - a.candidate_fvg_lower
        if size <= 0:
            return 0
        rates = self._rates_80(tf)
        copied = len(rates)
        if copied < self.p.atr_period + 5:
            return 6
        shift = self.market.bar_shift(tf, a.candidate_fvg_time)
        if shift < 1 or shift + self.p.atr_period >= copied:
            return 6
        atr = calculate_atr(rates, copied, self.p.atr_period, shift)
        if atr <= 0:
            return 6
        return 10 if size >= atr * 0.15 else 6

    def htf_points(self, tf: Timeframe) -> int:
        """HTFAlignmentPoints (2350-2357)."""
        bias = htf_directional_priority(self.analysis, self.p)
        if bias == 0:
            return 5
        bearish = self.analysis[tf].candidate_bearish
        aligned = (bias < 0 and bearish) or (bias > 0 and not bearish)
        return 10 if aligned else 0

    def retracement_points(self, tf: Timeframe) -> int:
        """RetracementPoints (2359-2366)."""
        phase = self.analysis[tf].setup_phase
        return 10 if phase in ("FVG TOUCHED - WAIT REJECTION", PHASE_REJECTION_CONFIRMED) else 0

    def rejection_points(self, tf: Timeframe) -> int:
        """RejectionPoints (2368-2371)."""
        return 5 if self.analysis[tf].candidate_rejection_time > 0 else 0

    def reward_risk_points(self, tf: Timeframe) -> int:
        """RewardRiskPoints (2373-2381). Needs a valid risk preview (Phase 4)."""
        if not self.risk[tf].valid:
            return 0
        reward_risk = self.risk[tf].reward_risk
        if reward_risk >= 3.0:
            return 5
        if reward_risk >= 2.5:
            return 4
        if reward_risk >= self.p.min_reward_risk:
            return 3
        return 0

    # Rules -------------------------------------------------------------
    def has_higher_timeframe_parent(self, tf: Timeframe) -> bool:
        """HasHigherTimeframeParent (2221-2235): M5 or M15, same direction, structure confirmed."""
        direction = self.analysis[tf].candidate_bearish
        for parent in (Timeframe.M5, Timeframe.M15):
            pa = self.analysis[parent]
            if pa.candidate_active and pa.candidate_bearish == direction and pa.candidate_structure_time > 0:
                return True
        return False

    def has_opposing_active_setup(self, tf: Timeframe) -> bool:
        """HasOpposingActiveSetup (1493-1512).

        With the D6 switch on, an M1 candidate is not counted against M5/M15/M30.
        """
        a = self.analysis[tf]
        if not a.candidate_active:
            return False
        skip_m1 = self.fixes.d6_m1_does_not_block_entry_timeframes and tf != Timeframe.M1
        for other in ENTRY_TIMEFRAMES:
            if other == tf or (skip_m1 and other == Timeframe.M1):
                continue
            o = self.analysis[other]
            if o.candidate_active and o.candidate_bearish != a.candidate_bearish:
                return True
        return False

    def score(self, tf: Timeframe) -> ScoreBreakdown:
        """CalculateSetupQuality (2383-2404), returned with its breakdown."""
        b = ScoreBreakdown()
        if not self.analysis[tf].candidate_active:
            return b
        b.liquidity = self.liquidity_points(tf)
        b.sweep = self.sweep_points(tf)
        b.displacement = self.displacement_points(tf)
        b.structure = self.structure_points(tf)
        b.fvg = self.fvg_points(tf)
        b.retracement = self.retracement_points(tf)
        b.rejection = self.rejection_points(tf)
        b.htf = self.htf_points(tf)
        b.reward_risk = self.reward_risk_points(tf)
        b.raw_total = (b.liquidity + b.sweep + b.displacement + b.structure + b.fvg + b.retracement
                       + b.rejection + b.htf + b.reward_risk)
        if tf == Timeframe.M1 and not self.has_higher_timeframe_parent(tf):
            b.zero_reason = "M1 REFINEMENT ONLY: NO SAME-DIRECTION M5/M15 SETUP WITH CONFIRMED STRUCTURE"
            return b
        if self.has_opposing_active_setup(tf):
            b.zero_reason = "SYMBOL-WIDE DIRECTION CONFLICT: OPPOSITE SETUP ACTIVE ON ANOTHER TIMEFRAME"
            return b
        b.final = max(0, min(100, b.raw_total))
        return b


@dataclass(slots=True)
class Selection:
    best: Timeframe | None = None
    ready: Timeframe | None = None
    reason: str = "NO QUALIFIED CANDIDATE"
    scores: dict[Timeframe, ScoreBreakdown] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "best": self.best.value if self.best else None,
            "ready": self.ready.value if self.ready else None,
            "reason": self.reason,
        }


class QualityAudit:
    """RecordQualityAudit (194-211): last 6 score changes of active candidates."""

    def __init__(self, on_record=None):
        self.last_scores: dict[Timeframe, int] = {tf: -1 for tf in ALL_TIMEFRAMES}
        self.lines: list[str] = []
        self.on_record = on_record  # optional callable(tf, line); the EA keeps the lines on screen only

    def record(self, tf: Timeframe, a: TFAnalysis, score: int) -> str | None:
        if not a.candidate_active:
            self.last_scores[tf] = -1
            return None
        if self.last_scores[tf] == score:
            return None
        self.last_scores[tf] = score
        item = f"{tf.value} {'SELL' if a.candidate_bearish else 'BUY'} {score}/100 | {a.setup_phase}"
        if len(item) > 125:
            item = item[:122] + "..."
        self.lines.insert(0, item)
        del self.lines[QUALITY_AUDIT_COUNT:]
        if self.on_record:
            self.on_record(tf, item)
        return item


def select_best_quality_timeframe(ctx: QualityContext, audit: QualityAudit) -> Selection:
    """SelectBestQualityTimeframe (2452-2507)."""
    sel = Selection(reason="NO ACTIVE ENTRY CANDIDATE")
    best_score, ready_score = -1, -1
    for tf in ALL_TIMEFRAMES:
        b = ctx.score(tf)
        sel.scores[tf] = b
        score = b.final
        a = ctx.analysis[tf]
        audit.record(tf, a, score)
        best_pref = timeframe_preference_score(sel.best) if sel.best is not None else -1
        if score > best_score or (score == best_score and score > 0 and timeframe_preference_score(tf) > best_pref):
            best_score = score
            sel.best = tf

        if tf == Timeframe.M1 or not a.candidate_active:
            continue
        fully_confirmed = a.candidate_rejection_time > 0 and a.setup_phase == PHASE_REJECTION_CONFIRMED
        if not fully_confirmed or not ctx.risk[tf].valid or score < ctx.p.minimum_quality_score:
            continue
        ready_pref = timeframe_preference_score(sel.ready) if sel.ready is not None else -1
        if score > ready_score or (score == ready_score and timeframe_preference_score(tf) > ready_pref):
            ready_score = score
            sel.ready = tf

    if sel.ready is not None:
        sel.reason = (f"READY: {sel.ready.value} | QUALITY {sel.scores[sel.ready].final}/100 | "
                      "RISK CHECK PASSED")
    elif sel.best is not None and sel.scores[sel.best].final > 0:
        sel.reason = (f"BEST DEVELOPING: {sel.best.value} | QUALITY {sel.scores[sel.best].final}/100 | "
                      "WAITING FOR FULL CONFIRMATION")
    else:
        sel.reason = "NO QUALIFIED CANDIDATE - KEEP SCANNING"
    return sel
