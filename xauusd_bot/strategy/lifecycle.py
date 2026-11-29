"""Setup candidate lifecycle: port of M36.1 lines 992-1375 (UpdateSetupCandidates).

One candidate slot per entry timeframe (M1, M5, M15, M30). A candidate can only
start from an active sweep registered on that same timeframe and moves through:

  SWEEP CONFIRMED - WAIT DISPLACEMENT
  WAIT POST-SWEEP DISPLACEMENT
  WAIT POST-DISPLACEMENT STRUCTURE
  STRUCTURE CONFIRMED - WAIT FVG
  FVG FOUND - WAIT RETRACEMENT / WAIT FVG RETRACEMENT
  FVG TOUCHED - WAIT REJECTION
  REJECTION CONFIRMED - WAIT RISK ENGINE

Exits: EXPIRED - SWEEP TOO OLD, INVALIDATED - OPPOSITE BOS, EXPIRED - FVG TOO OLD,
FVG INVALIDATED, SUPERSEDED (by a newer sweep on the same timeframe).

Parity: this reproduces M36.1 exactly, including defects D3 (after rejection the
FVG is no longer checked), D4 (an invalidated candidate is recreated from the same
sweep while the sweep is still active) and D13 (newest FVG chosen, no minimum gap).
Switches in ``config/defect_fixes.py`` (all off by default) fix D3, D4 and D5.
The phase strings are identical to the EA so dashboards and logs match.

The risk preview itself is calculated in ``risk/preview.py`` (Phase 4).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from ..config.defect_fixes import NONE, DefectFixes
from ..config.trading_parameters import M36Parameters
from ..core.models import Timeframe
from ..core.series import Series
from .analysis import TFAnalysis, calculate_atr, update_confirmed_structure
from .logbook import LogBook
from .market_view import MarketView
from .sweeps import SweepEvent, source_points

ENTRY_TIMEFRAMES = (Timeframe.M1, Timeframe.M5, Timeframe.M15, Timeframe.M30)  # line 1112

PHASE_REJECTION_CONFIRMED = "REJECTION CONFIRMED - WAIT RISK ENGINE"
# Phases in which a candidate has ended by expiry or invalidation (used by the D4 switch only).
ENDED_PHASES = frozenset({"EXPIRED - SWEEP TOO OLD", "INVALIDATED - OPPOSITE BOS", "EXPIRED - FVG TOO OLD",
                          "FVG INVALIDATED"})


@dataclass(slots=True)
class RiskPreview:
    """RiskPreview struct (94-105), filled by risk/preview.py."""

    valid: bool = False
    reason: str = "NO CONFIRMED SETUP"
    entry: float = 0.0
    stop_loss: float = 0.0
    take_profit: float = 0.0
    volume: float = 0.0
    risk_money: float = 0.0
    reward_risk: float = 0.0
    spread_points: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


BROKER_STATE_UNAVAILABLE = "BROKER STATE UNAVAILABLE - BLOCKED"


def risk_preview_without_broker(a: TFAnalysis, rp: RiskPreview) -> None:
    """CalculateRiskPreview when no broker state could be read this cycle: fail closed."""
    rp.valid = False
    rp.reason = "SETUP NOT READY"
    rp.entry = rp.stop_loss = rp.take_profit = rp.volume = rp.risk_money = rp.reward_risk = 0.0
    rp.spread_points = 0
    if a.candidate_active and a.setup_phase == PHASE_REJECTION_CONFIRMED:
        rp.reason = BROKER_STATE_UNAVAILABLE


def body_or_minimum(c, point: float) -> float:
    """bodyOrMinimum (2052-2057)."""
    return max(abs(c.close - c.open), point)


def find_post_sweep_displacement(a: TFAnalysis, tf: Timeframe, rates: Series, market: MarketView,
                                 p: M36Parameters, tf_name: str):
    """FindPostSweepDisplacement (995-1040). Returns (found, time, body_atr, body_ratio, reason)."""
    copied = len(rates)
    sweep_shift = market.bar_shift(tf, a.candidate_sweep_time)
    if sweep_shift < 2:
        return False, 0, 0.0, 0.0, "WAITING FOR CLOSED CANDLE AFTER SWEEP"
    for sh in range(sweep_shift - 1, 0, -1):
        if sh >= copied:
            continue
        c = rates[sh]
        if c.time < a.candidate_sweep_confirmed_at or c.time <= a.candidate_sweep_time:
            continue
        atr = calculate_atr(rates, copied, p.atr_period, sh)
        if atr <= 0:
            continue
        rng = c.high - c.low
        if rng <= 0:
            continue
        body = abs(c.close - c.open)
        body_atr = body / atr
        body_ratio = body / rng
        direction_ok = c.close < c.open if a.candidate_bearish else c.close > c.open
        if direction_ok and body_atr >= p.displacement_atr_multiple and body_ratio >= p.min_body_to_range:
            return True, c.time, body_atr, body_ratio, f"QUALIFIED ON {tf_name}"
    return False, 0, 0.0, 0.0, f"NO QUALIFYING POST-SWEEP CANDLE ON {tf_name}"


def find_post_displacement_structure(a: TFAnalysis, tf: Timeframe, rates: Series, market: MarketView,
                                     p: M36Parameters):
    """FindPostDisplacementStructure (1046-1103). Returns (found, time, broken_level, reason)."""
    copied = len(rates)
    displacement_time = a.candidate_displacement_time
    if displacement_time <= 0 or copied < p.structure_lookback + 5:
        return False, 0, 0.0, "INSUFFICIENT STRUCTURE HISTORY"
    displacement_shift = market.bar_shift(tf, displacement_time)
    if displacement_shift < 2:
        return False, 0, 0.0, "WAITING FOR CLOSED CANDLE AFTER DISPLACEMENT"
    lookback = max(3, p.structure_lookback)
    for sh in range(displacement_shift - 1, 0, -1):
        if sh + lookback >= copied:
            continue
        if rates[sh].time <= displacement_time:
            continue
        if a.candidate_bearish:
            prior_low = rates[sh + 1].low
            for j in range(sh + 2, sh + lookback + 1):
                prior_low = min(prior_low, rates[j].low)
            if rates[sh].close < prior_low:
                return True, rates[sh].time, prior_low, "BEARISH CLOSE BELOW PRIOR RANGE"
        else:
            prior_high = rates[sh + 1].high
            for j in range(sh + 2, sh + lookback + 1):
                prior_high = max(prior_high, rates[j].high)
            if rates[sh].close > prior_high:
                return True, rates[sh].time, prior_high, "BULLISH CLOSE ABOVE PRIOR RANGE"
    return False, 0, 0.0, "NO POST-DISPLACEMENT STRUCTURE BREAK"


def update_setup_candidates(
    analysis: dict[Timeframe, TFAnalysis],
    risk: dict[Timeframe, RiskPreview],
    sweeps: list[SweepEvent],
    market: MarketView,
    p: M36Parameters,
    point: float,
    book: LogBook,
    fixes: DefectFixes = NONE,
) -> None:
    """UpdateSetupCandidates (1105-1375). ``fixes``: optional defect switches, all off = M36.1."""
    for tf in ENTRY_TIMEFRAMES:
        name = tf.value
        a = analysis[tf]
        r = market.rates(tf, max(p.bars_to_load, 100))
        copied = len(r)
        if copied < 20:
            continue

        update_confirmed_structure(a, r, p)

        matching = None
        for s in reversed(sweeps):  # highest index first (line 1127)
            if s.active and s.timeframe == tf:
                matching = s
                break
        if matching is not None and fixes.d5_strongest_sweep_source:
            # D5 fix: among the sweeps made by that same candle, take the strongest source.
            same_candle = [s for s in sweeps if s.active and s.timeframe == tf and s.candle_time == matching.candle_time]
            matching = max(reversed(same_candle), key=lambda s: source_points(s.level_name))
        if (matching is not None and fixes.d4_no_recreate_after_invalidation and not a.candidate_active
                and matching.event_id == a.candidate_sweep_id and a.setup_phase in ENDED_PHASES):
            matching = None  # D4 fix: this sweep's candidate already ended; wait for a newer sweep

        newer_sweep = matching is not None and a.candidate_active and matching.candle_time > a.candidate_sweep_time
        if newer_sweep:
            book.log_event(f"SETUP_ID={a.candidate_id} | SUPERSEDED by newer sweep event {matching.event_id}")
            book.record_lifecycle(a.candidate_id, "SUPERSEDED", f"Newer sweep {matching.event_id}")
            a.candidate_active = False
        if (not a.candidate_active or newer_sweep) and matching is not None:
            a.candidate_active = True
            a.candidate_bearish = matching.bearish_sweep
            a.candidate_sweep_time = matching.candle_time
            a.candidate_sweep_confirmed_at = matching.confirmed_at
            a.candidate_fvg_time = 0
            a.candidate_age = 0
            a.candidate_displacement_time = 0
            a.candidate_structure_time = 0
            a.candidate_last_processed_bar = 0
            a.candidate_rejection_time = 0
            a.candidate_source_level = matching.level_name
            a.candidate_liquidity_price = matching.level_price
            a.candidate_sweep_high = matching.candle_high
            a.candidate_sweep_low = matching.candle_low
            a.candidate_source_tf = matching.timeframe
            a.candidate_sweep_id = matching.event_id
            a.candidate_id = "SETUP_" + a.candidate_sweep_id
            a.setup_phase = "SWEEP CONFIRMED - WAIT DISPLACEMENT"
            book.log_event(
                f"SETUP_ID={a.candidate_id} | linked SWEEP_ID={a.candidate_sweep_id} | Canonical setup started; "
                f"source {a.candidate_source_level} @ {book.px(a.candidate_liquidity_price)} | sweep confirmed at "
                f"{book.ts(a.candidate_sweep_confirmed_at)}"
            )

        if not a.candidate_active:
            continue

        sweep_shift = market.bar_shift(tf, a.candidate_sweep_time)
        if sweep_shift < 0 or sweep_shift > p.setup_expiry_bars:
            book.record_lifecycle(a.candidate_id, "EXPIRED", f"Sweep exceeded setup age; shift={sweep_shift}")
            a.candidate_active = False
            a.setup_phase = "EXPIRED - SWEEP TOO OLD"
            risk[tf].valid = False
            risk[tf].reason = "SETUP EXPIRED"
            book.log_event(f"SETUP_ID={a.candidate_id} | Setup expired on {name} after {sweep_shift} bars")
            continue
        a.candidate_age = sweep_shift

        opposite_break = False
        if (p.invalidate_on_opposite_bos and a.structure_break_time >= a.candidate_sweep_confirmed_at
                and a.structure_break_time > 0):
            opposite_break = (a.candidate_bearish and a.structure == "BULLISH BOS") or (
                not a.candidate_bearish and a.structure == "BEARISH BOS")
        if opposite_break:
            book.record_lifecycle(a.candidate_id, "INVALIDATED", "Opposite BOS after sweep confirmation")
            a.candidate_active = False
            a.setup_phase = "INVALIDATED - OPPOSITE BOS"
            risk[tf].valid = False
            risk[tf].reason = "SETUP INVALIDATED BY OPPOSITE STRUCTURE"
            book.log_event(f"SETUP_ID={a.candidate_id} | Setup invalidated on {name} by opposite BOS after "
                           "sweep confirmation")
            continue

        if a.candidate_last_processed_bar == r[1].time:
            continue
        a.candidate_last_processed_bar = r[1].time

        if a.candidate_rejection_time > 0:  # D3: latched; FVG checks below are skipped
            if fixes.d3_fvg_checks_after_rejection and not _fvg_still_valid(a, r, market, tf, name, p, risk, book):
                risk[tf].valid = False
                risk[tf].reason = "SETUP FVG NO LONGER VALID"
            continue

        if a.candidate_displacement_time == 0:
            found, q_time, body_atr, body_ratio, _ = find_post_sweep_displacement(a, tf, r, market, p, name)
            if found:
                a.candidate_displacement_time = q_time
                a.setup_phase = "DISPLACEMENT CONFIRMED - WAIT STRUCTURE"
                book.log_event(
                    f"SETUP_ID={a.candidate_id} | SWEEP_ID={a.candidate_sweep_id} | Chronological displacement "
                    f"confirmed after sweep on {name} | candle {book.ts(q_time)} | body/ATR {body_atr:.2f} | "
                    f"body/range {body_ratio:.2f}"
                )

        if a.candidate_structure_time == 0 and a.candidate_displacement_time > 0:
            found, s_time, broken, reason = find_post_displacement_structure(a, tf, r, market, p)
            if found:
                a.candidate_structure_time = s_time
                a.setup_phase = "STRUCTURE CONFIRMED - WAIT FVG"
                book.log_event(f"SETUP_ID={a.candidate_id} | Chronological {reason} on {name} | candle "
                               f"{book.ts(s_time)} | level {book.px(broken)}")

        if a.candidate_displacement_time == 0:
            a.setup_phase = "WAIT POST-SWEEP DISPLACEMENT"
            continue
        if a.candidate_structure_time == 0:
            a.setup_phase = "WAIT POST-DISPLACEMENT STRUCTURE"
            continue

        if a.candidate_fvg_time == 0:
            max_search = min(sweep_shift, p.fvg_max_age_bars)
            found = False
            k = 1
            while k <= max_search and k + 2 < copied:
                if (r[k].time <= a.candidate_structure_time or r[k].time <= a.candidate_displacement_time
                        or r[k].time < a.candidate_sweep_confirmed_at):
                    k += 1
                    continue
                if a.candidate_bearish and r[k].high < r[k + 2].low:
                    a.candidate_fvg_upper, a.candidate_fvg_lower = r[k + 2].low, r[k].high
                    a.candidate_fvg_time = r[k].time
                    found = True
                    break
                if not a.candidate_bearish and r[k].low > r[k + 2].high:
                    a.candidate_fvg_upper, a.candidate_fvg_lower = r[k].low, r[k + 2].high
                    a.candidate_fvg_time = r[k].time
                    found = True
                    break
                k += 1
            if found:
                a.setup_phase = "FVG FOUND - WAIT RETRACEMENT"
                book.log_event(f"SETUP_ID={a.candidate_id} | Chronological FVG formed after linked sweep, "
                               f"displacement and structure on {name} | {book.ts(a.candidate_fvg_time)}")
            else:
                a.setup_phase = "STRUCTURE CONFIRMED - WAIT FVG"
            continue

        if not _fvg_still_valid(a, r, market, tf, name, p, risk, book):
            continue

        touched = r[1].low <= a.candidate_fvg_upper and r[1].high >= a.candidate_fvg_lower
        if not touched:
            a.setup_phase = "WAIT FVG RETRACEMENT"
            continue

        c = r[1]
        body = body_or_minimum(c, point)
        lower_wick = min(c.open, c.close) - c.low
        upper_wick = c.high - max(c.open, c.close)
        bearish_reject = c.close < c.open and upper_wick >= body * p.rejection_wick_body_ratio
        bullish_reject = c.close > c.open and lower_wick >= body * p.rejection_wick_body_ratio
        if (a.candidate_bearish and bearish_reject) or (not a.candidate_bearish and bullish_reject):
            a.candidate_rejection_time = c.time
            a.setup_phase = PHASE_REJECTION_CONFIRMED
            book.log_event(f"SETUP_ID={a.candidate_id} | FVG rejection confirmed on {name}. "
                           "No order sent in M33 validation build.")
        else:
            a.setup_phase = "FVG TOUCHED - WAIT REJECTION"


def _fvg_still_valid(a: TFAnalysis, r, market: MarketView, tf: Timeframe, name: str, p: M36Parameters,
                     risk: dict[Timeframe, RiskPreview], book: LogBook) -> bool:
    """FVG expiry (1314-1326) and far-edge invalidation (1329-1346). False when the candidate ended."""
    fvg_shift = market.bar_shift(tf, a.candidate_fvg_time)
    if fvg_shift < 0 or fvg_shift > p.fvg_max_age_bars:
        book.record_lifecycle(a.candidate_id, "EXPIRED", f"FVG exceeded maximum age; shift={fvg_shift}")
        a.candidate_active = False
        a.setup_phase = "EXPIRED - FVG TOO OLD"
        risk[tf].valid = False
        risk[tf].reason = "SETUP FVG EXPIRED"
        book.log_event(f"SETUP_ID={a.candidate_id} | FVG expired on {name} after {fvg_shift} bars")
        return False

    if a.candidate_bearish and r[1].close > a.candidate_fvg_upper:
        book.record_lifecycle(a.candidate_id, "INVALIDATED", f"Bearish FVG invalidated by candle close on {name}")
        a.candidate_active = False
        a.setup_phase = "FVG INVALIDATED"
        book.log_event(f"SETUP_ID={a.candidate_id} | Bearish setup FVG invalidated on {name}")
        return False
    if not a.candidate_bearish and r[1].close < a.candidate_fvg_lower:
        book.record_lifecycle(a.candidate_id, "INVALIDATED", f"Bullish FVG invalidated by candle close on {name}")
        a.candidate_active = False
        a.setup_phase = "FVG INVALIDATED"
        book.log_event(f"SETUP_ID={a.candidate_id} | Bullish setup FVG invalidated on {name}")
        return False
    return True
