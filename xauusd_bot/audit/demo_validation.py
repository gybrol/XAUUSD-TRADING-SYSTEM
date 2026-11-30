"""Demo validation report: what the bot actually did on the demo account, from its own records.

The brief: "Do not proceed to live trading without successful demo validation." This module
gathers the evidence for that decision. It does not make the decision: it sets no pass marks
and declares nothing ready. Live accounts stay refused by this build whatever it shows.

Sources, all in the bot's database:
* orders: every order the executor tried, with the plan stored at send (planned entry, spread,
  risk, reward/risk) and the broker's answer (retcode, fill price) and the send time in ms;
* events: engine starts, errors, MT5 disconnections, service restarts, emergency stops,
  daily-guard blocks, approvals, execution blocks;
* the latest snapshot: account type and the closed-trade statistics (last 30 days, from MT5
  deal history by magic number).

Slippage is in points and signed so that positive = worse than planned (paid more on a BUY,
received less on a SELL). Orders stored before 0.13.0 have no plan, so they show '-'.
"""

from __future__ import annotations

import csv
import json
import statistics
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..database.repository import Repository

EVENT_CATEGORIES = ["SYSTEM", "CONNECTION", "SERVICE", "EXECUTION", "RISK", "LIFECYCLE"]
STABILITY_EVENTS = [
    ("SYSTEM", "ENGINE_START", "Engine starts"),
    ("SYSTEM", "CYCLE_ERROR", "Engine errors"),
    ("CONNECTION", "DISCONNECTED", "MT5 disconnections"),
    ("SERVICE", "WATCHDOG_RESTART", "Engine hung and restarted by the service"),
    ("SERVICE", "ENGINE_EXITED", "Engine process ended (service restarted it)"),
    ("SERVICE", "BACKUP_FAILED", "Database backups failed"),
    ("EXECUTION", "EMERGENCY_STOP", "Emergency stops"),
    ("EXECUTION", "TRADING_RESUMED", "Resumes after a stop"),
    ("RISK", "DAILY_GUARD_BLOCKED", "Daily guard blocks"),
    ("LIFECYCLE", "ORDER_OUTCOME_UNKNOWN", "Orders with unknown outcome"),
    ("LIFECYCLE", "EXTERNAL_EXPOSURE_DETECTED_OR_CHANGED", "Manual / other-EA exposure changes"),
    ("EXECUTION", "APPROVAL_REQUESTED", "Approvals requested"),
    ("EXECUTION", "APPROVAL_EXPIRED", "Approvals expired"),
    ("EXECUTION", "APPROVAL_CANCELLED", "Approvals cancelled"),
]
MANUAL_CHECKS = [
    ("I1-I5", "Phase 1 acceptance on the Windows PC or VPS", "README, Phase 1 acceptance procedure"),
    ("E1-E8, E5b", "Phase 4 order checks on the Exness DEMO account", "README, Phase 4 acceptance procedure"),
    ("V1-V7", "VPS service checks", "docs/VPS_SETUP.md"),
    ("Parity", "M36.1 Strategy Tester log against the Python replay", "docs/PARITY.md"),
]
ORDER_COLUMNS = ["id", "created_utc", "setup_id", "timeframe", "side", "lots", "mode", "attempt", "status",
                 "retcode", "planned_entry", "fill_price", "slippage_points", "spread_points_at_send", "send_ms",
                 "planned_risk_money", "planned_reward_risk", "message"]


def _parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def slippage_points(order: dict[str, Any]) -> float | None:
    """Positive = worse than the planned entry. None when the plan or the fill is unknown."""
    req = order.get("request") or {}
    entry, point, fill = req.get("planned_entry"), req.get("point"), order.get("price")
    if not entry or not point or not fill:
        return None
    diff = (fill - entry) / point
    return round(-diff if order["side"] == "SELL" else diff, 1) + 0.0  # + 0.0 turns -0.0 into 0.0


def _stats(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"count": 0, "average": None, "median": None, "worst": None, "best": None}
    return {"count": len(values), "average": round(statistics.fmean(values), 1),
            "median": round(statistics.median(values), 1), "worst": max(values), "best": min(values)}


def order_row(o: dict[str, Any]) -> dict[str, Any]:
    req = o.get("request") or {}
    return {"id": o["id"], "created_utc": o["created_utc"], "setup_id": o["setup_id"], "timeframe": o["timeframe"],
            "side": o["side"], "lots": o["volume"], "mode": o["mode"], "attempt": o.get("attempt", 1),
            "status": o["status"], "retcode": o.get("retcode"), "planned_entry": req.get("planned_entry"),
            "fill_price": o.get("price"), "slippage_points": slippage_points(o),
            "spread_points_at_send": req.get("spread_points_at_send"), "send_ms": req.get("send_ms"),
            "planned_risk_money": req.get("planned_risk_money"),
            "planned_reward_risk": req.get("planned_reward_risk"), "message": o.get("message") or ""}


def _blocked_reason(e: dict[str, Any]) -> str:
    # "LIFECYCLE | <time> | <setup id> | EXECUTION_BLOCKED | <reason>"
    return e["message"].split(" | ", 4)[-1] if e["message"].count(" | ") >= 4 else e["message"]


def demo_report(repo: Repository, since: datetime | None = None) -> dict[str, Any]:
    def keep(ts: str | None) -> bool:
        dt = _parse(ts)
        return since is None or (dt is not None and dt >= since)

    orders = [o for o in repo.all_orders() if keep(o["created_utc"])]
    events = [e for e in repo.all_events(EVENT_CATEGORIES) if keep(e["created_utc"])]
    snap = repo.latest_snapshot() or {}
    times = [t for t in (_parse(e["created_utc"]) for e in events) if t] + \
            [t for t in (_parse(o["created_utc"]) for o in orders) if t]
    accepted = [o for o in orders if o["status"] == "ACCEPTED"]
    rows = [order_row(o) for o in orders]
    counts = Counter((e["category"], e["event"]) for e in events)
    acct = snap.get("account") or {}
    perf = snap.get("performance") or {}
    return {
        "generated_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "period": {"since": since.strftime("%Y-%m-%d") if since else None,
                   "first_record_utc": min(times).strftime("%Y-%m-%dT%H:%M:%SZ") if times else None,
                   "last_record_utc": max(times).strftime("%Y-%m-%dT%H:%M:%SZ") if times else None},
        "account": {"type": acct.get("trade_mode_text"), "server": acct.get("server"), "login": acct.get("login"),
                    "currency": acct.get("currency"), "equity": acct.get("equity"),
                    "data_source": snap.get("data_source"), "app_version": snap.get("app_version"),
                    "mode": (snap.get("trading") or {}).get("mode")},
        "orders": {
            "sent": len(orders),
            "by_status": dict(Counter(o["status"] for o in orders)),
            "by_mode": dict(Counter(o["mode"] for o in orders)),
            "rejected_retcodes": dict(Counter(str(o.get("retcode")) for o in orders if o["status"] == "REJECTED")),
            "unknown_outcome": [o["setup_id"] for o in orders if o["status"] == "SENDING"],
            "retries": sum(1 for o in orders if (o.get("attempt") or 1) > 1),
        },
        "execution_quality": {
            "slippage_points": _stats([s for s in (slippage_points(o) for o in accepted) if s is not None]),
            "send_ms": _stats([o["request"]["send_ms"] for o in accepted if o["request"].get("send_ms") is not None]),
            "spread_points_at_send": _stats([o["request"]["spread_points_at_send"] for o in accepted
                                             if o["request"].get("spread_points_at_send") is not None]),
            "accepted_without_plan": sum(1 for o in accepted if slippage_points(o) is None),
        },
        "stability": {label: counts.get((cat, ev), 0) for cat, ev, label in STABILITY_EVENTS},
        "execution_blocked": dict(Counter(_blocked_reason(e) for e in events
                                          if (e["category"], e["event"]) == ("LIFECYCLE", "EXECUTION_BLOCKED"))
                                  .most_common()),
        "closed_trades": {"window_days": perf.get("days"), "summary": {k: v for k, v in
                                                                       (perf.get("summary") or {}).items()
                                                                       if k != "equity_curve"},
                          "breakdown": perf.get("breakdown")},
        "manual_checks": [{"id": i, "what": w, "where": d, "status": "to be confirmed by you"}
                          for i, w, d in MANUAL_CHECKS],
        "order_rows": rows,
    }


def _kv(d: dict[str, Any]) -> str:
    return ", ".join(f"{k} {v}" for k, v in d.items()) if d else "none"


def _f(x: Any, suffix: str = "") -> str:
    return "-" if x is None else f"{x}{suffix}"


def markdown(r: dict[str, Any]) -> str:
    o, q, a, p = r["orders"], r["execution_quality"], r["account"], r["period"]
    ct = r["closed_trades"]
    s = ct["summary"] or {}

    def stat_line(name: str, st: dict[str, Any], unit: str) -> str:
        return (f"| {name} | {st['count']} | {_f(st['average'], unit)} | {_f(st['median'], unit)} | "
                f"{_f(st['worst'], unit)} | {_f(st['best'], unit)} |")

    lines = [
        "# Demo validation report",
        "",
        f"Generated {r['generated_utc']}. Records from {_f(p['first_record_utc'])} to {_f(p['last_record_utc'])}"
        + (f" (since {p['since']})" if p["since"] else "") + ".",
        "",
        "This report collects evidence from the bot's own records. It sets no pass marks and does not decide "
        "whether the bot is ready for live trading. This build refuses live accounts whatever it shows.",
        "",
        "## Account (latest snapshot)",
        "",
        f"Account type **{_f(a['type'])}**, server {_f(a['server'])}, login {_f(a['login'])}, equity "
        f"{_f(a['equity'])} {a['currency'] or ''}. Data source {_f(a['data_source'])}, bot version "
        f"{_f(a['app_version'])}, mode {_f(a['mode'])}.",
    ]
    if a["data_source"] and a["data_source"] != "MT5":
        lines += ["", f"**Not a broker connection ({a['data_source']}): these records are not demo evidence.**"]
    if a["type"] and a["type"] != "DEMO":
        lines += ["", f"**The latest snapshot is from a {a['type']} account, not DEMO.**"]
    lines += [
        "",
        "## Orders",
        "",
        f"Orders sent: **{o['sent']}**. By status: {_kv(o['by_status'])}. By mode: {_kv(o['by_mode'])}. "
        f"Re-entry attempts: {o['retries']}.",
        "",
        f"Rejected, by broker return code: {_kv(o['rejected_retcodes'])}.",
        "",
        "Unknown outcome (check these in MT5): " + (", ".join(o["unknown_outcome"]) or "none") + ".",
        "",
        "## Execution quality (accepted orders)",
        "",
        "Slippage is in points, positive = worse than the planned entry.",
        "",
        "| Measure | Orders | Average | Median | Worst | Best |",
        "|---|---|---|---|---|---|",
        stat_line("Slippage (points)", q["slippage_points"], ""),
        stat_line("Send time (ms)", q["send_ms"], ""),
        stat_line("Spread at send (points)", q["spread_points_at_send"], ""),
        "",
        f"Accepted orders without a stored plan (sent before 0.13.0): {q['accepted_without_plan']}.",
        "",
        "## Stability",
        "",
        "| Event | Count |", "|---|---|",
        *[f"| {k} | {v} |" for k, v in r["stability"].items()],
        "",
        "## Why ready setups were not sent",
        "",
        *([f"* {k}: {v}" for k, v in r["execution_blocked"].items()] or ["None recorded."]),
        "",
        f"## Closed trades (MT5 deal history, last {_f(ct['window_days'])} days)",
        "",
    ]
    if s:
        pf = "-" if s.get("profit_factor") is None else s["profit_factor"]
        lines += [
            f"Trades {s.get('trades')} ({s.get('wins')} won, {s.get('losses')} lost), win rate "
            f"{s.get('win_rate')} %, net {s.get('net')}, profit factor {pf}, max drawdown {s.get('max_drawdown')}.",
        ]
        b = ct.get("breakdown") or {}
        if b:
            lines += ["", "| Group | Value | Trades | Win rate | Net | Average R |", "|---|---|---|---|---|---|"]
            for key, label in (("side", "Side"), ("timeframe", "Timeframe"), ("source", "Liquidity source")):
                for v, g in (b.get(key) or {}).items():
                    lines.append(f"| {label} | {v} | {g['trades']} | {g['win_rate']} % | {g['net']} | "
                                 f"{_f(g.get('average_r'))} |")
    else:
        lines += ["No closed-trade statistics in the latest snapshot (engine not run against MT5 yet)."]
    lines += [
        "",
        "## Checks only you can confirm",
        "",
        "| Check | What | Where |", "|---|---|---|",
        *[f"| {c['id']} | {c['what']} | {c['where']} |" for c in r["manual_checks"]],
        "",
        "Per-order details: `orders.csv` next to this file.",
    ]
    return "\n".join(lines) + "\n"


def write_demo_report(r: dict[str, Any], out_dir: Path) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    body = {k: v for k, v in r.items() if k != "order_rows"}
    (out / "demo_report.json").write_text(json.dumps(body, indent=2, default=str), encoding="utf-8")
    with (out / "orders.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=ORDER_COLUMNS)
        w.writeheader()
        w.writerows(r["order_rows"])
    path = out / "demo_report.md"
    path.write_text(markdown(r), encoding="utf-8")
    return path
