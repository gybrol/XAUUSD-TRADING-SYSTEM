"""All 42 M36.1 inputs with their exact source defaults.

Each field documents the MQL5 input name and line number in
XAUUSD_MultiTimeframe_Liquidity_Sweep_EA_M36_1_MANUAL_EXPOSURE_LABEL_FIXED.mq5.

Parity rule: defaults must never change silently. ``tests/unit/test_trading_parameters.py``
pins every default to the value in the EA source.

Validation reproduces only what M36.1 ``OnInit`` rejects (lines 284-287). Other
out-of-range values are accepted, exactly as in the EA, where they disable a
feature at runtime (for example invalid Asian hours produce no Asian levels).
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

PROFILE_DIR = Path(__file__).parent / "profiles"
PARITY_PROFILE = PROFILE_DIR / "m36_1_parity.toml"


class M36Parameters(BaseModel):
    """M36.1 inputs. Field name -> MQL5 input (source line)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    # General / scanner
    symbol: str = Field("", description="InpSymbol (13). Blank = use the application symbol setting.")
    timer_seconds: int = Field(1, description="InpTimerSeconds (14)")
    bars_to_load: int = Field(500, description="InpBarsToLoad (15)")
    show_dashboard: bool = Field(True, description="InpShowDashboard (16)")
    draw_liquidity_levels: bool = Field(True, description="InpDrawLiquidityLevels (17)")
    print_events: bool = Field(True, description="InpPrintEvents (18)")

    # Liquidity swings and sweeps
    swing_left_bars: int = Field(3, description="InpSwingLeftBars (19): older side of pivot")
    swing_right_bars: int = Field(3, description="InpSwingRightBars (20): newer side, confirms pivot")
    swing_lookback: int = Field(150, description="InpSwingLookback (21)")
    sweep_max_age_bars: int = Field(3, description="InpSweepMaxAgeBars (22)")
    asian_start_hour: int = Field(0, description="InpAsianStartHour (23), broker server time")
    asian_end_hour: int = Field(6, description="InpAsianEndHour (24), broker server time, exclusive")
    use_previous_day_levels: bool = Field(True, description="InpUsePreviousDayLevels (25)")
    use_asian_session_levels: bool = Field(True, description="InpUseAsianSessionLevels (26)")
    use_h1_swing_levels: bool = Field(True, description="InpUseH1SwingLevels (27)")
    use_m15_swing_levels: bool = Field(True, description="InpUseM15SwingLevels (28)")

    # Displacement / structure / FVG
    atr_period: int = Field(14, description="InpATRPeriod (29)")
    displacement_atr_multiple: float = Field(1.20, description="InpDisplacementATRMultiple (30)")
    min_body_to_range: float = Field(0.65, description="InpMinBodyToRange (31)")
    structure_lookback: int = Field(12, description="InpStructureLookback (32)")
    draw_fvg: bool = Field(True, description="InpDrawFVG (33)")
    draw_ote: bool = Field(True, description="InpDrawOTE (34)")
    fvg_max_age_bars: int = Field(30, description="InpFVGMaxAgeBars (35)")
    pivot_left_bars: int = Field(3, description="InpPivotLeftBars (36)")
    pivot_right_bars: int = Field(3, description="InpPivotRightBars (37)")
    setup_expiry_bars: int = Field(20, description="InpSetupExpiryBars (38)")
    invalidate_on_opposite_bos: bool = Field(True, description="InpInvalidateOnOppositeBOS (39)")
    use_htf_conflict_priority: bool = Field(True, description="InpUseHTFConflictPriority (40)")
    rejection_wick_body_ratio: float = Field(1.20, description="InpRejectionWickBodyRatio (41)")
    minimum_quality_score: int = Field(70, description="InpMinimumQualityScore (42)")

    # Execution and risk (not used in Phase 1; kept for parity and display)
    enable_auto_trading: bool = Field(False, description="InpEnableAutoTrading (43)")
    max_deviation_points: int = Field(30, description="InpMaxDeviationPoints (44)")
    block_on_manual_exposure: bool = Field(True, description="InpBlockOnManualExposure (45)")
    demo_account_only: bool = Field(True, description="InpDemoAccountOnly (46)")
    persist_lifecycle_log: bool = Field(True, description="InpPersistLifecycleLog (47)")
    risk_percent: float = Field(0.50, description="InpRiskPercent (48)")
    daily_loss_limit_percent: float = Field(3.00, description="InpDailyLossLimitPercent (49)")
    max_trades_per_day: int = Field(3, description="InpMaxTradesPerDay (50)")
    max_spread_points: int = Field(100, description="InpMaxSpreadPoints (51)")
    min_reward_risk: float = Field(2.00, description="InpMinRewardRisk (52)")
    sl_atr_buffer: float = Field(0.25, description="InpSL_ATR_Buffer (53)")
    magic_number: int = Field(9261109, description="InpMagicNumber (54)")

    @model_validator(mode="after")
    def _oninit_checks(self) -> "M36Parameters":
        # Mirrors M36.1 OnInit lines 284-287 (INIT_PARAMETERS_INCORRECT).
        problems = []
        if self.timer_seconds < 1:
            problems.append("timer_seconds must be >= 1 (InpTimerSeconds)")
        if self.bars_to_load < 100:
            problems.append("bars_to_load must be >= 100 (InpBarsToLoad)")
        if self.swing_left_bars < 1:
            problems.append("swing_left_bars must be >= 1 (InpSwingLeftBars)")
        if self.swing_right_bars < 1:
            problems.append("swing_right_bars must be >= 1 (InpSwingRightBars)")
        if self.sweep_max_age_bars < 1:
            problems.append("sweep_max_age_bars must be >= 1 (InpSweepMaxAgeBars)")
        if self.max_deviation_points < 0:
            problems.append("max_deviation_points must be >= 0 (InpMaxDeviationPoints)")
        if problems:
            raise ValueError("M36.1 OnInit would reject these inputs: " + "; ".join(problems))
        return self


def load_parameters(path: str | Path | None = None, overrides: dict[str, Any] | None = None) -> M36Parameters:
    """Load parameters from a TOML profile (default: the M36.1 parity profile)."""
    profile_path = Path(path) if path else PARITY_PROFILE
    with profile_path.open("rb") as fh:
        data = tomllib.load(fh)
    values = dict(data.get("parameters", {}))
    if overrides:
        values.update(overrides)
    return M36Parameters(**values)


def changed_from_defaults(params: M36Parameters) -> dict[str, tuple[Any, Any]]:
    """Return {field: (default, current)} for every parameter that differs from M36.1."""
    defaults = M36Parameters()
    diff = {}
    for name in M36Parameters.model_fields:
        a, b = getattr(defaults, name), getattr(params, name)
        if a != b:
            diff[name] = (a, b)
    return diff
