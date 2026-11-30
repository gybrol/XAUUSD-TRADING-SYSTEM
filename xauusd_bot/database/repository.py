"""SQLite persistence: latest engine snapshot, event log, orders and dashboard commands.

One engine process owns MT5 and writes snapshots, events and orders. The API writes
only to the ``commands`` table (approve, reject, pause, resume); the engine reads and
answers those commands. WAL mode lets readers work while the engine writes.

Idempotency: an order row is written with status SENDING *before* the order is sent.
A unique index allows only one SENDING or ACCEPTED row per (setup ID, attempt), so the
same attempt can never be sent twice, even after a crash or restart in the middle of a
send. Attempt 1 is the only attempt unless re-entry is switched on (XLS_ALLOW_SETUP_REENTRY).
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 3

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
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_utc TEXT NOT NULL,
    updated_utc TEXT NOT NULL,
    server_time INTEGER,
    setup_id TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    side TEXT NOT NULL,
    volume REAL NOT NULL,
    stop_loss REAL NOT NULL,
    take_profit REAL NOT NULL,
    mode TEXT NOT NULL,
    status TEXT NOT NULL,
    retcode INTEGER,
    deal INTEGER,
    order_ticket INTEGER,
    price REAL,
    message TEXT,
    request TEXT,
    attempt INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS chart (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    snapshot_id INTEGER NOT NULL,
    body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS commands (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_utc TEXT NOT NULL,
    kind TEXT NOT NULL,
    setup_id TEXT,
    payload TEXT,
    status TEXT NOT NULL DEFAULT 'PENDING',
    result TEXT,
    handled_utc TEXT
);
"""

COMMAND_KINDS = ("APPROVE", "REJECT", "PAUSE", "RESUME")


class DuplicateOrderError(Exception):
    """A SENDING or ACCEPTED order already exists for this setup ID."""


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
            self._migrate()
            self._db.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),)
            )
            self._db.commit()

    def _migrate(self) -> None:
        """Schema 2 -> 3: per-attempt idempotency index (re-entry switch)."""
        cols = {r["name"] for r in self._db.execute("PRAGMA table_info(orders)")}
        if "attempt" not in cols:
            self._db.execute("ALTER TABLE orders ADD COLUMN attempt INTEGER NOT NULL DEFAULT 1")
        self._db.execute("DROP INDEX IF EXISTS idx_orders_one_live_per_setup")
        self._db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_live_attempt ON orders(setup_id, attempt) "
                         "WHERE status IN ('SENDING', 'ACCEPTED')")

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

    def all_events(self, categories: list[str]) -> list[dict]:
        """Every event in these categories, oldest first, without a limit (backtests and parity)."""
        marks = ",".join("?" * len(categories))
        with self._lock:
            rows = self._db.execute(f"SELECT * FROM events WHERE category IN ({marks}) ORDER BY id",
                                    list(categories)).fetchall()
        return [dict(r) for r in rows]

    def events_after(self, after_id: int, categories: list[str], limit: int = 200,
                     oldest_first: bool = False) -> list[dict]:
        """Events newer than ``after_id``, in id order. When more than ``limit`` match, the newest
        ones are returned (dashboards), or with ``oldest_first`` the oldest ones (the notifier,
        which must not skip any)."""
        marks = ",".join("?" * len(categories))
        order = "ASC" if oldest_first else "DESC"
        with self._lock:
            rows = self._db.execute(
                f"SELECT * FROM events WHERE id > ? AND category IN ({marks}) ORDER BY id {order} LIMIT ?",
                [after_id, *categories, max(1, min(int(limit), 1000))],
            ).fetchall()
        return [dict(r) for r in (rows if oldest_first else reversed(rows))]

    # Chart candles -----------------------------------------------------
    def save_chart(self, snapshot_id: int, body: dict[str, Any]) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO chart(id, snapshot_id, body) VALUES (1, ?, ?)",
                             (snapshot_id, json.dumps(body, separators=(",", ":"))))
            self._db.commit()

    def latest_chart(self) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute("SELECT snapshot_id, body FROM chart WHERE id = 1").fetchone()
        return None if row is None else {"snapshot_id": row["snapshot_id"], "timeframes": json.loads(row["body"])}

    # Control flags ------------------------------------------------------
    def max_event_id(self) -> int:
        with self._lock:
            row = self._db.execute("SELECT MAX(id) FROM events").fetchone()
        return int(row[0] or 0)

    def get_flag(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self._db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set_flag(self, key: str, value: str) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, value))
            self._db.commit()

    # Orders ------------------------------------------------------------
    def begin_order(self, setup_id: str, timeframe: str, side: str, volume: float, stop_loss: float,
                    take_profit: float, mode: str, request: dict, server_time: int | None = None,
                    attempt: int = 1) -> int:
        now = utc_now_iso()
        with self._lock:
            try:
                cur = self._db.execute(
                    "INSERT INTO orders(created_utc, updated_utc, server_time, setup_id, timeframe, side, volume, "
                    "stop_loss, take_profit, mode, status, request, attempt) VALUES (?,?,?,?,?,?,?,?,?,?,'SENDING',?,?)",
                    (now, now, server_time, setup_id, timeframe, side, volume, stop_loss, take_profit, mode,
                     json.dumps(request, separators=(",", ":")), attempt),
                )
            except sqlite3.IntegrityError as exc:
                self._db.rollback()
                raise DuplicateOrderError(setup_id) from exc
            self._db.commit()
            return int(cur.lastrowid)

    def finish_order(self, order_id: int, status: str, retcode: int | None, deal: int | None,
                     order_ticket: int | None, price: float | None, message: str) -> None:
        with self._lock:
            self._db.execute(
                "UPDATE orders SET updated_utc=?, status=?, retcode=?, deal=?, order_ticket=?, price=?, message=? "
                "WHERE id=?",
                (utc_now_iso(), status, retcode, deal, order_ticket, price, message, order_id),
            )
            self._db.commit()

    def add_order_detail(self, order_id: int, **detail: Any) -> None:
        """Merge bookkeeping values (e.g. send time) into an order's stored request record."""
        with self._lock:
            row = self._db.execute("SELECT request FROM orders WHERE id=?", (order_id,)).fetchone()
            if row is None:
                return
            req = json.loads(row["request"]) if row["request"] else {}
            self._db.execute("UPDATE orders SET request=? WHERE id=?", (json.dumps(req | detail), order_id))
            self._db.commit()

    def all_orders(self) -> list[dict]:
        """Every order row, oldest first, with its request record parsed."""
        with self._lock:
            rows = self._db.execute("SELECT * FROM orders ORDER BY id").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["request"] = json.loads(d["request"]) if d["request"] else {}
            out.append(d)
        return out

    def live_order_for_setup(self, setup_id: str) -> dict | None:
        with self._lock:
            row = self._db.execute(
                "SELECT * FROM orders WHERE setup_id=? AND status IN ('SENDING','ACCEPTED') ORDER BY id DESC",
                (setup_id,),
            ).fetchone()
        return dict(row) if row else None

    def live_orders_for_setup(self, setup_id: str) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM orders WHERE setup_id=? AND status IN ('SENDING','ACCEPTED') ORDER BY id",
                (setup_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def accepted_orders(self) -> list[dict]:
        """Every order the broker accepted, oldest first, with its request (for trade analytics)."""
        with self._lock:
            rows = self._db.execute("SELECT * FROM orders WHERE status='ACCEPTED' ORDER BY id").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["request"] = json.loads(d["request"]) if d["request"] else {}
            out.append(d)
        return out

    def recent_orders(self, limit: int = 20) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM orders ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["request"] = json.loads(d["request"]) if d["request"] else None
            out.append(d)
        return out

    # Commands from the dashboards --------------------------------------
    def add_command(self, kind: str, setup_id: str | None = None, payload: dict | None = None) -> int:
        if kind not in COMMAND_KINDS:
            raise ValueError(f"unknown command {kind!r}")
        with self._lock:
            cur = self._db.execute(
                "INSERT INTO commands(created_utc, kind, setup_id, payload) VALUES (?,?,?,?)",
                (utc_now_iso(), kind, setup_id, json.dumps(payload or {}, separators=(",", ":"))),
            )
            self._db.commit()
            return int(cur.lastrowid)

    def pending_commands(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM commands WHERE status='PENDING' ORDER BY id").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["payload"] = json.loads(d["payload"]) if d["payload"] else {}
            out.append(d)
        return out

    def complete_command(self, command_id: int, status: str, result: str) -> None:
        with self._lock:
            self._db.execute("UPDATE commands SET status=?, result=?, handled_utc=? WHERE id=?",
                             (status, result, utc_now_iso(), command_id))
            self._db.commit()

    def command(self, command_id: int) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM commands WHERE id=?", (command_id,)).fetchone()
        return dict(row) if row else None
