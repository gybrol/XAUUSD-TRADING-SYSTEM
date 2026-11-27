"""Local HTTP API shared by the web and desktop dashboards.

Both dashboards read the same snapshot, so they always agree (acceptance test I5).
Bind to 127.0.0.1 only. To view from another PC, use an SSH or RDP tunnel rather
than exposing the port.

The only write endpoint is ``POST /api/commands``: APPROVE, REJECT, PAUSE, RESUME. It
queues the command; the engine checks and answers it on its next cycle, so the engine
stays the single process that can send orders. If ``XLS_API_TOKEN`` is set, the
command endpoint requires it in the ``X-API-Token`` header.
"""

from __future__ import annotations

from typing import Any

import hmac

from fastapi import FastAPI, Header, HTTPException, Query
from pydantic import BaseModel

from .. import PHASE, __version__
from ..database.repository import COMMAND_KINDS, Repository


class Command(BaseModel):
    kind: str
    setup_id: str | None = None
    volume: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None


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
