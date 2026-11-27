"""SQLite persistence: latest engine snapshot and the searchable event log.

One engine process writes; the API and dashboards only read. WAL mode lets
readers work while the engine writes.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS latest_snapshot (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    snapshot_id INTEGER NOT NULL,
    created_utc TEXT NOT NULL,
    body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_utc TEXT NOT NULL,
    server_time INTEGER,
    category TEXT NOT NULL,
    event TEXT NOT NULL,
    message TEXT NOT NULL,
    detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_category ON events(category, id);
"""


def utc_now_iso() -> str:
    return datetime.now(tz=timezone.utc).isoformat(timespec="seconds")


class Repository:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        if str(self.path) != ":memory:":
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._db = sqlite3.connect(str(self.path), check_same_thread=False, timeout=5.0)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            if str(self.path) != ":memory:":
                self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(_SCHEMA)
            self._db.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),)
            )
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # Snapshots ---------------------------------------------------------
    def save_snapshot(self, snapshot: dict[str, Any]) -> None:
        body = json.dumps(snapshot, separators=(",", ":"))
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO latest_snapshot(id, snapshot_id, created_utc, body) VALUES (1, ?, ?, ?)",
                (int(snapshot.get("snapshot_id", 0)), snapshot.get("created_utc", utc_now_iso()), body),
            )
            self._db.commit()

    def latest_snapshot(self) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute("SELECT body FROM latest_snapshot WHERE id = 1").fetchone()
        return json.loads(row["body"]) if row else None

    # Events ------------------------------------------------------------
    def add_event(
        self, category: str, event: str, message: str, detail: Any = None, server_time: int | None = None
    ) -> int:
        with self._lock:
            cur = self._db.execute(
                "INSERT INTO events(created_utc, server_time, category, event, message, detail) VALUES (?,?,?,?,?,?)",
                (
                    utc_now_iso(),
                    server_time,
                    category,
                    event,
                    message,
                    json.dumps(detail, separators=(",", ":")) if detail is not None else None,
                ),
            )
            self._db.commit()
            return int(cur.lastrowid)

    def events(self, limit: int = 100, category: str | None = None, search: str | None = None) -> list[dict]:
        sql = "SELECT * FROM events"
        where, args = [], []
        if category:
            where.append("category = ?")
            args.append(category)
        if search:
            where.append("(message LIKE ? OR event LIKE ? OR detail LIKE ?)")
            args += [f"%{search}%"] * 3
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(max(1, min(int(limit), 1000)))
        with self._lock:
            rows = self._db.execute(sql, args).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["detail"] = json.loads(d["detail"]) if d["detail"] else None
            out.append(d)
        return out
