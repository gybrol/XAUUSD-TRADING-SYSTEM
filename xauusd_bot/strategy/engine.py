"""M36.1 strategy core for one symbol: the Phase 2 part of OnTimer (lines 368-385).

Per cycle, in the EA's order:
  DetectSweeps -> ExpireSweeps -> AnalyzeAllTimeframes -> UpdateSetupCandidates

(Scanning and the liquidity map are run by the caller just before, as in the EA.)
Risk previews, quality scoring, selection and execution follow in later phases.

Pure Python: no MetaTrader5 import, no order code. The same object runs live and,
later, in historical replay.
"""

from __future__ import annotations

from pathlib import Path

from ..config.trading_parameters import M36Parameters
from ..core.models import ALL_TIMEFRAMES, LiquidityLevel, Timeframe
from .analysis import TFAnalysis, analyze_one_timeframe, htf_directional_priority, htf_priority_text
from .lifecycle import ENTRY_TIMEFRAMES, RiskPreview, update_setup_candidates
from .logbook import LogBook, Sink
from .market_view import MarketView
from .sweeps import SweepBook

ANALYSED_TIMEFRAMES = tuple(tf for tf in ALL_TIMEFRAMES if tf not in (Timeframe.D1, Timeframe.W1, Timeframe.MN1))


def next_step(a: TFAnalysis) -> str:
    """The 'NEXT:' text of QualityBreakdown (2423-2438), limited to the Phase 2 stages."""
    if a.candidate_displacement_time == 0:
        return f"{'BEARISH' if a.candidate_bearish else 'BULLISH'} DISPLACEMENT ON CLOSED CANDLE"
    if a.candidate_structure_time == 0:
        return "CLOSED-CANDLE STRUCTURE BREAK"
    if a.candidate_fvg_time == 0:
        return "VALID POST-STRUCTURE FVG"
    if a.candidate_rejection_time == 0:
        return "FVG RETRACEMENT AND REJECTION"
    return "RISK / STOP / TARGET VALIDATION (Phase 4)"


class M36Strategy:
    def __init__(self, params: M36Parameters, symbol: str, point: float, digits: int,
                 sink: Sink | None = None, lifecycle_csv: Path | None = None):
        self.params = params
        self.point = point
        self.digits = digits
        self.book = LogBook(symbol, digits, sink, lifecycle_csv if params.persist_lifecycle_log else None)
        self.analysis: dict[Timeframe, TFAnalysis] = {tf: TFAnalysis() for tf in ALL_TIMEFRAMES}
        self.risk: dict[Timeframe, RiskPreview] = {tf: RiskPreview() for tf in ALL_TIMEFRAMES}
        self.sweeps = SweepBook(params, point)

    def step(self, market: MarketView, levels: list[LiquidityLevel], tf_ready: dict[Timeframe, bool],
             server_now: int) -> None:
        p = self.params
        self.book.now = server_now
        self.sweeps.detect(market, levels, tf_ready, self.book)
        self.sweeps.expire(market)
        need = max(p.bars_to_load, p.structure_lookback + p.atr_period + 20)
        for tf in ANALYSED_TIMEFRAMES:
            analyze_one_timeframe(self.analysis[tf], market.rates(tf, need), p, self.point, tf.value, self.book)
        update_setup_candidates(self.analysis, self.risk, self.sweeps.sweeps, market, p, self.point, self.book)

    # ------------------------------------------------------------------
    def htf_bias(self) -> int:
        return htf_directional_priority(self.analysis, self.params)

    def snapshot(self, market: MarketView | None = None) -> dict:
        bias = self.htf_bias()
        candidates = []
        for tf in ENTRY_TIMEFRAMES:
            a = self.analysis[tf]
            row = {
                "timeframe": tf.value,
                "active": a.candidate_active,
                "phase": a.setup_phase,
                "risk_reason": self.risk[tf].reason,
            }
            if a.candidate_active:
                fvg_age = None
                if market is not None and a.candidate_fvg_time:
                    fvg_age = market.bar_shift(tf, a.candidate_fvg_time)
                row |= {
                    "direction": "SELL" if a.candidate_bearish else "BUY",
                    "setup_id": a.candidate_id,
                    "sweep_id": a.candidate_sweep_id,
                    "source_level": a.candidate_source_level,
                    "liquidity_price": a.candidate_liquidity_price,
                    "sweep_high": a.candidate_sweep_high,
                    "sweep_low": a.candidate_sweep_low,
                    "sweep_time": a.candidate_sweep_time,
                    "sweep_confirmed_at": a.candidate_sweep_confirmed_at,
                    "age_bars": a.candidate_age,
                    "expiry_bars": self.params.setup_expiry_bars,
                    "displacement_time": a.candidate_displacement_time,
                    "structure_time": a.candidate_structure_time,
                    "fvg_time": a.candidate_fvg_time,
                    "fvg_upper": a.candidate_fvg_upper,
                    "fvg_lower": a.candidate_fvg_lower,
                    "fvg_age_bars": fvg_age,
                    "rejection_time": a.candidate_rejection_time,
                    "next_step": next_step(a),
                }
            candidates.append(row)
        return {
            "htf_priority": {"bias": bias, "text": htf_priority_text(bias)},
            "timeframe_analysis": [
                {"timeframe": tf.value, "structure": a.structure, "displacement": a.displacement, "fvg": a.fvg,
                 "fvg_upper": a.fvg_upper, "fvg_lower": a.fvg_lower, "ote": a.ote, "ote_upper": a.ote_upper,
                 "ote_lower": a.ote_lower, "choch": a.choch, "last_analyzed_bar": a.last_analyzed_bar}
                for tf, a in self.analysis.items()
            ],
            "candidates": candidates,
            "symbol_conflict": len({c["direction"] for c in candidates if c["active"]}) > 1,
            "sweeps": [s.to_dict() for s in self.sweeps.sweeps],
            "setup_history": list(self.book.setup_history),
            "lifecycle_history": list(self.book.lifecycle_history),
        }
