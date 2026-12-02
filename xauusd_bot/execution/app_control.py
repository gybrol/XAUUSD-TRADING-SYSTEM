"""Settings the phone / web app can change while the engine runs: trading mode and confidence.

Both live in the database (like the emergency stop), so they take effect on the engine's next
cycle and survive restarts. Neither can make the bot trade more than the PC allows:

* The mode chosen in the app replaces ``XLS_TRADING_MODE``. Any order still needs
  ``enable_auto_trading = true`` in the strategy profile on the PC, a DEMO account (live accounts
  are refused in this build), the emergency stop off, and every M36.1 check.
* The confidence threshold can only be raised above M36.1's ``minimum_quality_score`` (70),
  never lowered below it. MANUAL_APPROVAL and FULL_AUTO act only on READY setups at or above it.

Switching to FULL_AUTO needs the confirmation text ``AUTO_CONFIRMATION``.
No order code here.
"""

from __future__ import annotations

from datetime import datetime, timezone

from ..database.repository import Repository
from .modes import TradingMode

MODE_FLAG = "app_trading_mode"
CONFIDENCE_FLAG = "app_min_confidence"
AUTO_CONFIRMATION = "START AUTO TRADING"
DEFAULT_CONFIDENCE = 80


def mode_override(repo: Repository) -> TradingMode | None:
    raw = repo.get_flag(MODE_FLAG, "")
    try:
        return TradingMode(raw) if raw else None
    except ValueError:
        return None


def set_mode(repo: Repository, mode: str, source: str, confirmation: str | None = None) -> tuple[bool, str]:
    try:
        new = TradingMode((mode or "").strip().upper())
    except ValueError:
        return False, f"mode must be one of {[m.value for m in TradingMode]}"
    if new is TradingMode.FULL_AUTO and (confirmation or "").strip().upper() != AUTO_CONFIRMATION:
        return False, f"Auto trading must be confirmed with '{AUTO_CONFIRMATION}'"
    old = mode_override(repo)
    repo.set_flag(MODE_FLAG, new.value)
    if old is not new:
        repo.add_event("EXECUTION", "MODE_CHANGED",
                       f"Trading mode set to {new.value} from {source}. Every other safeguard still applies "
                       "(enable_auto_trading, demo-only, emergency stop, daily guard, exposure).",
                       {"from": old.value if old else None, "to": new.value, "source": source,
                        "at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
    return True, f"Trading mode is {new.value}"


def confidence(repo: Repository, ea_minimum: int, default: int = DEFAULT_CONFIDENCE) -> int:
    """The app's confidence threshold, never below M36.1's minimum quality score."""
    raw = repo.get_flag(CONFIDENCE_FLAG, "")
    try:
        value = int(raw) if raw else default
    except ValueError:
        value = default
    return max(ea_minimum, min(100, value))


def set_confidence(repo: Repository, value: int, ea_minimum: int, source: str) -> tuple[bool, str]:
    if not isinstance(value, int) or not ea_minimum <= value <= 100:
        return False, f"confidence must be a whole number from {ea_minimum} (M36.1 minimum) to 100"
    old = repo.get_flag(CONFIDENCE_FLAG, "")
    repo.set_flag(CONFIDENCE_FLAG, str(value))
    if old != str(value):
        repo.add_event("EXECUTION", "CONFIDENCE_CHANGED", f"Confidence threshold set to {value}/100 from {source}",
                       {"from": old or None, "to": value, "source": source})
    return True, f"Confidence threshold is {value}/100"
