"""Switches for M36.1 defects (analysis report, section 5). All OFF = exact M36.1 behaviour.

These are deliberately kept apart from ``M36Parameters`` (which holds M36.1's 42 inputs and
nothing else). Each switch changes which setups can form or trade, so turn one on only after
you have approved it, ideally after comparing a backtest with and without it.

Set them in a profile TOML, next to ``[parameters]``::

    [defect_fixes]
    d2_m1_does_not_suppress_entry_timeframes = true
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from .trading_parameters import PARITY_PROFILE


class DefectFixes(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    d2_m1_does_not_suppress_entry_timeframes: bool = Field(
        False, description="D2: an M1 sweep no longer suppresses the same excursion on M5/M15/M30/H1, so those "
                           "timeframes get their own (tradeable) candidate. Duplicates among M5 and above are "
                           "still suppressed as before.")
    d3_fvg_checks_after_rejection: bool = Field(
        False, description="D3: after the rejection candle, keep checking FVG expiry and the far-edge close "
                           "on every new bar, so a setup whose FVG has been closed through cannot be entered "
                           "later.")
    d4_no_recreate_after_invalidation: bool = Field(
        False, description="D4: a candidate that was invalidated or expired is not recreated from the same "
                           "sweep event (a newer sweep still starts a new candidate).")
    d5_strongest_sweep_source: bool = Field(
        False, description="D5: when one candle sweeps several levels, the candidate uses the strongest source "
                           "(PDH/PDL > Asian > H1 swing > M15 swing) instead of the last registered one; sweep "
                           "IDs get the level price appended when two levels share a name.")

    d6_m1_does_not_block_entry_timeframes: bool = Field(
        False, description="D6 (decision: 'Stop M1 blocking trades'): an active opposite-direction M1 candidate "
                           "no longer counts as a symbol-wide direction conflict for M5/M15/M30, so it cannot "
                           "zero their quality score or fail their risk preview. M1 itself is unchanged: it "
                           "still never trades and is still blocked by an opposite M5/M15/M30 candidate.")

    def enabled(self) -> list[str]:
        return [name for name in DefectFixes.model_fields if getattr(self, name)]


NONE = DefectFixes()


def load_defect_fixes(path: str | Path | None = None) -> DefectFixes:
    profile_path = Path(path) if path else PARITY_PROFILE
    with profile_path.open("rb") as fh:
        data = tomllib.load(fh)
    return DefectFixes(**data.get("defect_fixes", {}))
