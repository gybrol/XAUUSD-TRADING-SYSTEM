"""Local HTTP API shared by the web and desktop dashboards.

Both dashboards read the same snapshot, so they always agree (acceptance test I5).
Bind to 127.0.0.1 only. To view from another PC, use an SSH or RDP tunnel rather
than exposing the port.

The only write endpoint is ``POST /api/commands``: APPROVE, REJECT, PAUSE, RESUME. It
queues the command; the engine checks and answers it on its next cycle, so the engine
stays the single process that can send orders. PAUSE is the emergency STOP ALL TRADING:
the API also sets the stop latch itself, so it holds at once even while the engine is
restarting. RESUME must carry ``confirm: "RESUME TRADING"``. If ``XLS_API_TOKEN`` is set, the
command endpoint requires it in the ``X-API-Token`` header.
"""

from __future__ import annotations

from typing import Any

import hmac

from fastapi import FastAPI, Header, HTTPException, Query
from pydantic import BaseModel

from .. import PHASE, __version__
from ..audit.alerts import CATEGORIES as ALERT_CATEGORIES
from ..audit.alerts import alerts_from_events
from ..database.repository import COMMAND_KINDS, Repository
from ..execution.stop_control import stop_all_trading


class Command(BaseModel):
    kind: str
    setup_id: str | None = None
    volume: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None
    confirm: str | None = None
    reason: str | None = None


def create_app(repo: Repository, api_token: str | None = None) -> FastAPI:
    app = FastAPI(title="XAUUSD bot API", version=__version__, docs_url="/api/docs", openapi_url="/api/openapi.json")

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        snap = repo.latest_snapshot()
        return {
            "status": "ok",
            "version": __version__,
            "phase": PHASE,
            "has_snapshot": snap is not None,
            "snapshot_id": snap.get("snapshot_id") if snap else None,
            "snapshot_created_utc": snap.get("created_utc") if snap else None,
        }

    @app.get("/api/snapshot")
    def snapshot() -> dict[str, Any]:
        snap = repo.latest_snapshot()
        if snap is None:
            raise HTTPException(status_code=503, detail="No snapshot yet: is the engine running?")
        return snap

    @app.get("/api/events")
    def events(
        limit: int = Query(100, ge=1, le=1000),
        category: str | None = None,
        search: str | None = None,
    ) -> list[dict[str, Any]]:
        return repo.events(limit=limit, category=category, search=search)

    @app.get("/api/alerts")
    def alerts(after_id: int = Query(0, ge=0), limit: int = Query(50, ge=1, le=500)) -> list[dict[str, Any]]:
        """Alert-worthy events newer than ``after_id``, oldest first (see audit/alerts.py)."""
        return alerts_from_events(repo.events_after(after_id, ALERT_CATEGORIES, limit * 4))[-limit:]

    @app.get("/api/chart")
    def chart(tf: str = "M5", bars: int = Query(120, ge=10, le=300)) -> dict[str, Any]:
        """Candles for the chart: [time, open, high, low, close], oldest first; the last one is forming."""
        data = repo.latest_chart()
        if data is None:
            raise HTTPException(status_code=503, detail="No chart data yet: is the engine running?")
        candles = data["timeframes"].get(tf.upper())
        if candles is None:
            raise HTTPException(status_code=404, detail=f"chart timeframes: {sorted(data['timeframes'])}")
        return {"timeframe": tf.upper(), "snapshot_id": data["snapshot_id"], "candles": candles[-bars:]}

    @app.post("/api/commands")
    def post_command(cmd: Command, x_api_token: str | None = Header(default=None)) -> dict[str, Any]:
        if api_token and not hmac.compare_digest(x_api_token or "", api_token):
            raise HTTPException(status_code=401, detail="Missing or wrong X-API-Token")
        kind = cmd.kind.upper()
        if kind not in COMMAND_KINDS:
            raise HTTPException(status_code=422, detail=f"kind must be one of {list(COMMAND_KINDS)}")
        if kind in ("APPROVE", "REJECT") and not cmd.setup_id:
            raise HTTPException(status_code=422, detail="setup_id is required")
        payload = {}
        if kind == "APPROVE":
            if None in (cmd.volume, cmd.stop_loss, cmd.take_profit):
                raise HTTPException(status_code=422, detail="volume, stop_loss and take_profit are required")
            payload = {"volume": cmd.volume, "stop_loss": cmd.stop_loss, "take_profit": cmd.take_profit}
        elif kind == "PAUSE":
            stop_all_trading(repo, "dashboard", cmd.reason or "")
            payload = {"reason": cmd.reason or ""}
        elif kind == "RESUME":
            payload = {"confirm": cmd.confirm or ""}
        command_id = repo.add_command(kind, cmd.setup_id, payload)
        return {"command_id": command_id, "status": "PENDING",
                "note": "The engine checks and answers this command on its next cycle."}

    @app.get("/api/commands/{command_id}")
    def get_command(command_id: int) -> dict[str, Any]:
        row = repo.command(command_id)
        if row is None:
            raise HTTPException(status_code=404, detail="no such command")
        return row

    return app
