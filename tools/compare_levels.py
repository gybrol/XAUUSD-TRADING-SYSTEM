"""Compare M36.1's liquidity map with the Python map (Phase 1 acceptance test I3).

Usage:
  1. In MT5, run tools/mql5/M36_LevelDump.mq5 as a Script on the XAUUSDm chart.
     It writes  <MT5 Common Files>/XLS_M36_XAUUSDm_levels.csv
     (Common Files is usually C:/Users/<you>/AppData/Roaming/MetaQuotes/Terminal/Common/Files).
  2. Within the same minute:  xauusd-bot check --output check.json
  3. python tools/compare_levels.py "<path to levels.csv>" check.json

Exit code 0 when the maps are identical (order, name, side, price, formed time).
Run steps 1 and 2 close together: a new M15/H1 bar between them can legitimately
change the swing levels. If they differ, run both again before investigating.
"""

from __future__ import annotations

import csv
import json
import sys

SOURCES = {0: "PREVIOUS DAY", 1: "ASIAN", 2: "H1 SWING", 3: "M15 SWING"}


def load_mql(path: str) -> list[tuple]:
    with open(path, newline="", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh, delimiter=";"))
    return [
        (r["name"], r["side"], round(float(r["price"]), 6), int(r["formed"]), SOURCES[int(r["source"])]) for r in rows
    ]


def load_py(path: str) -> list[tuple]:
    with open(path, encoding="utf-8") as fh:
        report = json.load(fh)
    return [(x["name"], x["side"], round(float(x["price"]), 6), int(x["formed"]), x["source"])
            for x in report.get("liquidity", [])]


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__)
        return 2
    mql, py = load_mql(argv[1]), load_py(argv[2])
    print(f"M36.1 levels: {len(mql)}   Python levels: {len(py)}")
    width = max(len(mql), len(py))
    mismatches = 0
    for i in range(width):
        a = mql[i] if i < len(mql) else None
        b = py[i] if i < len(py) else None
        same = a == b
        mismatches += not same
        print(f"{'OK ' if same else 'DIFF'} {i:2d}  M36.1={a}  Python={b}")
    print("RESULT:", "IDENTICAL" if mismatches == 0 else f"{mismatches} difference(s)")
    return 0 if mismatches == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
