"""Run the Python side of a parity check and write the report."""

from __future__ import annotations

import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..backtesting.runner import BacktestConfig, run_backtest
from ..config.defect_fixes import NONE, DefectFixes
from ..config.trading_parameters import M36Parameters
from ..core.models import Candle, Timeframe
from .compare import KINDS, ParityResult, compare_logs
from .ea_logs import LogLine

LIKELY_CAUSE = {
    "sweep": "different bars (check both sides used the same terminal history), or a different liquidity map "
             "(run tools/compare_levels.py at that time)",
    "duplicate_sweep": "a sweep registered on a different timeframe first; compare the sweep lines just before it",
    "setup_started": "the sweep differs, or the previous candidate on that timeframe is in a different state",
    "superseded": "a newer sweep was registered on one side only",
    "displacement": "ATR or candle values differ; compare the candle in the message on both sides",
    "structure": "structure lookback window differs (bars missing on one side?)",
    "fvg": "FVG search window or minimum gap differs",
    "fvg_invalidated": "candle close differs, or the FVG bounds differ",
    "rejection": "wick/body values or the FVG touch differ",
    "expired": "bar counting differs (missing bars, weekend or session gaps)",
    "invalidated": "opposite BOS seen on one side only",
    "lifecycle": "see the matching setup line; exposure lines depend on the tester account",
    "order": "trading settings differ (InpEnableAutoTrading, spread, balance) or an earlier difference",
    "observation": "unlinked observations depend on the same candle analysis as the setup steps",
}


def _t(ts: int | None) -> str:
    return "" if ts is None else datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def python_log(params: M36Parameters, bars: dict[Timeframe, list[Candle]], start: int, end: int,
               cfg: BacktestConfig, trading: bool = False, progress=None, fixes: DefectFixes = NONE) -> list[LogLine]:
    r = run_backtest(params, bars, start, end, cfg, progress, trading=trading, fixes=fixes)
    return [LogLine(t, m, f"python:{c}") for t, c, m in r.strategy_log]


def to_dict(res: ParityResult, limit: int = 200) -> dict[str, Any]:
    first = res.first_difference()
    return {
        "identical": res.identical,
        "period": {"from": _t(res.start), "to": _t(res.end)},
        "tolerance_seconds": res.tolerance,
        "ignored_kinds": res.ignored,
        "table": res.table(),
        "matched_time_offsets_seconds": dict(sorted(res.time_offsets.items())),
        "first_difference": first.to_dict() | {"likely_cause": LIKELY_CAUSE.get(first.kind, "")} if first else None,
        "differences": [d.to_dict() for d in res.differences[:limit]],
        "differences_total": len(res.differences),
    }


def write_parity_report(res: ParityResult, out_dir: Path, inputs: dict[str, Any]) -> dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    d = to_dict(res) | {"inputs": inputs}
    (out / "parity.json").write_text(json.dumps(d, indent=2, default=str), encoding="utf-8")
    with (out / "differences.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["time", "kind", "status", "m36_1_time", "m36_1", "python_time", "python", "m36_1_source"])
        for x in res.differences:
            w.writerow([_t(x.time), x.kind, x.status, _t(x.ea.time if x.ea else None), x.ea.message if x.ea else "",
                        _t(x.py.time if x.py else None), x.py.message if x.py else "", x.ea.source if x.ea else ""])
    (out / "parity_report.md").write_text(markdown(d), encoding="utf-8")
    return d


def markdown(d: dict[str, Any]) -> str:
    verdict = ("**Identical**: every compared M36.1 event has a matching Python event and vice versa."
               if d["identical"] else f"**{d['differences_total']} differences.** Start with the first one: "
               "later differences are often its consequences.")
    lines = [f"# M36.1 vs Python signal parity, {d['period']['from']} to {d['period']['to']} (server time)", "",
             verdict, "",
             "| Event kind | M36.1 | Python | Matched | Text differs | M36.1 only | Python only |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    lines += [f"| {r['kind']} | {r['m36_1']} | {r['python']} | {r['matched']} | {r['text_differs']} | "
              f"{r['m36_1_only']} | {r['python_only']} |" for r in d["table"]]
    f = d["first_difference"]
    if f:
        lines += ["", "## First difference", "",
                  f"* Kind: {f['kind']}, {f['status']}, at {_t(f['time'])}",
                  f"* M36.1 ({_t(f['m36_1_time'])}, {f['m36_1_source']}): `{f['m36_1'] or '-'}`",
                  f"* Python ({_t(f['python_time'])}): `{f['python'] or '-'}`",
                  f"* Where to look: {f['likely_cause'] or 'compare the lines just before it'}"]
    lines += ["", "## Settings", "",
              f"* Time tolerance: {d['tolerance_seconds']} s (M36.1 runs every second, the replay every minute).",
              f"* Matched time offsets (Python minus M36.1, seconds): {d['matched_time_offsets_seconds']}",
              f"* Not compared: {', '.join(d['ignored_kinds'])}. `python_only` are lines M36.1 does not have "
              "(the READY signal); risk previews depend on balance and spread modelling.",
              f"* Inputs: {json.dumps(d['inputs'], default=str)}",
              "", "All differences are in `differences.csv`. Kinds: " + ", ".join(n for n, _ in KINDS) + "."]
    return "\n".join(lines) + "\n"


def compare_with_python(ea: list[LogLine], params: M36Parameters, bars: dict[Timeframe, list[Candle]], start: int,
                        end: int, cfg: BacktestConfig, tolerance: int, ignored: frozenset[str],
                        trading: bool = False, progress=None, fixes: DefectFixes = NONE) -> ParityResult:
    py = python_log(params, bars, start, end, cfg, trading, progress, fixes)
    return compare_logs(ea, py, start, end, tolerance, ignored)
