"""Compare two strategy logs line by line.

Each message is classified (sweep, setup steps, lifecycle, ...). Lines are matched when the
message text is identical (after removing the seconds-precision time that lifecycle lines
carry) and the times are within ``tolerance`` seconds: M36.1 runs every second, the replay
once a minute at the minute's open, so the same event can be stamped up to a minute apart.

Unmatched lines with the same kind and the same SETUP_ID / SWEEP_ID on both sides are
reported as "text differs" (the event happened, but a value in it differs). The rest are
"M36.1 only" or "Python only". The earliest difference matters most: later differences are
often its consequences.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

from .ea_logs import LogLine

# kind, test on the message; first match wins
KINDS: list[tuple[str, Any]] = [
    ("python_only", lambda m: " | READY SIGNAL " in m),
    ("new_bar", lambda m: m.startswith("New ") and " closed candle at " in m),
    ("risk_preview", lambda m: m.startswith("Risk preview ")),
    ("lifecycle", lambda m: m.startswith("LIFECYCLE | ")),
    ("sweep", lambda m: m.startswith("SWEEP_ID=")),
    ("duplicate_sweep", lambda m: m.startswith("Duplicate timeframe observation suppressed")),
    ("observation", lambda m: m.startswith("UNLINKED ")),
    ("setup_started", lambda m: "SETUP_ID=" in m and "Canonical setup started" in m),
    ("superseded", lambda m: "SETUP_ID=" in m and "SUPERSEDED" in m),
    ("displacement", lambda m: "SETUP_ID=" in m and "displacement confirmed" in m),
    ("structure", lambda m: "SETUP_ID=" in m and "| Chronological " in m and " on M" in m
     and "FVG" not in m and "displacement" not in m),
    ("fvg", lambda m: "SETUP_ID=" in m and "FVG formed" in m),
    ("fvg_invalidated", lambda m: "SETUP_ID=" in m and "FVG invalidated" in m),
    ("rejection", lambda m: "SETUP_ID=" in m and "rejection confirmed" in m),
    ("expired", lambda m: "SETUP_ID=" in m and "expired" in m),
    ("invalidated", lambda m: "SETUP_ID=" in m and "invalidated" in m),
    ("order", lambda m: "SETUP_ID=" in m and "ORDER" in m),
    ("setup_other", lambda m: "SETUP_ID=" in m),
]
DEFAULT_IGNORED = frozenset({"python_only", "new_bar", "risk_preview"})
_LIFECYCLE_TIME = re.compile(r"^LIFECYCLE \| \d{4}\.\d{2}\.\d{2} \d{2}:\d{2}:\d{2} \| ")
_ID = re.compile(r"(?:SETUP_ID|SWEEP_ID)=([^|]+?) \|")


def kind_of(message: str) -> str:
    for name, test in KINDS:
        if test(message):
            return name
    return "other"


def normalise(message: str) -> str:
    return _LIFECYCLE_TIME.sub("LIFECYCLE | ", message.strip())


def ident(message: str) -> str:
    m = _ID.search(message + " |")
    if m:
        return m.group(1).strip()
    if message.startswith("LIFECYCLE | "):
        parts = message.split(" | ")
        return parts[2] if len(parts) > 2 else ""
    return ""


@dataclass
class Difference:
    kind: str
    status: str  # "M36.1 only", "Python only", "text differs"
    time: int
    ea: LogLine | None = None
    py: LogLine | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "status": self.status, "time": self.time,
                "m36_1": self.ea.message if self.ea else "", "m36_1_time": self.ea.time if self.ea else None,
                "m36_1_source": self.ea.source if self.ea else "",
                "python": self.py.message if self.py else "", "python_time": self.py.time if self.py else None}


@dataclass
class ParityResult:
    start: int
    end: int
    tolerance: int
    ignored: list[str]
    matched: Counter = field(default_factory=Counter)
    ea_total: Counter = field(default_factory=Counter)
    py_total: Counter = field(default_factory=Counter)
    differences: list[Difference] = field(default_factory=list)
    time_offsets: Counter = field(default_factory=Counter)  # python time - M36.1 time, for matched lines

    @property
    def identical(self) -> bool:
        return not self.differences

    def first_difference(self) -> Difference | None:
        return min(self.differences, key=lambda d: d.time) if self.differences else None

    def table(self) -> list[dict[str, Any]]:
        kinds = sorted(set(self.ea_total) | set(self.py_total), key=lambda k: [n for n, _ in KINDS].index(k)
                       if k in [n for n, _ in KINDS] else 99)
        diff = Counter((d.kind, d.status) for d in self.differences)
        return [{"kind": k, "m36_1": self.ea_total[k], "python": self.py_total[k], "matched": self.matched[k],
                 "text_differs": diff[(k, "text differs")], "m36_1_only": diff[(k, "M36.1 only")],
                 "python_only": diff[(k, "Python only")]} for k in kinds]


def compare_logs(ea: list[LogLine], py: list[LogLine], start: int, end: int, tolerance: int = 90,
                 ignored: frozenset[str] = DEFAULT_IGNORED) -> ParityResult:
    res = ParityResult(start, end, tolerance, sorted(ignored))

    def keep(lines: list[LogLine], total: Counter) -> list[tuple[str, str, LogLine]]:
        out = []
        for line in sorted(lines, key=lambda x: x.time):
            if not (start <= line.time <= end):
                continue
            k = kind_of(line.message)
            if k in ignored:
                continue
            total[k] += 1
            out.append((k, normalise(line.message), line))
        return out

    ea_rows = keep(ea, res.ea_total)
    py_rows = keep(py, res.py_total)

    # 1. exact text, nearest time within tolerance
    py_by_text: dict[str, list[int]] = defaultdict(list)
    for i, (_, text, _) in enumerate(py_rows):
        py_by_text[text].append(i)
    used_py: set[int] = set()
    ea_left: list[int] = []
    for i, (k, text, line) in enumerate(ea_rows):
        best = None
        for j in py_by_text.get(text, []):
            if j in used_py:
                continue
            dt = abs(py_rows[j][2].time - line.time)
            if dt <= tolerance and (best is None or dt < best[0]):
                best = (dt, j)
        if best is None:
            ea_left.append(i)
        else:
            used_py.add(best[1])
            res.matched[k] += 1
            res.time_offsets[py_rows[best[1]][2].time - line.time] += 1

    # 2. same kind and same setup / sweep id: the event happened on both sides, but differs
    for i in ea_left:
        k, text, line = ea_rows[i]
        key = ident(line.message)
        twin = None
        if key:
            for j, (k2, _, pl) in enumerate(py_rows):
                if j not in used_py and k2 == k and ident(pl.message) == key and \
                        abs(pl.time - line.time) <= max(tolerance, 3600):
                    twin = j
                    break
        if twin is None:
            res.differences.append(Difference(k, "M36.1 only", line.time, ea=line))
        else:
            used_py.add(twin)
            res.differences.append(Difference(k, "text differs", line.time, ea=line, py=py_rows[twin][2]))
    for j, (k, _, pl) in enumerate(py_rows):
        if j not in used_py:
            res.differences.append(Difference(k, "Python only", pl.time, py=pl))
    res.differences.sort(key=lambda d: (d.time, d.status))
    return res
