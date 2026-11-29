"""Backtest statistics and report files."""

from __future__ import annotations

import csv
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..audit.performance import breakdown, closed_trades, performance, trade_context
from .runner import KNOWN_DIFFERENCES, BacktestResult


def _t(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")


def summarize(r: BacktestResult, magic: int) -> dict[str, Any]:
    b = r.broker
    trades = closed_trades(b.deals, b.symbol, magic)
    perf = performance(trades, 0).to_dict()
    perf.pop("today_net"), perf.pop("today_trades")
    curve = perf.pop("equity_curve")
    start_balance = r.config["balance"]
    peak, max_dd_pct = start_balance, 0.0
    for _, eq in r.equity:
        peak = max(peak, eq)
        max_dd_pct = max(max_dd_pct, (peak - eq) / peak * 100 if peak > 0 else 0.0)
    r_multiples = []
    for t in trades:
        info = b.closed_info.get(t.position_id, {})
        if info.get("risk_money"):
            r_multiples.append(t.net / info["risk_money"])
    setups = list(r.setups.values())
    outcomes = Counter("TRADED" if s["outcome"] == "TRADED" else f"NOT TRADED: {s['last_reason']}" for s in setups)
    days = max(1.0, (r.end - r.start) / 86400)
    return {
        "period": {"from": _t(r.start), "to": _t(r.end), "days": round(days, 1), "m1_steps": r.steps,
                   "run_seconds": r.seconds},
        "account": {"start_balance": start_balance, "end_balance": round(b.balance, 2),
                    "return_pct": round((b.balance - start_balance) / start_balance * 100, 2),
                    "max_equity_drawdown_pct": round(max_dd_pct, 2)},
        "trades": perf | {
            "expectancy_per_trade": round(perf["net"] / perf["trades"], 2) if perf["trades"] else 0.0,
            "average_r": round(sum(r_multiples) / len(r_multiples), 2) if r_multiples else 0.0,
            "trades_per_week": round(perf["trades"] / days * 7, 2),
            "ambiguous_sl_tp_bars": b.ambiguous_exits,
            "closed_at_end_of_test": sum(1 for i in b.closed_info.values() if i.get("closed_at_end")),
            "exit_reasons": dict(Counter(t.exit_reason for t in trades)),
            "by_timeframe": dict(Counter(t.comment.replace("XLS M36 ", "") for t in trades)),
        },
        "breakdown": breakdown(trades, trade_context([o for o in r.order_results if o["status"] == "ACCEPTED"])),
        "setups": {"fully_confirmed": len(setups), "outcomes": dict(outcomes.most_common())},
        "orders": dict(Counter(o["status"] for o in r.order_results)),
        "lifecycle_events": dict(r.lifecycle_events),
        "config": r.config,
        "parameters_changed_from_m36_1": r.parameters_changed,
        "defect_fixes_on": r.defect_fixes_on,
        "known_differences_from_live": KNOWN_DIFFERENCES,
        "closed_trade_curve": curve,
    }


def write_report(r: BacktestResult, magic: int, out_dir: Path) -> dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    s = summarize(r, magic)
    (out / "summary.json").write_text(json.dumps(s, indent=2, default=str), encoding="utf-8")
    trades = closed_trades(r.broker.deals, r.broker.symbol, magic)
    with (out / "trades.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["position", "setup_id", "side", "lots", "open_time", "open_price", "sl", "tp", "close_time",
                    "close_price", "net", "r_multiple", "exit", "ambiguous", "comment"])
        for t in trades:
            info = r.broker.closed_info.get(t.position_id, {})
            rm = round(t.net / info["risk_money"], 2) if info.get("risk_money") else ""
            w.writerow([t.position_id, info.get("setup_id", ""), t.side, t.volume, _t(t.open_time), t.open_price,
                        info.get("sl", ""), info.get("tp", ""), _t(t.close_time), t.close_price, t.net, rm,
                        t.exit_reason, "yes" if info.get("ambiguous") else "", t.comment])
    with (out / "equity.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["time", "equity"])
        for t, eq in r.equity:
            w.writerow([_t(t), eq])
    with (out / "setups.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["setup_id", "timeframe", "direction", "confirmed_at", "best_score", "outcome", "last_reason",
                    "all_reasons"])
        for x in r.setups.values():
            w.writerow([x["setup_id"], x["timeframe"], x["direction"], _t(x["confirmed_at"]), x["best_score"],
                        x["outcome"] or "NOT TRADED", x["last_reason"],
                        "; ".join(f"{k} x{v}" for k, v in x["reasons"].most_common())])
    (out / "report.md").write_text(markdown(s), encoding="utf-8")
    return s


def _breakdown_lines(b: dict[str, Any]) -> list[str]:
    def line(group: str, value: str, g: dict[str, Any]) -> str:
        def f(x: Any) -> str:
            return "-" if x is None else f"{x}"
        return (f"| {group} | {value} | {g['trades']} | {g['win_rate']:.1f} % | {g['net']:,.2f} | "
                f"{f(g['profit_factor'])} | {f(g['average_r'])} | {f(g['average_planned_rr'])} |")
    out = [line("All", "All trades", b["overall"])]
    for key, label in (("side", "Side"), ("timeframe", "Timeframe"), ("source", "Liquidity source")):
        out += [line(label, v, g) for v, g in b[key].items()]
    return out


def markdown(s: dict[str, Any]) -> str:
    t, a, p = s["trades"], s["account"], s["period"]
    pf = "-" if t["profit_factor"] is None else t["profit_factor"]
    lines = [
        f"# Backtest {p['from']} to {p['to']} (server time)",
        "",
        "Strategy: M36.1 port, run through the live engine on a simulated broker.",
        "",
        "| Item | Value |", "|---|---|",
        f"| Start / end balance | {a['start_balance']:,.2f} / {a['end_balance']:,.2f} ({a['return_pct']:+.2f} %) |",
        f"| Max equity drawdown | {a['max_equity_drawdown_pct']:.2f} % |",
        f"| Trades | {t['trades']} ({t['wins']} won, {t['losses']} lost), {t['trades_per_week']} per week |",
        f"| Win rate | {t['win_rate']:.1f} % |",
        f"| Net / profit factor | {t['net']:,.2f} / {pf} |",
        f"| Expectancy per trade / average R | {t['expectancy_per_trade']:,.2f} / {t['average_r']} |",
        f"| Average win / average loss | {t['average_win']:,.2f} / {t['average_loss']:,.2f} |",
        f"| Exit reasons | {t['exit_reasons']} |",
        f"| SL and TP inside one M1 bar (SL assumed) | {t['ambiguous_sl_tp_bars']} |",
        f"| Closed at end of test | {t['closed_at_end_of_test']} |",
        "",
        "## Long/short, timeframe and liquidity source",
        "",
        "R = net result / risk planned at entry; planned RR = reward/risk at entry.",
        "",
        "| Group | Value | Trades | Win rate | Net | Profit factor | Average R | Average planned RR |",
        "|---|---|---|---|---|---|---|---|",
        *_breakdown_lines(s["breakdown"]),
        "",
        f"## Fully confirmed setups: {s['setups']['fully_confirmed']}",
        "",
        "| Outcome | Setups |", "|---|---|",
        *[f"| {k} | {v} |" for k, v in s["setups"]["outcomes"].items()],
        "",
        "## Settings",
        "",
        f"Spread: {s['config']['spread']} points; commission per lot per side: {s['config']['commission_per_lot']}; "
        f"slippage: {s['config']['slippage_points']} points; leverage 1:{s['config']['leverage']}; "
        f"re-entry: {s['config']['allow_setup_reentry']}.",
        "",
        "Parameters changed from M36.1: " + (json.dumps(s["parameters_changed_from_m36_1"]) if
                                             s["parameters_changed_from_m36_1"] else "none (parity)."),
        "",
        "M36.1 defect fixes on: " + (", ".join(s["defect_fixes_on"]) if s["defect_fixes_on"] else
                                     "none (M36.1 behaviour)."),
        "",
        "## Known differences from live trading",
        "",
        *[f"* {d}" for d in s["known_differences_from_live"]],
        "",
        "A backtest is not evidence of future results. Demo validation comes before any live use.",
    ]
    return "\n".join(lines) + "\n"
