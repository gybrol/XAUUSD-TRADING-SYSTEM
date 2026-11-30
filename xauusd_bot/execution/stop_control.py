"""Emergency STOP ALL TRADING latch (brief: "Implement an emergency STOP ALL TRADING control").

One flag in the database. While it is set, the executor sends no new order of any kind and
any approval waiting in MANUAL_APPROVAL mode is cancelled. The flag:

* survives engine and service restarts and VPS reboots (it lives in the database);
* takes effect at once when set from a dashboard (the API writes it directly, so it works
  even while the engine is restarting) or from the command line (``xauusd-bot stop-trading``,
  which needs neither the engine nor the API);
* is cleared only on purpose: RESUME must carry ``RESUME_CONFIRMATION``, and the command
  line needs ``--confirm``.

It does not close open positions: their stop loss and take profit stay at the broker.
No order code here.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from ..database.repository import Repository

PAUSED_FLAG = "trading_paused"  # name kept from Phase 4, so a stop set by an older version still holds
STOP_INFO_FLAG = "trading_stop_info"
RESUME_CONFIRMATION = "RESUME TRADING"
STOP_REASON = "EMERGENCY STOP is on: all new orders are blocked"


def is_stopped(repo: Repository) -> bool:
    return repo.get_flag(PAUSED_FLAG, "0") == "1"


def stop_info(repo: Repository) -> dict[str, Any] | None:
    """When, from where and why the stop was set; None when trading is not stopped."""
    if not is_stopped(repo):
        return None
    raw = repo.get_flag(STOP_INFO_FLAG, "")
    try:
        info = json.loads(raw) if raw else {}
    except ValueError:
        info = {}
    return {"since_utc": info.get("since_utc"), "source": info.get("source", "unknown"),
            "reason": info.get("reason", "")}


def stop_all_trading(repo: Repository, source: str, reason: str = "") -> bool:
    """Set the latch. Returns True if trading was running and is now stopped."""
    if is_stopped(repo):
        return False
    info = {"since_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "source": source,
            "reason": reason}
    repo.set_flag(STOP_INFO_FLAG, json.dumps(info))
    repo.set_flag(PAUSED_FLAG, "1")
    repo.add_event("EXECUTION", "EMERGENCY_STOP",
                   f"STOP ALL TRADING from {source}{': ' + reason if reason else ''}. No new orders until resumed; "
                   "open positions keep their stop loss and take profit.", info)
    return True


def resume_trading(repo: Repository, source: str, confirmation: str | None) -> tuple[bool, str]:
    """Clear the latch, only with the exact confirmation text."""
    if (confirmation or "").strip().upper() != RESUME_CONFIRMATION:
        return False, f"Resume refused: it must be confirmed with '{RESUME_CONFIRMATION}'"
    if not is_stopped(repo):
        return True, "Trading was not stopped"
    previous = stop_info(repo)
    repo.set_flag(PAUSED_FLAG, "0")
    repo.set_flag(STOP_INFO_FLAG, "")
    repo.add_event("EXECUTION", "TRADING_RESUMED", f"Trading resumed from {source}. Every other safeguard still "
                   "applies (auto-trading switch, demo-only, daily guard, exposure).", {"previous_stop": previous})
    return True, "Trading resumed"
