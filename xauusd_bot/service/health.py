"""``xauusd-bot health``: is the bot running and able to trade? Read from the database only.

Exit code: 0 OK, 1 warnings, 2 critical (for Task Scheduler or any monitor).
"""

from __future__ import annotations

import json
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from ..config.settings import AppSettings
from ..database.repository import Repository
from .backup import last_backup_age

OK, WARN, CRIT = "OK", "WARNING", "CRITICAL"
SNAPSHOT_STALE_SECONDS = 30
MIN_FREE_DISK_BYTES = 1_000_000_000


def _age(iso: str | None, now: float) -> float | None:
    if not iso:
        return None
    return now - datetime.fromisoformat(iso).timestamp()


def health_report(settings: AppSettings, repo: Repository, now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else now
    checks: list[dict[str, Any]] = []

    def add(name: str, status: str, detail: str) -> None:
        checks.append({"check": name, "status": status, "detail": detail})

    snap = repo.latest_snapshot()
    age = _age(snap.get("created_utc") if snap else None, now)
    if snap is None:
        add("engine", CRIT, "no snapshot in the database: the engine has never run with this XLS_DB_PATH")
    elif age is not None and age > SNAPSHOT_STALE_SECONDS:
        add("engine", CRIT, f"last snapshot {age:.0f} s old: engine stopped or hung")
    else:
        add("engine", OK, f"snapshot {snap.get('snapshot_id')} ({age:.0f} s old), version {snap.get('app_version')}")

    if snap:
        conn = snap.get("connection") or {}
        if conn.get("connected"):
            add("mt5", OK, f"connected, data source {snap.get('data_source')}")
        else:
            add("mt5", CRIT, f"not connected: {conn.get('error') or 'unknown'}")
        if snap.get("data_source") == "SYNTHETIC":
            add("data", WARN, "SYNTHETIC data: not connected to a broker")
        acct = snap.get("account") or {}
        if acct:
            add("account", OK if acct.get("trade_mode_text") == "DEMO" else WARN,
                f"{acct.get('trade_mode_text')} account, equity {acct.get('equity')} {acct.get('currency')}")
        trading = snap.get("trading") or {}
        add("mode", OK, f"{trading.get('mode', '?')}, orders {'possible' if trading.get('can_send') else 'off'}")
        if trading.get("paused"):
            stop = trading.get("stop") or {}
            add("paused", WARN, f"EMERGENCY STOP is on since {stop.get('since_utc') or '?'} "
                                f"(from {stop.get('source') or '?'}): no new orders")
        guard = snap.get("daily_guard") or {}
        if guard and guard.get("ok") is False:
            add("daily_guard", WARN, guard.get("reason") or "daily guard blocks trading")

    errors = [e for e in repo.events(limit=200, category="SYSTEM") if e["event"] == "CYCLE_ERROR"
              and (_age(e["created_utc"], now) or 1e9) < 900]
    add("errors", WARN if errors else OK, f"{len(errors)} engine errors in the last 15 minutes")

    b_age = last_backup_age(settings.backup_dir, now)
    limit = settings.backup_every_hours * 3600 + 7200
    if b_age is None:
        add("backup", WARN, f"no backup in {settings.backup_dir}")
    else:
        add("backup", WARN if b_age > limit else OK, f"last backup {b_age / 3600:.1f} h ago")

    probe = settings.db_path.parent if settings.db_path.parent.exists() else Path(".")
    free = shutil.disk_usage(probe).free
    add("disk", WARN if free < MIN_FREE_DISK_BYTES else OK, f"{free / 1e9:.1f} GB free")

    status = CRIT if any(c["status"] == CRIT for c in checks) else WARN if any(
        c["status"] == WARN for c in checks) else OK
    return {"status": status, "checked_utc": datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds"),
            "checks": checks}


def exit_code(report: dict[str, Any]) -> int:
    return {OK: 0, WARN: 1, CRIT: 2}[report["status"]]


def as_text(report: dict[str, Any]) -> str:
    lines = [f"Overall: {report['status']}"]
    lines += [f"  {c['status']:<8} {c['check']:<12} {c['detail']}" for c in report["checks"]]
    return "\n".join(lines)


def as_json(report: dict[str, Any]) -> str:
    return json.dumps(report, indent=2)
