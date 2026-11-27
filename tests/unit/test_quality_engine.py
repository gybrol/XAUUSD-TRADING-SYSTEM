"""Phase 3: quality score, timeframe ranking, audit and diagnostics (M36.1 lines 194-211, 2196-2602)."""

from _scenario import Scenario, run_bearish_m5_setup

from xauusd_bot.config.trading_parameters import M36Parameters
from xauusd_bot.core.models import ALL_TIMEFRAMES, TickSnapshot, Timeframe
from xauusd_bot.strategy.analysis import TFAnalysis
from xauusd_bot.strategy.lifecycle import PHASE_REJECTION_CONFIRMED, BROKER_STATE_UNAVAILABLE, RiskPreview
from xauusd_bot.strategy.quality import (
    QualityAudit,
    QualityContext,
    ScoreBreakdown,
    select_best_quality_timeframe,
    timeframe_preference_score,
)

M1, M5, M15, M30 = Timeframe.M1, Timeframe.M5, Timeframe.M15, Timeframe.M30


def bare_context(params: M36Parameters | None = None) -> QualityContext:
    analysis = {tf: TFAnalysis() for tf in ALL_TIMEFRAMES}
    risk = {tf: RiskPreview() for tf in ALL_TIMEFRAMES}
    return QualityContext(params or M36Parameters(), analysis, risk, [], market=None)


def activate(ctx: QualityContext, tf: Timeframe, bearish: bool, source: str = "PDH", structure_time: int = 0):
    a = ctx.analysis[tf]
    a.candidate_active = True
    a.candidate_bearish = bearish
    a.candidate_source_level = source
    a.candidate_structure_time = structure_time
    a.setup_phase = "WAIT POST-SWEEP DISPLACEMENT"
    return a


class FixedScores(QualityContext):
    """Context whose scores are given directly, to test the ranking on its own."""

    def __init__(self, scores: dict[Timeframe, int], confirmed=(), valid_risk=()):
        base = bare_context()
        super().__init__(base.p, base.analysis, base.risk, [], None)
        self.fixed = scores
        for tf in scores:
            a = activate(self, tf, True)
            if tf in confirmed:
                a.setup_phase = PHASE_REJECTION_CONFIRMED
                a.candidate_rejection_time = 1
            self.risk[tf].valid = tf in valid_risk

    def score(self, tf):
        return ScoreBreakdown(final=self.fixed.get(tf, 0))


# --- Score of a real setup -------------------------------------------------
def test_bearish_m5_setup_score_breakdown():
    sc = Scenario()
    run_bearish_m5_setup(sc)
    b = sc.strategy.selection.scores[M5]
    # PDH 15; sweep: penetration 0.5, reclaim 0.4, ratio 0.44 -> 8+3; displacement body 1.9 >= 1.5 ATR and
    # body/range 0.90 -> 8+4+3; structure one bar after displacement -> 15; FVG 0.5 >= 0.15 ATR -> 10;
    # retest 10; rejection 5; HTF neutral (no H1/H4 structure) 5; reward/risk 0 until the Phase 4 risk engine.
    assert (b.liquidity, b.sweep, b.displacement, b.structure, b.fvg) == (15, 11, 15, 15, 10)
    assert (b.retracement, b.rejection, b.htf, b.reward_risk) == (10, 5, 5, 0)
    assert b.raw_total == b.final == 86 and b.zero_reason == ""


def test_score_above_threshold_is_not_ready_without_risk_engine():
    sc = Scenario()
    run_bearish_m5_setup(sc)
    sel = sc.strategy.selection
    assert sel.scores[M5].final >= sc.params.minimum_quality_score
    assert sel.best == M5 and sel.ready is None
    assert sel.reason == "BEST DEVELOPING: M5 | QUALITY 86/100 | WAITING FOR FULL CONFIRMATION"
    assert sc.strategy.risk[M5].reason == BROKER_STATE_UNAVAILABLE


def test_ready_when_risk_preview_valid():
    sc = Scenario()
    run_bearish_m5_setup(sc)
    rp = sc.strategy.risk[M5]
    rp.valid, rp.reward_risk = True, 3.0
    sel = select_best_quality_timeframe(sc.strategy.context(sc.market()), QualityAudit())
    assert sel.scores[M5].reward_risk == 5 and sel.scores[M5].final == 91
    assert sel.ready == M5
    assert sel.reason == "READY: M5 | QUALITY 91/100 | RISK CHECK PASSED"


def test_reward_risk_points_bands():
    ctx = bare_context()
    rp = ctx.risk[M5]
    rp.valid = True
    for rr, pts in ((3.0, 5), (2.7, 4), (2.0, 3), (1.99, 0)):
        rp.reward_risk = rr
        assert ctx.reward_risk_points(M5) == pts
    rp.valid = False
    rp.reward_risk = 5.0
    assert ctx.reward_risk_points(M5) == 0


def test_liquidity_points_by_source_name():
    ctx = bare_context()
    for source, pts in (("PDH", 15), ("PDL", 15), ("ASIAN HIGH", 13), ("H1 SWING LOW", 11),
                        ("M15 SWING HIGH", 8), ("H4 SWING HIGH", 0)):
        ctx.analysis[M5].candidate_source_level = source
        assert ctx.liquidity_points(M5) == pts, source


def test_score_progression_through_the_audit():
    sc = Scenario()
    run_bearish_m5_setup(sc)
    assert sc.strategy.audit.lines == [
        "M5 SELL 86/100 | REJECTION CONFIRMED - WAIT RISK ENGINE",
        "M5 SELL 71/100 | FVG FOUND - WAIT RETRACEMENT",
        "M5 SELL 61/100 | STRUCTURE CONFIRMED - WAIT FVG",
        "M5 SELL 46/100 | WAIT POST-DISPLACEMENT STRUCTURE",
        "M5 SELL 31/100 | WAIT POST-SWEEP DISPLACEMENT",
    ]
    quality_events = [m for cat, _, m in sc.events if cat == "QUALITY"]
    assert quality_events[-1] == "QUALITY | M5 SELL 86/100 | REJECTION CONFIRMED - WAIT RISK ENGINE"
    assert len(quality_events) == 5


# --- Rules that force 0 ----------------------------------------------------
def test_m1_needs_same_direction_parent_with_structure():
    ctx = bare_context()
    activate(ctx, M1, bearish=True)
    b = ctx.score(M1)
    assert b.raw_total == 20 and b.final == 0  # PDH 15 + HTF neutral 5
    assert b.zero_reason.startswith("M1 REFINEMENT ONLY")

    activate(ctx, M5, bearish=True)  # parent without structure: still 0
    assert ctx.score(M1).final == 0
    ctx.analysis[M5].candidate_structure_time = 1
    assert ctx.score(M1).final == 20

    ctx.analysis[M5].candidate_active = False
    activate(ctx, M15, bearish=False, structure_time=1)  # opposite-direction parent does not count
    assert ctx.score(M1).zero_reason  # zero either way


def test_opposing_active_setup_zeroes_both_sides():
    ctx = bare_context()
    activate(ctx, M5, bearish=True)
    activate(ctx, M30, bearish=False)
    for tf in (M5, M30):
        b = ctx.score(tf)
        assert b.raw_total > 0 and b.final == 0
        assert b.zero_reason.startswith("SYMBOL-WIDE DIRECTION CONFLICT")


def test_inactive_candidate_scores_zero_without_reason():
    b = bare_context().score(M5)
    assert b.final == 0 and b.raw_total == 0 and b.zero_reason == ""


# --- Ranking ---------------------------------------------------------------
def test_timeframe_preference_values():
    assert [timeframe_preference_score(tf) for tf in (M5, M15, M30, M1, Timeframe.H1)] == [35, 32, 25, 10, 0]


def test_best_tie_goes_to_preferred_timeframe():
    sel = select_best_quality_timeframe(FixedScores({M1: 50, M5: 50, M15: 50}), QualityAudit())
    assert sel.best == M5
    sel = select_best_quality_timeframe(FixedScores({M1: 50, M30: 50}), QualityAudit())
    assert sel.best == M30
    sel = select_best_quality_timeframe(FixedScores({M5: 40, M15: 60}), QualityAudit())
    assert sel.best == M15  # a higher score beats preference


def test_ready_needs_confirmation_risk_and_threshold_and_never_m1():
    every = (M1, M5, M15, M30)
    sel = select_best_quality_timeframe(FixedScores({M1: 95, M15: 80, M30: 80}, every, every), QualityAudit())
    assert sel.ready == M15 and sel.best == M1
    assert sel.reason == "READY: M15 | QUALITY 80/100 | RISK CHECK PASSED"

    sel = select_best_quality_timeframe(FixedScores({M5: 69}, every, every), QualityAudit())
    assert sel.ready is None  # below InpMinimumQualityScore 70
    sel = select_best_quality_timeframe(FixedScores({M5: 90}, (), every), QualityAudit())
    assert sel.ready is None  # not fully confirmed
    sel = select_best_quality_timeframe(FixedScores({M5: 90}, every, ()), QualityAudit())
    assert sel.ready is None  # risk preview invalid


def test_no_candidate_reason():
    sel = select_best_quality_timeframe(bare_context(), QualityAudit())
    assert sel.ready is None and sel.reason == "NO QUALIFIED CANDIDATE - KEEP SCANNING"
    assert sel.best == M1  # as the EA: the first timeframe wins a 0-0 tie, but the reason ignores it


# --- Audit -----------------------------------------------------------------
def test_audit_records_changes_only_and_keeps_six():
    audit = QualityAudit()
    a = TFAnalysis()
    a.candidate_active, a.candidate_bearish, a.setup_phase = True, False, "WAIT FVG RETRACEMENT"
    assert audit.record(M5, a, 40) == "M5 BUY 40/100 | WAIT FVG RETRACEMENT"
    assert audit.record(M5, a, 40) is None
    for score in range(41, 49):
        audit.record(M5, a, score)
    assert len(audit.lines) == 6 and audit.lines[0].startswith("M5 BUY 48/100")

    a.candidate_active = False
    assert audit.record(M5, a, 48) is None
    a.candidate_active = True
    assert audit.record(M5, a, 48) is not None  # re-recorded after the candidate went inactive


def test_audit_truncates_long_lines():
    audit = QualityAudit()
    a = TFAnalysis()
    a.candidate_active, a.setup_phase = True, "X" * 200
    line = audit.record(M15, a, 10)
    assert len(line) == 125 and line.endswith("...")


# --- Diagnostics -----------------------------------------------------------
def test_snapshot_carries_scores_and_explanations():
    sc = Scenario()
    run_bearish_m5_setup(sc)
    snap = sc.strategy.snapshot()
    assert snap["selection"]["best"] == "M5" and snap["selection"]["ready"] is None
    assert snap["minimum_quality_score"] == 70
    assert snap["quality_audit"][0].startswith("M5 SELL 86/100")
    row = next(c for c in snap["candidates"] if c["active"])
    assert row["quality"]["final"] == 86
    assert row["quality_text"] == (
        "SCORE /100: HTF 5/10 | LIQ 15/15 | SWEEP 11/15 | DISP 15/15 | STRUCT 15/15 | FVG 10/10 | "
        "RETEST 10/10 | REJECT 5/5 | RR 0/5 | MIN 70/100\nNEXT: RISK / STOP / TARGET VALIDATION")
    assert row["diagnostic"] == f"DETAIL: rejection confirmed; risk engine result: {BROKER_STATE_UNAVAILABLE}"


def test_diagnostic_while_waiting_for_displacement():
    sc = Scenario()
    sc.step()
    sc.close_bar(M5, 100.0, 101.5, 99.8, 100.6)  # sweep candle closes bullish
    sc.step()
    row = next(c for c in sc.strategy.snapshot()["candidates"] if c["active"])
    assert row["diagnostic"] == "DISP WAIT - DIRECTION | LAST ATR 0.57/1.20 | BODY 0.35/0.65 | 19 bars left"
    assert row["next_step"] == "NEXT: BEARISH DISPLACEMENT ON CLOSED CANDLE"


def test_diagnostic_distance_to_fvg_uses_bid_for_sells():
    sc = Scenario()
    sc.step()
    for bar in ((100.0, 101.5, 99.8, 100.6), (100.5, 100.6, 98.5, 98.6), (98.6, 98.7, 97.6, 97.8),
                (97.8, 98.0, 97.0, 97.2)):
        sc.close_bar(M5, *bar)
        sc.step()
    tick = TickSnapshot(time=0, time_msc=0, bid=97.5, ask=97.7)
    row = next(c for c in sc.strategy.snapshot(tick=tick)["candidates"] if c["active"])
    assert row["diagnostic"] == ("DETAIL: FVG [98.000 - 98.500] | current price 97.500 | "
                                 "distance to zone 0.500 | AGE 4/20 bars; remaining 16")


# --- Dashboard rows (shared by web and desktop) ----------------------------
def test_dashboard_rows_show_score_and_selection():
    from xauusd_bot.dashboard.client import (
        QUALITY_COLUMNS, SETUP_COLUMNS, quality_rows, selection_text, setup_rows)

    sc = Scenario()
    run_bearish_m5_setup(sc)
    snap = {"symbol_spec": {"digits": 3}, "strategy": sc.strategy.snapshot()}
    rows = setup_rows(snap)
    assert all(len(r) == len(SETUP_COLUMNS) for r in rows)
    m5 = next(r for r in rows if r[0] == "M5")
    assert m5[2] == "86/100 (min 70)" and m5[-2] == "NEXT: RISK / STOP / TARGET VALIDATION"
    q = quality_rows(snap)
    assert len(q) == 1 and len(q[0]) == len(QUALITY_COLUMNS) and q[0][-2:] == [86, "-"]
    assert selection_text(snap) == "SELECTOR: BEST DEVELOPING: M5 | QUALITY 86/100 | WAITING FOR FULL CONFIRMATION"
