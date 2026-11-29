"""Read M36.1's own logs.

* Strategy Tester journal (``Tester/<agent>/logs/YYYYMMDD.log``, or the Journal tab saved as a
  file): every ``Print("[XLS M36] ", message)`` line, stamped with the *simulated* server time.
  This is the complete record: sweeps, setup steps, lifecycle events and risk previews.
* ``XLS_M36_<symbol>_lifecycle.csv`` from Common Files: lifecycle events only
  (superseded, expired, invalidated, execution blocked, orders, exposure).

MT5 writes logs as UTF-16 LE; UTF-8 is accepted too.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

TAG = "[XLS M36] "
_TESTER_LINE = re.compile(r"(\d{4}\.\d{2}\.\d{2} \d{2}:\d{2}:\d{2})(?:\.\d+)?\s+\[XLS M36\] (.*)$")


@dataclass(frozen=True, slots=True)
class LogLine:
    time: int  # server time, seconds
    message: str
    source: str = ""  # file:line, for the report


def mql_to_ts(text: str) -> int:
    fmt = "%Y.%m.%d %H:%M:%S" if text.count(":") == 2 else "%Y.%m.%d %H:%M"
    return int(datetime.strptime(text, fmt).replace(tzinfo=timezone.utc).timestamp())


def read_text(path: str | Path) -> str:
    raw = Path(path).read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    if len(raw) > 1 and raw[1:2] == b"\x00":  # UTF-16 LE without BOM
        return raw.decode("utf-16-le")
    return raw.decode("utf-8-sig", errors="replace")


def parse_tester_journal(path: str | Path) -> list[LogLine]:
    out = []
    name = Path(path).name
    for n, line in enumerate(read_text(path).splitlines(), 1):
        m = _TESTER_LINE.search(line.rstrip())
        if m:
            out.append(LogLine(mql_to_ts(m.group(1)), m.group(2).rstrip(), f"{name}:{n}"))
    return out


def parse_lifecycle_csv(path: str | Path) -> list[LogLine]:
    """``time;symbol;setupId;event;reason`` rows, as ``LIFECYCLE | time | id | event | reason`` lines."""
    out = []
    name = Path(path).name
    for n, line in enumerate(read_text(path).splitlines(), 1):
        f = line.split(";", 4)
        if len(f) < 5 or not re.match(r"\d{4}\.\d{2}\.\d{2}", f[0]):
            continue
        out.append(LogLine(mql_to_ts(f[0]), f"LIFECYCLE | {f[0]} | {f[2]} | {f[3]} | {f[4]}", f"{name}:{n}"))
    return out
