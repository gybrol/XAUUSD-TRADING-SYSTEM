"""M36.1 strategy core for one symbol: the Phase 2 part of OnTimer (lines 368-385).

Per cycle, in the EA's order:
  DetectSweeps -> ExpireSweeps -> AnalyzeAllTimeframes -> UpdateSetupCandidates
  -> UpdateRiskPreviews (risk/preview.py; fails closed without broker state)
  -> SelectBestQualityTimeframe (quality score, ranking, audit)

(Scanning and the liquidity map are run by the caller just before, as in the EA.)
ExecuteSelectedCandidate and the exposure audit run in the engine (execution/executor.py).

Pure Python: no MetaTrader5 import, no order code. The same object runs live and,
later, in historical replay.
"""

from __future__ import annotations

from pathlib import Path

from ..config.trading_parameters import M36Parameters
from ..core.models import ALL_TIMEFRAMES, LiquidityLevel, TickSnapshot, Timeframe
from .analysis import TFAnalysis, analyze_one_timeframe, htf_directional_priority, htf_priority_text
from .diagnostics import next_step_text, quality_breakdown, setup_diagnostic
from ..risk.preview import RiskInputs, calculate_risk_preview
from .lifecycle import ENTRY_TIMEFRAMES, RiskPreview, risk_preview_without_broker, update_setup_candidates
from ..config.defect_fixes import NONE, DefectFixes
from .logbook import LogBook, Sink
from .market_view import MarketView
from .quality import QualityAudit, QualityContext, Selection, select_best_quality_timeframe
from .sweeps import SweepBook

ANALYSED_TIMEFRAMES = tuple(tf for tf in ALL_TIMEFRAMES if tf not in (Timeframe.D1, Timeframe.W1, Timeframe.MN1))


class M36Strategy:
    def __init__(self, params: M36Parameters, symbol: str, point: float, digits: int,
                 sink: Sink | None = None, lifecycle_csv: Path | None = None, fixes: DefectFixes = NONE):
        self.params = params
        self.fixes = fixes
        self.point = point
        self.digits = digits
        self.book = LogBook(symbol, digits, sink, lifecycle_csv if params.persist_lifecycle_log else None)
        self.analysis: dict[Timeframe, TFAnalysis] = {tf: TFAnalysis() for tf in ALL_TIMEFRAMES}
        self.risk: dict[Timeframe, RiskPreview] = {tf: RiskPreview() for tf in ALL_TIMEFRAMES}
        self.sweeps = SweepBook(params, point, fixes)
        self.audit = QualityAudit(self._audit_to_sink if sink else None)
        self._sink = sink
        self.selection = Selection()
        self.market: MarketView | None = None
        self._last_preview_line: dict[Timeframe, str] = {}

    def step(self, market: MarketView, levels: list[LiquidityLevel], tf_ready: dict[Timeframe, bool],
             server_now: int, risk_inputs: RiskInputs | None = None) -> None:
        p = self.params
        self.book.now = server_now
        self.sweeps.detect(market, levels, tf_ready, self.book)
        self.sweeps.expire(market)
        need = max(p.bars_to_load, p.structure_lookback + p.atr_period + 20)
        for tf in ANALYSED_TIMEFRAMES:
            analyze_one_timeframe(self.analysis[tf], market.rates(tf, need), p, self.point, tf.value, self.book)
        update_setup_candidates(self.analysis, self.risk, self.sweeps.sweeps, market, p, self.point, self.book,
                                self.fixes)
        self.market = market
        self.update_risk_previews(market, risk_inputs)
        self.selection = select_best_quality_timeframe(self.context(market), self.audit)

    def update_risk_previews(self, market: MarketView, ri: RiskInputs | None) -> None:
        """UpdateRiskPreviews (2035-2050)."""
        ctx = self.context(market)
        for tf in ENTRY_TIMEFRAMES:
            rp = self.risk[tf]
            if ri is None:
                risk_preview_without_broker(self.analysis[tf], rp)
                continue
            calculate_risk_preview(tf, self.analysis, rp, ri, market, ctx.has_opposing_active_setup(tf))
            if rp.valid:
                line = (f"Risk preview {tf.value} {self.analysis[tf].candidate_id} | lots {rp.volume:.2f} | "
                        f"RR {rp.reward_risk:.2f} | DRY RUN, NO ORDER")
                # The EA prints this every second while valid; the event log keeps changes only.
                if self._last_preview_line.get(tf) != line:
                    self.book.log_event(line)
                    self._last_preview_line[tf] = line
            else:
                self._last_preview_line.pop(tf, None)

    def _audit_to_sink(self, tf: Timeframe, line: str) -> None:
        self._sink("QUALITY", "QUALITY_SCORE", f"QUALITY | {line}", {"timeframe": tf.value})

    def context(self, market: MarketView) -> QualityContext:
        return QualityContext(self.params, self.analysis, self.risk, self.sweeps.sweeps, market, self.fixes)

    # ------------------------------------------------------------------
    def htf_bias(self) -> int:
        return htf_directional_priority(self.analysis, self.params)

    def snapshot(self, market: MarketView | None = None, tick: TickSnapshot | None = None) -> dict:
        bias = self.htf_bias()
        market = market or self.market
        ctx = self.context(market) if market is not None else None
        candidates = []
        for tf in ENTRY_TIMEFRAMES:
            a = self.analysis[tf]
            row = {
                "timeframe": tf.value,
                "active": a.candidate_active,
                "phase": a.setup_phase,
                "risk_reason": self.risk[tf].reason,
                "risk": self.risk[tf].to_dict(),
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
                }
                if ctx is not None:
                    b = self.selection.scores.get(tf)
                    if b is not None:
                        row |= {
                            "quality": b.to_dict(),
                            "quality_text": quality_breakdown(ctx, tf, b),
                            "next_step": next_step_text(ctx, tf, b.final),
                        }
                    row["diagnostic"] = setup_diagnostic(ctx, tf, tick, self.point, self.digits)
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
            "symbol_conflict": len({c["direction"] for c in candidates if c["active"] and not (
                self.fixes.d6_m1_does_not_block_entry_timeframes and c["timeframe"] == Timeframe.M1.value)}) > 1,
            "selection": self.selection.to_dict(),
            "minimum_quality_score": self.params.minimum_quality_score,
            "quality_audit": list(self.audit.lines),
            "sweeps": [s.to_dict() for s in self.sweeps.sweeps],
            "setup_history": list(self.book.setup_history),
            "lifecycle_history": list(self.book.lifecycle_history),
        }
