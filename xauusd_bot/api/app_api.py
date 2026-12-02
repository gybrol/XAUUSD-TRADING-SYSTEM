"""API for the phone / web app (``webapp/``, hosted on Netlify), served on its own port.

MT5 runs only on Windows, so the engine stays on your PC. This server runs next to it on
127.0.0.1:``XLS_APP_PORT`` (default 8766), and a tunnel (ngrok or Cloudflare) gives it an HTTPS
address the app can reach from anywhere. The local dashboards keep using 127.0.0.1:8765 unchanged.

Security:
* It does not start without ``XLS_APP_PASSWORD`` (12 characters or more).
* Every route except ``/api/health`` and ``/api/app/login`` needs a session token
  (``Authorization: Bearer ...``). The login exchanges the password for a token signed with a
  random secret kept in the data folder; the phone stores the token, never the password.
  Tokens last ``XLS_APP_SESSION_DAYS`` (default 7). "Sign out everywhere" replaces the secret.
* After 10 failed logins in 15 minutes, logins are refused for 15 minutes.
* Browsers may call it only from ``XLS_APP_ORIGINS`` (your Netlify address; default any origin,
  which is safe because the token is sent in a header, not a cookie).

The app can read everything the dashboards show, run a scan, choose the trading mode, set the
confidence threshold, approve the READY trade (MANUAL_APPROVAL) and use the emergency stop.
It cannot close or modify positions and cannot bypass any safeguard: orders still go through the
engine and every M36.1 check, and this build refuses live accounts. No order code here.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from ..dashboard.chart_data import CHART_TIMEFRAMES, overlays
from ..database.repository import Repository
from ..execution import app_control
from ..execution.stop_control import RESUME_CONFIRMATION, stop_all_trading

MIN_PASSWORD_LENGTH = 12
MAX_FAILED_LOGINS = 10
LOCKOUT_SECONDS = 15 * 60
OPEN_PATHS = {"/api/health", "/api/app/login"}
TF_SECONDS = {"M1": 60, "M5": 300, "M15": 900, "M30": 1800, "H1": 3600, "H4": 14400}


class AppAuth:
    """Password login and signed session tokens for one user (the owner of the PC)."""

    def __init__(self, password: str, secret_file: Path, session_days: float = 7.0,
                 clock=time.time):
        if len(password or "") < MIN_PASSWORD_LENGTH:
            raise ValueError(f"XLS_APP_PASSWORD must be at least {MIN_PASSWORD_LENGTH} characters")
        self._password = password
        self._secret_file = secret_file
        self.session_seconds = int(session_days * 86400)
        self.clock = clock
        self._failures: list[float] = []
        self._lock = threading.Lock()
        self._secret = self._load_secret()

    def _load_secret(self) -> bytes:
        try:
            raw = self._secret_file.read_text().strip()
            if len(raw) >= 64:
                return bytes.fromhex(raw)
        except (OSError, ValueError):
            pass
        return self.rotate()

    def rotate(self) -> bytes:
        """New signing secret: every token issued so far stops working."""
        secret = secrets.token_bytes(32)
        self._secret_file.parent.mkdir(parents=True, exist_ok=True)
        self._secret_file.write_text(secret.hex())
        try:
            os.chmod(self._secret_file, 0o600)
        except OSError:
            pass
        self._secret = secret
        return secret

    def _key(self) -> bytes:
        # The password is part of the key, so changing it also signs everyone out.
        return hashlib.sha256(self._secret + self._password.encode()).digest()

    def locked_for(self) -> int:
        now = self.clock()
        with self._lock:
            self._failures = [t for t in self._failures if now - t < LOCKOUT_SECONDS]
            if len(self._failures) >= MAX_FAILED_LOGINS:
                return int(LOCKOUT_SECONDS - (now - self._failures[0])) + 1
        return 0

    def login(self, password: str) -> dict[str, Any]:
        wait = self.locked_for()
        if wait:
            raise HTTPException(status_code=429, detail=f"Too many failed logins. Try again in {wait // 60 + 1} min.")
        if not hmac.compare_digest((password or "").encode(), self._password.encode()):
            with self._lock:
                self._failures.append(self.clock())
            time.sleep(0.5)
            raise HTTPException(status_code=401, detail="Wrong password")
        expires = int(self.clock()) + self.session_seconds
        body = base64.urlsafe_b64encode(json.dumps({"exp": expires, "n": secrets.token_hex(8)}).encode()).decode()
        sig = hmac.new(self._key(), body.encode(), hashlib.sha256).hexdigest()
        return {"token": f"{body}.{sig}", "expires_utc": expires}

    def check(self, token: str | None) -> bool:
        if not token or "." not in token:
            return False
        body, sig = token.rsplit(".", 1)
        good = hmac.new(self._key(), body.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, good):
            return False
        try:
            exp = int(json.loads(base64.urlsafe_b64decode(body.encode()))["exp"])
        except (ValueError, KeyError, TypeError):
            return False
        return exp > self.clock()


class Login(BaseModel):
    password: str


class ModeChange(BaseModel):
    mode: str
    confirm: str | None = None


class ConfidenceChange(BaseModel):
    min_confidence: int


class ManualTrade(BaseModel):
    setup_id: str
    volume: float
    stop_loss: float
    take_profit: float


class StopRequest(BaseModel):
    reason: str | None = None


class ResumeRequest(BaseModel):
    confirm: str | None = None


# ----------------------------------------------------------------------
def _snapshot(repo: Repository) -> dict[str, Any]:
    snap = repo.latest_snapshot()
    if snap is None:
        raise HTTPException(status_code=503, detail="No data yet: is the bot running on your PC?")
    return snap


def _age_seconds(snap: dict[str, Any]) -> float | None:
    from datetime import datetime, timezone

    try:
        t = datetime.strptime(snap["created_utc"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    except (KeyError, TypeError, ValueError):
        return None
    return round(time.time() - t.timestamp(), 1)


def _min_quality(snap: dict[str, Any]) -> int:
    return int(((snap.get("parameters") or {}).get("values") or {}).get("minimum_quality_score", 70))


def signals(snap: dict[str, Any], min_confidence: int) -> dict[str, Any]:
    """Scan result: active setups at or above the confidence threshold, best first.

    ``status`` is READY when the setup is fully confirmed and its risk preview is valid
    (entry, SL, TP and lots are then known); the engine acts only on the one it selects.
    """
    strat = snap.get("strategy") or {}
    sel = strat.get("selection") or {}
    trading = snap.get("trading") or {}
    proposal = trading.get("proposal") or {}
    high, watching = [], []
    for c in strat.get("candidates", []):
        if not c.get("active"):
            continue
        q = (c.get("quality") or {}).get("final", 0)
        rp = c.get("risk") or {}
        ready = bool(rp.get("valid")) and sel.get("ready") == c["timeframe"]
        row = {
            "setup_id": c.get("setup_id"),
            "timeframe": c["timeframe"],
            "side": c.get("direction"),
            "quality": q,
            "quality_parts": c.get("quality"),
            "phase": c.get("phase"),
            "status": "READY" if ready else "DEVELOPING",
            "selected": sel.get("best") == c["timeframe"],
            "source_level": c.get("source_level"),
            "liquidity_price": c.get("liquidity_price"),
            "next_step": c.get("next_step"),
            "diagnostic": c.get("diagnostic"),
            "risk_reason": c.get("risk_reason"),
            "entry": rp.get("entry") if rp.get("valid") else None,
            "stop_loss": rp.get("stop_loss") if rp.get("valid") else None,
            "take_profit": rp.get("take_profit") if rp.get("valid") else None,
            "volume": rp.get("volume") if rp.get("valid") else None,
            "reward_risk": rp.get("reward_risk") if rp.get("valid") else None,
            "risk_money": rp.get("risk_money") if rp.get("valid") else None,
            "awaiting_approval": bool(proposal) and proposal.get("setup_id") == c.get("setup_id"),
            "approved": bool(proposal.get("approved")) and proposal.get("setup_id") == c.get("setup_id"),
        }
        (high if q >= min_confidence else watching).append(row)
    key = (lambda r: (r["status"] != "READY", -r["quality"]))
    return {
        "scanned_utc": snap.get("created_utc"),
        "data_age_seconds": _age_seconds(snap),
        "min_confidence": min_confidence,
        "ea_minimum": _min_quality(snap),
        "selection": sel.get("reason"),
        "htf_bias": (strat.get("htf_priority") or {}).get("text"),
        "conflict": bool(strat.get("symbol_conflict")),
        "signals": sorted(high, key=key),
        "watching": sorted(watching, key=key),
    }


def overview(snap: dict[str, Any], repo: Repository) -> dict[str, Any]:
    trading = snap.get("trading") or {}
    exposure = snap.get("exposure") or {}
    magic = ((snap.get("parameters") or {}).get("values") or {}).get("magic_number")
    perf = snap.get("performance") or {}
    positions = [p | {"ours": p.get("magic") == magic} for p in exposure.get("positions", [])]
    return {
        "data_age_seconds": _age_seconds(snap),
        "created_utc": snap.get("created_utc"),
        "app_version": snap.get("app_version"),
        "data_source": snap.get("data_source"),
        "symbol": snap.get("symbol"),
        "connection": snap.get("connection"),
        "account": snap.get("account"),
        "tick": snap.get("tick"),
        "server_time_text": snap.get("server_time_text"),
        "trading": {k: trading.get(k) for k in (
            "mode", "enable_auto_trading", "account_is_demo", "paused", "stop", "can_send", "blockers",
            "min_confidence", "approval_timeout_seconds", "proposal", "last_result", "app_controls")},
        "daily_guard": snap.get("daily_guard"),
        "positions": positions,
        "orders": trading.get("orders", [])[:10],
        "performance": {"summary": perf.get("summary"), "trades": (perf.get("trades") or [])[:20]},
        "auto_confirmation": app_control.AUTO_CONFIRMATION,
        "resume_confirmation": RESUME_CONFIRMATION,
    }


def chart(snap: dict[str, Any], data: dict[str, Any], tf: str, bars: int) -> dict[str, Any]:
    candles = data["timeframes"].get(tf)
    if candles is None:
        raise HTTPException(status_code=404, detail=f"chart timeframes: {sorted(data['timeframes'])}")
    candles = candles[-bars:]
    step = TF_SECONDS.get(tf, 60)
    first = candles[0][0] if candles else 0

    def bar(t: int | None) -> int | None:  # marker time -> the bar that contains it
        if not t or t < first:
            return None
        return int(t) // step * step

    ov = overlays(snap, tf)
    markers = []
    for s in ov["sweeps"]:
        if (t := bar(s["time"])) is not None:
            markers.append({"time": t, "kind": "SWEEP", "side": s["direction"], "price": s["price"],
                            "text": f"Sweep {s['level']}"})
    perf = snap.get("performance") or {}
    for tr in perf.get("trades") or []:
        if (t := bar(tr.get("open_time"))) is not None:
            markers.append({"time": t, "kind": "OPEN", "side": tr["side"], "price": tr["open_price"],
                            "text": f"{tr['side']} {tr['volume']:.2f}"})
        if (t := bar(tr.get("close_time"))) is not None:
            markers.append({"time": t, "kind": "CLOSE", "side": tr["side"], "price": tr["close_price"],
                            "text": f"{'+' if tr['net'] >= 0 else ''}{tr['net']:.2f} {tr.get('exit_reason') or ''}".strip()})
    magic = ((snap.get("parameters") or {}).get("values") or {}).get("magic_number")
    for p in (snap.get("exposure") or {}).get("positions", []):
        if p.get("magic") == magic and (t := bar(p.get("time"))) is not None:
            side = "BUY" if p.get("is_buy") else "SELL"
            markers.append({"time": t, "kind": "OPEN", "side": side, "price": p.get("price_open"),
                            "text": f"{side} {p.get('volume', 0):.2f} open"})
    markers.sort(key=lambda m: m["time"])
    return {"timeframe": tf, "snapshot_id": data["snapshot_id"], "candles": candles, "levels": ov["levels"],
            "fvg": ov["fvg"], "lines": ov["lines"], "markers": markers, "timeframes": list(CHART_TIMEFRAMES)}


# ----------------------------------------------------------------------
def add_app_routes(app: FastAPI, repo: Repository, auth: AppAuth, origins: list[str] | None = None) -> None:
    router = APIRouter(prefix="/api/app")

    @app.middleware("http")
    async def require_login(request: Request, call_next):
        path = request.url.path
        if request.method != "OPTIONS" and path.startswith("/api") and path not in OPEN_PATHS:
            header = request.headers.get("authorization", "")
            token = header[7:] if header.lower().startswith("bearer ") else None
            if not auth.check(token):
                return JSONResponse({"detail": "Please sign in again"}, status_code=401)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    app.add_middleware(CORSMiddleware, allow_origins=origins or ["*"], allow_credentials=False,
                       allow_methods=["GET", "POST"],
                       allow_headers=["Authorization", "Content-Type", "ngrok-skip-browser-warning"], max_age=600)

    def ea_min() -> int:
        snap = repo.latest_snapshot()
        return _min_quality(snap) if snap else 70

    @router.post("/login")
    def login(body: Login) -> dict[str, Any]:
        return auth.login(body.password)

    @router.post("/logout-all")
    def logout_all() -> dict[str, Any]:
        auth.rotate()
        return {"ok": True, "message": "Every device has been signed out"}

    @router.get("/overview")
    def get_overview() -> dict[str, Any]:
        return overview(_snapshot(repo), repo)

    @router.get("/scan")
    def scan() -> dict[str, Any]:
        """The engine scans all timeframes every second; this returns the latest result."""
        snap = _snapshot(repo)
        return signals(snap, app_control.confidence(repo, _min_quality(snap)))

    @router.get("/chart")
    def get_chart(tf: str = "M5", bars: int = Query(300, ge=20, le=300)) -> dict[str, Any]:
        snap = _snapshot(repo)
        data = repo.latest_chart()
        if data is None:
            raise HTTPException(status_code=503, detail="No chart data yet: is the bot running on your PC?")
        return chart(snap, data, tf.upper(), bars)

    @router.get("/events")
    def events(limit: int = Query(50, ge=1, le=300), category: str | None = None) -> list[dict[str, Any]]:
        return repo.events(limit=limit, category=category)

    @router.post("/mode")
    def set_mode(body: ModeChange) -> dict[str, Any]:
        ok, message = app_control.set_mode(repo, body.mode, "app", body.confirm)
        if not ok:
            raise HTTPException(status_code=422, detail=message)
        return {"ok": True, "message": message + ". The bot applies it within a second."}

    @router.post("/confidence")
    def set_confidence(body: ConfidenceChange) -> dict[str, Any]:
        ok, message = app_control.set_confidence(repo, body.min_confidence, ea_min(), "app")
        if not ok:
            raise HTTPException(status_code=422, detail=message)
        return {"ok": True, "message": message}

    @router.post("/trade")
    def trade(body: ManualTrade) -> dict[str, Any]:
        """Place the READY trade shown in the app (MANUAL_APPROVAL mode): an approval for exactly these
        lots, SL and TP. The engine re-runs every check before it sends anything."""
        snap = _snapshot(repo)
        mode = (snap.get("trading") or {}).get("mode")
        if mode != "MANUAL_APPROVAL":
            raise HTTPException(status_code=409, detail=f"Manual trading needs Manual mode (the bot is in {mode})")
        command_id = repo.add_command("APPROVE", body.setup_id, {"volume": body.volume, "stop_loss": body.stop_loss,
                                                                 "take_profit": body.take_profit})
        return {"command_id": command_id, "status": "PENDING"}

    @router.post("/skip")
    def skip(body: ManualTrade) -> dict[str, Any]:
        command_id = repo.add_command("REJECT", body.setup_id, {})
        return {"command_id": command_id, "status": "PENDING"}

    @router.get("/commands/{command_id}")
    def command(command_id: int) -> dict[str, Any]:
        row = repo.command(command_id)
        if row is None:
            raise HTTPException(status_code=404, detail="no such command")
        return row

    @router.post("/stop")
    def stop(body: StopRequest) -> dict[str, Any]:
        stop_all_trading(repo, "app", body.reason or "")
        repo.add_command("PAUSE", None, {"reason": body.reason or ""})
        return {"ok": True, "message": "STOP ALL TRADING is on. Open positions keep their SL and TP."}

    @router.post("/resume")
    def resume(body: ResumeRequest) -> dict[str, Any]:
        if (body.confirm or "").strip().upper() != RESUME_CONFIRMATION:
            raise HTTPException(status_code=422, detail=f"Type '{RESUME_CONFIRMATION}' to resume")
        command_id = repo.add_command("RESUME", None, {"confirm": body.confirm})
        return {"command_id": command_id, "status": "PENDING"}

    app.include_router(router)


WEBAPP_DIST = Path(__file__).resolve().parents[2] / "webapp" / "dist"


def create_app_server(repo: Repository, auth: AppAuth, origins: list[str] | None = None,
                      static_dir: Path | None = None) -> FastAPI:
    """The app's server: the dashboards' read routes plus /api/app/*, all behind the login.

    With ``static_dir`` (the built ``webapp/dist``), it also serves the app's pages at ``/``, so one
    tunnel address is both the app and its bot address, and Netlify is optional. The pages hold no
    data or secrets; everything under /api still needs the login."""
    from .server import create_app

    app = create_app(repo, api_token=None)
    # The dashboards' command route stays local-only: the app uses /api/app/* instead.
    app.router.routes = [r for r in app.router.routes if getattr(r, "path", "") != "/api/commands"]
    add_app_routes(app, repo, auth, origins)
    if static_dir is not None and (static_dir / "index.html").is_file():
        from fastapi.staticfiles import StaticFiles

        app.mount("/", StaticFiles(directory=static_dir, html=True), name="webapp")
    return app
