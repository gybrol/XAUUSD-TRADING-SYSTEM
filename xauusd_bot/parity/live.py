"""Live (demo) engine against a replay of the same period.

The engine writes its strategy log (sweeps, setup steps, lifecycle) to the database with the
broker server time. A replay of the same period through the same engine, on the history that
the same MT5 terminal holds, should produce the same lines. Where it does not, the cause is
usually data (bars that changed or arrived late, a tick-based spread) or timing (the engine
was not running, or the terminal froze), and the first difference shows where to look.

This checks the live run's consistency. It is not a parity check against M36.1 (that is
``xauusd-bot parity``) and it does not judge results.
"""

from __future__ import annotations

from typing import Any

from ..backtesting.runner import STRATEGY_LOG_CATEGORIES
from ..database.repository import Repository
from .compare import DEFAULT_IGNORED
from .ea_logs import LogLine

# Orders and exposure lines depend on the live account and fills, which a replay cannot reproduce.
LIVE_IGNORED = DEFAULT_IGNORED | {"lifecycle", "order"}

LIVE_LIKELY_CAUSE = {
    "sweep": "different bars: download the history again after the period ends (the terminal may have "
             "corrected bars), or the engine was not running then (see the engine starts)",
    "setup_started": "the sweep differs, or the engine restarted and lost the candidate state it held",
    "expired": "bar counting differs: a missing or late bar on one side",
}

LIVE_MISSING_CAUSE = ("the live log has nothing at that time: check whether the engine was running and connected "
                      "then (engine starts are listed under Inputs; `xauusd-bot demo-report` counts disconnections)")


def live_log(repo: Repository, start: int, end: int) -> list[LogLine]:
    """The live engine's strategy log lines with a server time inside [start, end]."""
    return [LogLine(e["server_time"], e["message"], f"live:{e['category']}#{e['id']}")
            for e in repo.all_events(STRATEGY_LOG_CATEGORIES)
            if e["server_time"] is not None and start <= e["server_time"] <= end]


def engine_starts(repo: Repository) -> list[str]:
    """UTC times the engine started: the replay keeps state the live engine lost at each restart."""
    return [e["created_utc"] for e in repo.all_events(["SYSTEM"]) if e["event"] == "ENGINE_START"]


def live_inputs(repo: Repository, data: str, start: int, end: int) -> dict[str, Any]:
    return {"live_database": str(getattr(repo, "path", "")), "data": data, "engine_starts_utc": engine_starts(repo),
            "live_lines_in_period": len(live_log(repo, start, end))}
