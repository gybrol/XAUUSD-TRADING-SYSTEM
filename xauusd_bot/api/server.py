"""Local read-only HTTP API shared by the web and desktop dashboards.

Both dashboards read the same snapshot, so they always agree (acceptance test I5).
Bind to 127.0.0.1 only. To view from another PC, use an SSH or RDP tunnel rather
than exposing the port.

Phase 1 has no write endpoints: no approve, reject or stop commands yet.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, HTTPException, Query

from .. import PHASE, __version__
from ..database.repository import Repository


def create_app(repo: Repository) -> FastAPI:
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

    return app
