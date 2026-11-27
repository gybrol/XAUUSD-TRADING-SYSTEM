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
        ("Trading mode", "MONITOR ONLY (no order code in Phase 1)"),
        ("Server time", f"{snap.get('server_time_text', '-')} ({off.get('text', 'offset unknown')})"),
        ("Snapshot", f"#{snap.get('snapshot_id')} at {snap.get('created_utc')} UTC"),
    ]
