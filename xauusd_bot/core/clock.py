"""Server-time helpers.

MT5 timestamps are broker server wall-clock time encoded as epoch seconds. Decoding
them with UTC gives the server's calendar fields (year, day, hour), which is what
M36.1's TimeToStruct() does.

The server UTC offset is *measured*, never assumed: compare a fresh tick's server
time with the real UTC clock. It is used for display and diagnostics only; the
strategy works in server time like the EA.
"""

from __future__ import annotations

import time as _time
from dataclasses import dataclass
from datetime import datetime, timezone


@dataclass(frozen=True, slots=True)
class ServerTimeParts:
    year: int
    mon: int
    day: int
    hour: int
    min: int
    sec: int
    day_of_week: int  # 0 = Sunday, as in MqlDateTime

    @property
    def date_key(self) -> int:
        # M36.1 line 513: year*10000 + mon*100 + day
        return self.year * 10000 + self.mon * 100 + self.day


def server_parts(ts: int) -> ServerTimeParts:
    d = datetime.fromtimestamp(ts, tz=timezone.utc)
    return ServerTimeParts(d.year, d.month, d.day, d.hour, d.minute, d.second, (d.weekday() + 1) % 7)


def server_day_start(ts: int) -> int:
    """Server midnight of the day containing ``ts`` (GetDailyGuardStatus, lines 1519-1521)."""
    return ts - (ts % 86400)


def format_server(ts: int) -> str:
    if not ts:
        return "-"
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


@dataclass(frozen=True, slots=True)
class ServerOffset:
    seconds: int | None
    tick_age_seconds: float | None
    reliable: bool
    note: str

    @property
    def text(self) -> str:
        if self.seconds is None:
            return "UNKNOWN"
        sign = "+" if self.seconds >= 0 else "-"
        s = abs(self.seconds)
        return f"UTC{sign}{s // 3600:02d}:{(s % 3600) // 60:02d}"

    def to_dict(self) -> dict:
        return {
            "seconds": self.seconds,
            "text": self.text,
            "tick_age_seconds": self.tick_age_seconds,
            "reliable": self.reliable,
            "note": self.note,
        }


def measure_server_offset(
    tick_server_time: int | None,
    tick_is_new: bool,
    utc_now: float | None = None,
    previous: ServerOffset | None = None,
) -> ServerOffset:
    """Estimate the server UTC offset, rounded to the nearest 15 minutes.

    Only a tick that has just changed (``tick_is_new``) is a valid sample: it was
    stamped by the server moments ago. On a closed market the last tick can be days
    old, so a stale tick never produces a new estimate; the previous one is kept.
    """
    now = _time.time() if utc_now is None else utc_now
    if not tick_server_time:
        return previous or ServerOffset(None, None, False, "no tick available")
    raw = tick_server_time - now
    if not tick_is_new:
        if previous is not None:
            return previous
        return ServerOffset(None, None, False, "waiting for a new tick (market may be closed)")
    rounded = int(round(raw / 900.0)) * 900
    if abs(rounded) > 14 * 3600:
        return ServerOffset(None, raw, False, f"implausible offset {raw:.0f}s; check the PC clock")
    return ServerOffset(rounded, abs(raw - rounded), True, "measured from a new tick")
