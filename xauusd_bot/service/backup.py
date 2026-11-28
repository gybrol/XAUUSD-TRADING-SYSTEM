"""Consistent SQLite backups (the online backup API is safe while the engine is writing)."""

from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

PREFIX = "xauusd_bot_"


def backup_database(db_path: str | Path, backup_dir: str | Path, keep_days: int = 14,
                    now: float | None = None) -> Path:
    now = time.time() if now is None else now
    out_dir = Path(backup_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.fromtimestamp(now, tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
    target = out_dir / f"{PREFIX}{stamp}.sqlite3"
    src = sqlite3.connect(f"file:{Path(db_path).as_posix()}?mode=ro", uri=True, timeout=10.0)
    try:
        dst = sqlite3.connect(str(target))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    prune_backups(out_dir, keep_days, now)
    return target


def prune_backups(backup_dir: Path, keep_days: int, now: float) -> list[Path]:
    removed = []
    if keep_days <= 0:
        return removed
    for f in backups(backup_dir)[:-1]:  # never delete the newest one
        if now - f.stat().st_mtime > keep_days * 86400:
            f.unlink()
            removed.append(f)
    return removed


def backups(backup_dir: str | Path) -> list[Path]:
    d = Path(backup_dir)
    return sorted(d.glob(f"{PREFIX}*.sqlite3")) if d.exists() else []


def last_backup_age(backup_dir: str | Path, now: float | None = None) -> float | None:
    files = backups(backup_dir)
    if not files:
        return None
    return (time.time() if now is None else now) - files[-1].stat().st_mtime
