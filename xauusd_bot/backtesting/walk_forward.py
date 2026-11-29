"""Walk-forward check with fixed parameters.

The test period is cut into consecutive windows and each window is run on its own (with
all earlier history available as warm-up). Parameters are never fitted: the M36.1 values
(or the profile you pass) are used in every window, so this measures consistency across
time, not optimisation. Any parameter search would need your approval first.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..config.defect_fixes import NONE, DefectFixes
from ..config.trading_parameters import M36Parameters
from ..core.models import Candle, Timeframe
from .report import summarize, write_report
from .runner import BacktestConfig, run_backtest


def windows(start: int, end: int, n: int) -> list[tuple[int, int]]:
    step = (end - start) // n
    return [(start + k * step, end if k == n - 1 else start + (k + 1) * step) for k in range(n)]


def walk_forward(params: M36Parameters, bars: dict[Timeframe, list[Candle]], start: int, end: int, n: int,
                 cfg: BacktestConfig, out_dir: Path | None = None, progress=None,
                 fixes: DefectFixes = NONE) -> dict[str, Any]:
    rows = []
    for k, (a, b) in enumerate(windows(start, end, n), 1):
        r = run_backtest(params, bars, a, b, cfg, progress, fixes=fixes)
        s = write_report(r, params.magic_number, Path(out_dir) / f"window_{k}") if out_dir else \
            summarize(r, params.magic_number)
        t = s["trades"]
        rows.append({"window": k, "from": s["period"]["from"], "to": s["period"]["to"], "trades": t["trades"],
                     "win_rate": t["win_rate"], "net": t["net"], "profit_factor": t["profit_factor"],
                     "return_pct": s["account"]["return_pct"],
                     "max_equity_drawdown_pct": s["account"]["max_equity_drawdown_pct"],
                     "confirmed_setups": s["setups"]["fully_confirmed"]})
    traded = [r for r in rows if r["trades"]]
    return {"windows": rows, "profitable_windows": sum(1 for r in rows if r["net"] > 0),
            "windows_with_trades": len(traded), "total_net": round(sum(r["net"] for r in rows), 2)}
