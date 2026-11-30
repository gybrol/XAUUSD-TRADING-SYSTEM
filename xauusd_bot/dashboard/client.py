"""Shared API client and formatting helpers for both dashboards."""

from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from typing import Any

import requests

DEFAULT_URL = os.environ.get("XLS_API_URL") or (
    f"http://{os.environ.get('XLS_API_HOST', '127.0.0.1')}:{os.environ.get('XLS_API_PORT', '8765')}"
)

STALE_AFTER_SECONDS = 10
API_TOKEN = os.environ.get("XLS_API_TOKEN", "").strip() or None


class ApiClient:
    def __init__(self, base_url: str = DEFAULT_URL, timeout: float = 1.5):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def snapshot(self) -> tuple[dict[str, Any] | None, str]:
        try:
            r = requests.get(f"{self.base_url}/api/snapshot", timeout=self.timeout)
        except requests.RequestException as exc:
            return None, f"API not reachable at {self.base_url} ({type(exc).__name__}). Is the engine running?"
        if r.status_code != 200:
            return None, f"API returned {r.status_code}: {r.text[:200]}"
        return r.json(), ""

    def command(self, kind: str, setup_id: str | None = None, **payload: Any) -> tuple[bool, str]:
        """Queue APPROVE / REJECT / PAUSE / RESUME. The engine checks and answers it on its next cycle."""
        headers = {"X-API-Token": API_TOKEN} if API_TOKEN else {}
        body = {"kind": kind, "setup_id": setup_id} | payload
        try:
            r = requests.post(f"{self.base_url}/api/commands", json=body, headers=headers, timeout=self.timeout)
        except requests.RequestException as exc:
            return False, f"API not reachable ({type(exc).__name__})"
        if r.status_code != 200:
            return False, f"API returned {r.status_code}: {r.text[:200]}"
        return True, f"Command #{r.json()['command_id']} queued; the engine answers it within a second."

    def stop_all_trading(self, reason: str = "") -> tuple[bool, str]:
        """Emergency stop. The API sets the stop at once, even while the engine is restarting."""
        ok, message = self.command("PAUSE", reason=reason)
        if ok:
            return True, "STOP ALL TRADING is set: no new orders will be sent until you resume."
        return False, f"{message}. Stop from the VPS instead: `xauusd-bot stop-trading` (or stop_trading.ps1)."

    def resume_trading(self, confirmation: str) -> tuple[bool, str]:
        """Needs the exact text RESUME TRADING; the engine refuses anything else."""
        return self.command("RESUME", confirm=confirmation)

    def alerts(self, after_id: int = 0, limit: int = 50) -> list[dict]:
        try:
            r = requests.get(f"{self.base_url}/api/alerts", params={"after_id": after_id, "limit": limit},
                             timeout=self.timeout)
            return r.json() if r.status_code == 200 else []
        except requests.RequestException:
            return []

    def chart(self, tf: str, bars: int = 120) -> list[list[float]]:
        try:
            r = requests.get(f"{self.base_url}/api/chart", params={"tf": tf, "bars": bars}, timeout=self.timeout)
            return r.json()["candles"] if r.status_code == 200 else []
        except requests.RequestException:
            return []

    def events(self, limit: int = 50, category: str | None = None, search: str | None = None) -> list[dict]:
        params: dict[str, Any] = {"limit": limit}
        if category:
            params["category"] = category
        if search:
            params["search"] = search
        try:
            r = requests.get(f"{self.base_url}/api/events", params=params, timeout=self.timeout)
            return r.json() if r.status_code == 200 else []
        except requests.RequestException:
            return []


def snapshot_age_seconds(snap: dict[str, Any]) -> float | None:
    try:
        created = datetime.fromisoformat(snap["created_utc"])
    except (KeyError, ValueError):
        return None
    return time.time() - created.replace(tzinfo=created.tzinfo or timezone.utc).timestamp()


def fmt_price(value: Any, digits: int) -> str:
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return "-"


def fmt_money(value: Any, currency: str = "") -> str:
    try:
        return f"{float(value):,.2f} {currency}".strip()
    except (TypeError, ValueError):
        return "-"


def header_rows(snap: dict[str, Any]) -> list[tuple[str, str]]:
    """Rows for the header panel; shared so both dashboards show identical values."""
    acct = snap.get("account") or {}
    conn = snap.get("connection") or {}
    term = conn.get("terminal") or {}
    off = snap.get("server_offset") or {}
    return [
        ("Application", f"XAUUSD bot {snap.get('app_version')} (reference EA {snap.get('reference_ea')})"),
        ("Phase", str(snap.get("phase"))),
        ("Data source", str(snap.get("data_source"))),
        ("MT5 connection", "CONNECTED" if conn.get("connected") else f"DISCONNECTED: {conn.get('error', '')}"),
        ("Terminal", f"{term.get('company', '-')} build {term.get('build', '-')}"),
        ("Account type", str(acct.get("trade_mode_text", "-"))),
        ("Broker server", str(acct.get("server", "-"))),
        ("Symbol", str(snap.get("symbol"))),
        ("Trading mode", trading_text(snap)),
        ("Can send orders", "YES (demo account)" if (snap.get("trading") or {}).get("can_send")
         else "NO: " + "; ".join((snap.get("trading") or {}).get("blockers") or ["unknown"])),
        ("Server time", f"{snap.get('server_time_text', '-')} ({off.get('text', 'offset unknown')})"),
        ("Snapshot", f"#{snap.get('snapshot_id')} at {snap.get('created_utc')} UTC"),
    ]


def _t(ts: Any) -> str:
    if not ts:
        return "-"
    return datetime.fromtimestamp(int(ts), tz=timezone.utc).strftime("%Y-%m-%d %H:%M")


SETUP_COLUMNS = ["TF", "Direction", "Score", "Phase", "Setup ID", "Source", "Liquidity", "Sweep high / low", "Age",
                 "Displacement", "Structure", "FVG", "FVG age", "Rejection", "Next / blocking reason", "Detail"]
QUALITY_COLUMNS = ["TF", "Direction", "HTF /10", "Liquidity /15", "Sweep /15", "Displacement /15",
                   "Structure /15", "FVG /10", "Retest /10", "Rejection /5", "Reward/risk /5", "Raw", "Final",
                   "Forced to 0 because"]
SWEEP_COLUMNS = ["Event ID", "TF", "Direction", "Level", "Level price", "Candle (server)", "High", "Low", "Close",
                 "Active"]
ANALYSIS_COLUMNS = ["TF", "Last-bar structure", "Displacement", "FVG (info)", "OTE (info)", "Pivot break"]


def setup_rows(snap: dict[str, Any]) -> list[list[Any]]:
    """Setup lifecycle rows (M1, M5, M15, M30), shared by both dashboards."""
    digits = (snap.get("symbol_spec") or {}).get("digits", 2)
    rows = []
    for c in (snap.get("strategy") or {}).get("candidates", []):
        if not c.get("active"):
            rows.append([c["timeframe"], "-", "-", f"NO ACTIVE SETUP | {c['phase']}"] + ["-"] * 10 +
                        [c.get("risk_reason", ""), "-"])
            continue
        q = c.get("quality") or {}
        fvg = "-"
        if c.get("fvg_time"):
            fvg = f"{fmt_price(c['fvg_lower'], digits)} - {fmt_price(c['fvg_upper'], digits)}"
        rows.append([
            c["timeframe"], c["direction"], score_text(snap, q), c["phase"], c["setup_id"], c["source_level"],
            fmt_price(c["liquidity_price"], digits),
            f"{fmt_price(c['sweep_high'], digits)} / {fmt_price(c['sweep_low'], digits)}",
            f"{c['age_bars']}/{c['expiry_bars']}",
            _t(c["displacement_time"]), _t(c["structure_time"]), fvg,
            "-" if c.get("fvg_age_bars") is None else c["fvg_age_bars"],
            _t(c["rejection_time"]), c.get("next_step", "-"), c.get("diagnostic", "-"),
        ])
    return rows


def score_text(snap: dict[str, Any], q: dict[str, Any]) -> str:
    if not q:
        return "-"
    minimum = (snap.get("strategy") or {}).get("minimum_quality_score", 70)
    text = f"{q['final']}/100 (min {minimum})"
    if q.get("zero_reason"):
        text += f", raw {q['raw_total']}"
    return text


def quality_rows(snap: dict[str, Any]) -> list[list[Any]]:
    """Score breakdown of every active candidate (CalculateSetupQuality)."""
    rows = []
    for c in (snap.get("strategy") or {}).get("candidates", []):
        q = c.get("quality")
        if not c.get("active") or not q:
            continue
        rows.append([c["timeframe"], c["direction"], q["htf"], q["liquidity"], q["sweep"], q["displacement"],
                     q["structure"], q["fvg"], q["retracement"], q["rejection"], q["reward_risk"], q["raw_total"],
                     q["final"], q.get("zero_reason") or "-"])
    return rows


def selection_text(snap: dict[str, Any]) -> str:
    sel = (snap.get("strategy") or {}).get("selection") or {}
    return f"SELECTOR: {sel.get('reason', '-')}"


def sweep_rows(snap: dict[str, Any]) -> list[list[Any]]:
    digits = (snap.get("symbol_spec") or {}).get("digits", 2)
    sweeps = sorted((snap.get("strategy") or {}).get("sweeps", []), key=lambda s: s["candle_time"], reverse=True)
    return [[s["event_id"], s["timeframe"], s["direction"], s["level_name"], fmt_price(s["level_price"], digits),
             _t(s["candle_time"]), fmt_price(s["candle_high"], digits), fmt_price(s["candle_low"], digits),
             fmt_price(s["candle_close"], digits), "YES" if s["active"] else "no"] for s in sweeps]


def analysis_rows(snap: dict[str, Any]) -> list[list[Any]]:
    digits = (snap.get("symbol_spec") or {}).get("digits", 2)
    out = []
    for a in (snap.get("strategy") or {}).get("timeframe_analysis", []):
        fvg = a["fvg"] if a["fvg"] == "NONE" else \
            f"{a['fvg']} {fmt_price(a['fvg_lower'], digits)}-{fmt_price(a['fvg_upper'], digits)}"
        ote = a["ote"] if a["ote"] == "UNAVAILABLE" else \
            f"{a['ote']} {fmt_price(a['ote_lower'], digits)}-{fmt_price(a['ote_upper'], digits)}"
        out.append([a["timeframe"], a["structure"], a["displacement"], fvg, ote, a["choch"]])
    return out


# --- Phase 4: trading, risk, exposure ----------------------------------------
RISK_COLUMNS = ["TF", "Direction", "Valid", "Risk engine result", "Entry", "Stop loss", "Take profit", "Lots",
                "Risk money", "Reward/risk", "Spread (points)"]
ORDER_COLUMNS = ["ID", "UTC", "Setup ID", "TF", "Side", "Lots", "SL", "TP", "Mode", "Status", "Retcode", "Deal",
                 "Price", "Message"]


def trading_text(snap: dict[str, Any]) -> str:
    t = snap.get("trading") or {}
    if not t:
        return "-"
    text = f"{t.get('mode')} | InpEnableAutoTrading {'ON' if t.get('enable_auto_trading') else 'OFF'}"
    if t.get("paused"):
        text += " | STOPPED"
    return text


def stop_text(snap: dict[str, Any]) -> str | None:
    """Banner text while the emergency stop is on, else None."""
    t = snap.get("trading") or {}
    if not t.get("paused"):
        return None
    s = t.get("stop") or {}
    why = f": {s['reason']}" if s.get("reason") else ""
    return (f"ALL TRADING STOPPED since {s.get('since_utc') or '?'} (from {s.get('source') or '?'}{why}). "
            "No new orders. Open positions keep their stop loss and take profit.")


def risk_rows(snap: dict[str, Any]) -> list[list[Any]]:
    digits = (snap.get("symbol_spec") or {}).get("digits", 2)
    rows = []
    for c in (snap.get("strategy") or {}).get("candidates", []):
        rp = c.get("risk") or {}
        has = bool(rp.get("entry"))
        rows.append([
            c["timeframe"], c.get("direction", "-"), "YES" if rp.get("valid") else "no", rp.get("reason", "-"),
            fmt_price(rp.get("entry"), digits) if has else "-",
            fmt_price(rp.get("stop_loss"), digits) if rp.get("stop_loss") else "-",
            fmt_price(rp.get("take_profit"), digits) if rp.get("take_profit") else "-",
            f"{rp['volume']:.2f}" if rp.get("volume") else "-",
            f"{rp['risk_money']:.2f}" if rp.get("risk_money") else "-",
            f"{rp['reward_risk']:.2f}" if rp.get("reward_risk") else "-",
            rp.get("spread_points") or "-",
        ])
    return rows


def exposure_rows(snap: dict[str, Any]) -> list[tuple[str, str]]:
    e = snap.get("exposure") or {}
    if not e.get("available"):
        return [("Exposure", "positions or orders could not be read")]
    m = e.get("manual") or {}
    g = snap.get("daily_guard") or {}
    return [
        ("This bot (magic) open", "YES" if e.get("ours") else "no"),
        ("Manual positions buy / sell", f"{m.get('buy_positions', 0)} / {m.get('sell_positions', 0)}"),
        ("Manual pending buy / sell", f"{m.get('buy_pending', 0)} / {m.get('sell_pending', 0)} "
                                      f"({m.get('pending_types', 'NONE')})"),
        ("Other EA exposure", (e.get("other_ea") or {}).get("details", "-")),
        ("External exposure detail", (e.get("external") or {}).get("details", "-")),
        ("Daily guard", g.get("reason", "-")),
        ("Trades today (this bot)", str(g.get("trades_today", "-"))),
        ("Daily net / loss limit", f"{g.get('daily_net', 0):.2f} / -{g.get('daily_limit_money', 0):.2f}" if g else "-"),
    ]


def proposal(snap: dict[str, Any]) -> dict[str, Any] | None:
    t = snap.get("trading") or {}
    return t.get("proposal") if t.get("mode") == "MANUAL_APPROVAL" else None


def proposal_text(pr: dict[str, Any], digits: int) -> str:
    return (f"{pr['side']} {pr['volume']:.2f} lots on {pr['timeframe']} | entry about {fmt_price(pr['entry'], digits)}"
            f" | SL {fmt_price(pr['stop_loss'], digits)} | TP {fmt_price(pr['take_profit'], digits)} | "
            f"RR {pr['reward_risk']:.2f} | risk {pr['risk_money']:.2f} | quality {pr['quality']}/100")


def approve_payload(pr: dict[str, Any]) -> dict[str, float]:
    return {"volume": pr["volume"], "stop_loss": pr["stop_loss"], "take_profit": pr["take_profit"]}


def order_rows(snap: dict[str, Any]) -> list[list[Any]]:
    digits = (snap.get("symbol_spec") or {}).get("digits", 2)
    return [[o["id"], o["created_utc"], o["setup_id"], o["timeframe"], o["side"], f"{o['volume']:.2f}",
             fmt_price(o["stop_loss"], digits), fmt_price(o["take_profit"], digits), o["mode"], o["status"],
             o.get("retcode") or "-", o.get("deal") or "-", fmt_price(o.get("price"), digits) if o.get("price") else "-",
             o.get("message") or ""] for o in (snap.get("trading") or {}).get("orders", [])]


# --- Phase 5: performance and alerts ----------------------------------------------
TRADE_COLUMNS = ["Position", "Side", "Lots", "Opened (server)", "Open price", "Closed (server)", "Close price",
                 "Net", "Exit", "Source", "Comment"]
BREAKDOWN_COLUMNS = ["Group", "Value", "Trades", "Win rate", "Net", "Profit factor", "Average R",
                     "Average planned RR"]
BREAKDOWN_GROUPS = (("side", "Side"), ("timeframe", "Timeframe"), ("source", "Liquidity source"))


def breakdown_rows(breakdown: dict[str, Any] | None) -> list[list[Any]]:
    """Rows for the long/short, timeframe and liquidity-source table. '-' where a figure is unknown."""
    if not breakdown:
        return []

    def row(group: str, value: str, g: dict) -> list[Any]:
        pf = "-" if g.get("profit_factor") is None else f"{g['profit_factor']:.2f}"
        r = "-" if g.get("average_r") is None else f"{g['average_r']:+.2f} R ({g['r_known']}/{g['trades']})"
        rr = "-" if g.get("average_planned_rr") is None else f"{g['average_planned_rr']:.2f}"
        return [group, value, g["trades"], f"{g['win_rate']:.1f} %", f"{g['net']:,.2f}", pf, r, rr]

    rows = [row("All", "All trades", breakdown["overall"])]
    for key, label in BREAKDOWN_GROUPS:
        rows += [row(label, value, g) for value, g in (breakdown.get(key) or {}).items()]
    return rows


def performance_rows(snap: dict[str, Any]) -> list[tuple[str, str]]:
    perf = snap.get("performance") or {}
    p = perf.get("summary")
    if not p:
        return [("History", "deal history not available yet")]
    pf = "-" if p.get("profit_factor") is None else f"{p['profit_factor']:.2f}"
    return [
        (f"Closed trades ({perf.get('days')} days)", f"{p['trades']} ({p['wins']} won, {p['losses']} lost)"),
        ("Win rate", f"{p['win_rate']:.1f} %"),
        ("Net result", f"{p['net']:,.2f}"),
        ("Gross profit / gross loss", f"{p['gross_profit']:,.2f} / {p['gross_loss']:,.2f}"),
        ("Profit factor", pf),
        ("Average win / average loss", f"{p['average_win']:,.2f} / {p['average_loss']:,.2f}"),
        ("Largest win / largest loss", f"{p['largest_win']:,.2f} / {p['largest_loss']:,.2f}"),
        ("Max drawdown (closed trades)", f"{p['max_drawdown']:,.2f}"),
        ("Today", f"{p['today_trades']} trades, net {p['today_net']:,.2f}"),
    ]


def trade_rows(snap: dict[str, Any]) -> list[list[Any]]:
    digits = (snap.get("symbol_spec") or {}).get("digits", 2)
    return [[t["position_id"], t["side"], f"{t['volume']:.2f}", _t(t["open_time"]), fmt_price(t["open_price"], digits),
             _t(t["close_time"]), fmt_price(t["close_price"], digits), f"{t['net']:,.2f}", t["exit_reason"],
             t.get("source") or "-", t["comment"]] for t in (snap.get("performance") or {}).get("trades", [])]


def alert_text(a: dict[str, Any]) -> str:
    return f"[{a['severity']}] {a['title']}: {a['message']}"
