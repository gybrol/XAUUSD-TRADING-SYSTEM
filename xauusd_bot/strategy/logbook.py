"""Strategy logging with M36.1's wording and formats.

* ``log_event``        LogEvent (228-246): messages containing "SETUP_ID=" enter the
                       5-line setup history; everything goes to the event sink.
* ``record_lifecycle`` RecordLifecycle (248-269): 8-line lifecycle history plus one
                       CSV row per event, same columns as M36.1's
                       ``XLS_M36_<symbol>_lifecycle.csv`` (time;symbol;setupId;event;reason).
* ``ts`` / ``px``      TimeToString(TIME_DATE|TIME_MINUTES) and DoubleToString(price, digits),
                       so Python and EA log lines can be compared directly.

The sink is a callable ``sink(category, event, message, detail)``; the engine wires
it to the SQLite event log.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path

SETUP_HISTORY_COUNT = 5  # line 164
LIFECYCLE_HISTORY_COUNT = 8  # line 181

Sink = Callable[[str, str, str, object], None]


def mql_time(ts: int, seconds: bool = False) -> str:
    d = datetime.fromtimestamp(ts, tz=timezone.utc)
    return d.strftime("%Y.%m.%d %H:%M:%S" if seconds else "%Y.%m.%d %H:%M")


class LogBook:
    def __init__(self, symbol: str, digits: int, sink: Sink | None = None,
                 lifecycle_csv: Path | None = None):
        self.symbol = symbol
        self.digits = digits
        self.sink = sink
        self.lifecycle_csv = lifecycle_csv
        self.now = 0  # TimeCurrent() for this cycle, set by the strategy engine
        self.setup_history: list[str] = []
        self.lifecycle_history: list[str] = []

    def ts(self, t: int) -> str:
        return mql_time(t)

    def px(self, price: float) -> str:
        return f"{price:.{self.digits}f}"

    def log_event(self, message: str) -> None:
        if "SETUP_ID=" in message:
            entry = message if len(message) <= 145 else message[:142] + "..."
            self.setup_history.insert(0, entry)
            del self.setup_history[SETUP_HISTORY_COUNT:]
            category = "SETUP"
        elif message.startswith("SWEEP_ID=") or message.startswith("Duplicate timeframe"):
            category = "SWEEP"
        else:
            category = "OBSERVATION"
        if self.sink:
            self.sink(category, "LOG_EVENT", message, None)

    def record_lifecycle(self, setup_id: str, event_name: str, reason: str) -> None:
        line = f"{mql_time(self.now, True)} | {setup_id} | {event_name} | {reason}"
        self.lifecycle_history.insert(0, line)
        del self.lifecycle_history[LIFECYCLE_HISTORY_COUNT:]
        if self.lifecycle_csv is not None:
            self.lifecycle_csv.parent.mkdir(parents=True, exist_ok=True)
            # MQL5 FileWrite(...,';') joins fields without quoting; do the same.
            with self.lifecycle_csv.open("a", encoding="utf-8") as fh:
                fh.write(";".join([mql_time(self.now, True), self.symbol, setup_id, event_name, reason]) + "\n")
        if self.sink:
            self.sink("LIFECYCLE", event_name, f"LIFECYCLE | {line}", {"setup_id": setup_id, "reason": reason})
