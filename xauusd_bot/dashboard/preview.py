"""Read-only PREVIEW of the web dashboard, for free hosting without a VPS or MT5.

Started by ``streamlit_app.py`` (Streamlit Community Cloud) or ``XLS_PREVIEW=1``. The
engine runs inside the web app on generated prices (``SyntheticProvider``): there is no
MT5 terminal, no broker and no account. Every trading command is refused here, and the
engine itself runs in SIGNAL_ONLY mode with auto trading off and trading permission
reported as disabled, so no order path is reachable.

It shows what the dashboard looks like and how the strategy reads a market. It is not a
trading bot and its prices are not XAUUSD prices.
"""

from __future__ import annotations

import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from ..audit.alerts import CATEGORIES as ALERT_CATEGORIES
from ..audit.alerts import alerts_from_events
from ..config.trading_parameters import M36Parameters
from ..database.repository import Repository
from ..engine.runner import Engine
from ..market.synthetic import SyntheticProvider

PREVIEW_REFUSAL = ("Preview only: this online copy has no MT5 connection and cannot trade. Run the bot on your "
                   "Windows PC or VPS for the real dashboard.")
REFRESH_SECONDS = 5.0


class PreviewClient:
    """Same methods as ``ApiClient``, served from an in-process engine on generated prices."""

    preview = True

    def __init__(self, seed: int = 7):
        self._lock = threading.Lock()
        self._dir = Path(tempfile.mkdtemp(prefix="xls_preview_"))
        self.repo = Repository(":memory:")
        self.provider = SyntheticProvider(seed=seed, paper_trading=False)
        self.engine = Engine(M36Parameters(), self.provider, self.repo, data_dir=self._dir)
        self._last = 0.0
        self._refresh(force=True)

    def _refresh(self, force: bool = False) -> None:
        with self._lock:
            if force or time.monotonic() - self._last >= REFRESH_SECONDS:
                self.engine.cycle()
                self._last = time.monotonic()

    # ApiClient interface ------------------------------------------------------------------
    def snapshot(self) -> tuple[dict[str, Any] | None, str]:
        self._refresh()
        snap = self.repo.latest_snapshot()
        return (snap, "") if snap else (None, "Preview engine has no snapshot yet.")

    def command(self, kind: str, setup_id: str | None = None, **payload: Any) -> tuple[bool, str]:
        return False, PREVIEW_REFUSAL

    def stop_all_trading(self, reason: str = "") -> tuple[bool, str]:
        return False, PREVIEW_REFUSAL

    def resume_trading(self, confirmation: str) -> tuple[bool, str]:
        return False, PREVIEW_REFUSAL

    def alerts(self, after_id: int = 0, limit: int = 50) -> list[dict]:
        return alerts_from_events(self.repo.events_after(after_id, ALERT_CATEGORIES, limit * 4))[-limit:]

    def chart(self, tf: str, bars: int = 120) -> list[list[float]]:
        data = self.repo.latest_chart()
        return (data or {}).get("timeframes", {}).get(tf.upper(), [])[-bars:]

    def events(self, limit: int = 50, category: str | None = None, search: str | None = None) -> list[dict]:
        return self.repo.events(limit=limit, category=category, search=search)
