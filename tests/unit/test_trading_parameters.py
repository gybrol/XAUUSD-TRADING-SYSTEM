"""U5: configuration defaults equal M36.1 and validation matches OnInit."""

import pytest

from xauusd_bot.config.trading_parameters import (
    PARITY_PROFILE,
    M36Parameters,
    changed_from_defaults,
    load_parameters,
)

# Values copied from the M36.1 source, lines 13-54.
M36_1_DEFAULTS = {
    "symbol": "",
    "timer_seconds": 1,
    "bars_to_load": 500,
    "show_dashboard": True,
    "draw_liquidity_levels": True,
    "print_events": True,
    "swing_left_bars": 3,
    "swing_right_bars": 3,
    "swing_lookback": 150,
    "sweep_max_age_bars": 3,
    "asian_start_hour": 0,
    "asian_end_hour": 6,
    "use_previous_day_levels": True,
    "use_asian_session_levels": True,
    "use_h1_swing_levels": True,
    "use_m15_swing_levels": True,
    "atr_period": 14,
    "displacement_atr_multiple": 1.20,
    "min_body_to_range": 0.65,
    "structure_lookback": 12,
    "draw_fvg": True,
    "draw_ote": True,
    "fvg_max_age_bars": 30,
    "pivot_left_bars": 3,
    "pivot_right_bars": 3,
    "setup_expiry_bars": 20,
    "invalidate_on_opposite_bos": True,
    "use_htf_conflict_priority": True,
    "rejection_wick_body_ratio": 1.20,
    "minimum_quality_score": 70,
    "enable_auto_trading": False,
    "max_deviation_points": 30,
    "block_on_manual_exposure": True,
    "demo_account_only": True,
    "persist_lifecycle_log": True,
    "risk_percent": 0.50,
    "daily_loss_limit_percent": 3.00,
    "max_trades_per_day": 3,
    "max_spread_points": 100,
    "min_reward_risk": 2.00,
    "sl_atr_buffer": 0.25,
    "magic_number": 9261109,
}


def test_exactly_42_inputs():
    assert len(M36Parameters.model_fields) == 42
    assert set(M36Parameters.model_fields) == set(M36_1_DEFAULTS)


def test_model_defaults_equal_m36_1():
    p = M36Parameters()
    for name, expected in M36_1_DEFAULTS.items():
        assert getattr(p, name) == expected, name


def test_parity_profile_equals_m36_1():
    p = load_parameters(PARITY_PROFILE)
    assert p == M36Parameters()
    assert changed_from_defaults(p) == {}


def test_changed_from_defaults_reports_differences():
    p = load_parameters(overrides={"risk_percent": 1.0})
    assert changed_from_defaults(p) == {"risk_percent": (0.5, 1.0)}


@pytest.mark.parametrize(
    "field,value",
    [
        ("timer_seconds", 0),
        ("bars_to_load", 99),
        ("swing_left_bars", 0),
        ("swing_right_bars", 0),
        ("sweep_max_age_bars", 0),
        ("max_deviation_points", -1),
    ],
)
def test_oninit_rejections(field, value):
    with pytest.raises(ValueError, match="OnInit"):
        M36Parameters(**{field: value})


def test_values_oninit_accepts_are_accepted():
    # M36.1 does not reject invalid Asian hours at init; it just builds no Asian levels.
    M36Parameters(asian_start_hour=25, asian_end_hour=6, risk_percent=9.0)


def test_unknown_parameter_rejected():
    with pytest.raises(ValueError):
        M36Parameters(not_a_parameter=1)
