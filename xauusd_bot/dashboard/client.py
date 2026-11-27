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
        ("Trading mode", "MONITOR ONLY (no order code in this build)"),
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
NOT_READY_NOTE = ("No setup can become READY in this build: the reward/risk check belongs to the Phase 4 risk "
                  "engine, so every risk preview is invalid. Scores are shown for validation only.")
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
