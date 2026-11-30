"""Phone / web app: login, app controls (mode, confidence), scan, chart, manual trade (api/app_api.py)."""

from pathlib import Path

import pytest
from _helpers import ts
from _trading import Market
from fastapi.testclient import TestClient

from xauusd_bot.api.app_api import MAX_FAILED_LOGINS, AppAuth, create_app_server
from xauusd_bot.config.settings import AppSettings
from xauusd_bot.config.trading_parameters import M36Parameters
from xauusd_bot.database.repository import Repository
from xauusd_bot.engine.runner import Engine
from xauusd_bot.execution import app_control
from xauusd_bot.execution.modes import TradingMode
from xauusd_bot.market.synthetic import SyntheticProvider

PASSWORD = "correct horse battery"
AUTO = M36Parameters(enable_auto_trading=True)
SETUP = "SETUP_PDH_PERIOD_M5_1795582800"
END = ts(2026, 11, 25, 12, 30)


def client(tmp_path: Path, repo: Repository | None = None, clock=None):
    repo = repo or Repository(":memory:")
    auth = AppAuth(PASSWORD, tmp_path / "secret.key", clock=clock or __import__("time").time)
    return TestClient(create_app_server(repo, auth, ["https://bot.netlify.app"])), repo, auth


def login(c: TestClient) -> dict:
    token = c.post("/api/app/login", json={"password": PASSWORD}).json()["token"]
    return {"Authorization": f"Bearer {token}"}


# --- login ------------------------------------------------------------------
def test_short_password_refused(tmp_path):
    with pytest.raises(ValueError):
        AppAuth("short", tmp_path / "s.key")


def test_every_route_needs_login_except_health(tmp_path):
    c, _, _ = client(tmp_path)
    assert c.get("/api/health").status_code == 200
    for path in ("/api/snapshot", "/api/app/overview", "/api/app/scan", "/api/app/chart", "/api/events"):
        assert c.get(path).status_code == 401, path
    assert c.post("/api/app/mode", json={"mode": "FULL_AUTO"}).status_code == 401
    assert c.get("/api/app/scan", headers={"Authorization": "Bearer nonsense.abc"}).status_code == 401
    assert c.post("/api/app/login", json={"password": "wrong password!"}).status_code == 401
    assert c.get("/api/app/scan", headers=login(c)).status_code == 503  # signed in; engine not running yet


def test_dashboard_command_route_is_not_exposed(tmp_path):
    c, _, _ = client(tmp_path)
    r = c.post("/api/commands", json={"kind": "RESUME", "confirm": "RESUME TRADING"}, headers=login(c))
    assert r.status_code in (404, 405)


def test_tokens_expire_and_sign_out_everywhere(tmp_path):
    now = [1_000_000.0]
    c, _, auth = client(tmp_path, clock=lambda: now[0])
    h = login(c)
    assert auth.check(h["Authorization"][7:])
    now[0] += 8 * 86400
    assert not auth.check(h["Authorization"][7:])
    now[0] = 1_000_000.0
    assert c.post("/api/app/logout-all", headers=h).status_code == 200
    assert not auth.check(h["Authorization"][7:])


def test_login_lockout(tmp_path, monkeypatch):
    monkeypatch.setattr("xauusd_bot.api.app_api.time.sleep", lambda s: None)
    c, _, _ = client(tmp_path)
    for _ in range(MAX_FAILED_LOGINS):
        assert c.post("/api/app/login", json={"password": "nope nope nope"}).status_code == 401
    assert c.post("/api/app/login", json={"password": PASSWORD}).status_code == 429


def test_cors_preflight_for_netlify_origin(tmp_path):
    c, _, _ = client(tmp_path)
    r = c.options("/api/app/scan", headers={"Origin": "https://bot.netlify.app",
                                            "Access-Control-Request-Method": "GET",
                                            "Access-Control-Request-Headers": "authorization"})
    assert r.status_code == 200 and r.headers["access-control-allow-origin"] == "https://bot.netlify.app"
    r = c.options("/api/app/scan", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in r.headers


def test_settings_read_app_variables():
    s = AppSettings.from_env({"XLS_APP_PASSWORD": PASSWORD, "XLS_APP_ORIGINS": "https://a.netlify.app/, https://b.app"})
    assert s.app_port == 8766 and s.app_origins == ("https://a.netlify.app", "https://b.app")
    assert s.redacted()["app_password"] == "***"


# --- app controls in the executor ---------------------------------------------
def test_mode_from_app_overrides_start_mode_and_auto_needs_confirmation():
    mk = Market(params=AUTO)
    ex = mk.executor(TradingMode.SIGNAL_ONLY, app_controls=True)
    assert app_control.set_mode(mk.repo, "FULL_AUTO", "app") == (
        False, "Auto trading must be confirmed with 'START AUTO TRADING'")
    mk.run(ex)
    assert mk.broker.sent == []
    assert app_control.set_mode(mk.repo, "full_auto", "app", "start auto trading")[0]
    mk.run(ex)
    assert ex.mode is TradingMode.FULL_AUTO and len(mk.broker.sent) == 1
    assert mk.repo.events(search="MODE_CHANGED")


def test_app_mode_ignored_without_app_controls():
    mk = Market(params=AUTO)
    ex = mk.executor(TradingMode.SIGNAL_ONLY)
    app_control.set_mode(mk.repo, "FULL_AUTO", "app", "START AUTO TRADING")
    mk.run(ex)
    assert ex.mode is TradingMode.SIGNAL_ONLY and mk.broker.sent == []


def test_confidence_threshold_blocks_lower_quality_and_never_goes_below_ea_minimum():
    mk = Market(params=AUTO)  # the READY setup scores 89
    ex = mk.executor(TradingMode.FULL_AUTO, app_controls=True)
    assert app_control.set_confidence(mk.repo, 60, 70, "app")[0] is False
    assert app_control.set_confidence(mk.repo, 90, 70, "app")[0]
    mk.run(ex)
    assert mk.broker.sent == []
    assert any("below the app confidence threshold 90/100" in m for _, _, m in mk.sc.events)
    app_control.set_confidence(mk.repo, 85, 70, "app")
    mk.run(ex)
    assert len(mk.broker.sent) == 1


def test_default_confidence_is_80_with_app_controls_and_70_without():
    mk = Market(params=AUTO)
    assert mk.executor(TradingMode.FULL_AUTO, app_controls=True).min_confidence == 80
    assert mk.executor(TradingMode.FULL_AUTO).min_confidence == 70


def test_leaving_manual_mode_drops_the_waiting_trade():
    mk = Market(params=AUTO)
    ex = mk.executor(TradingMode.MANUAL_APPROVAL, app_controls=True)
    mk.run(ex)
    assert ex.proposal is not None
    app_control.set_mode(mk.repo, "SIGNAL_ONLY", "app")
    mk.run(ex)
    assert ex.proposal is None and mk.broker.sent == []


# --- API over a real engine snapshot -----------------------------------------
def test_manual_trade_through_the_app(tmp_path):
    mk = Market(params=AUTO)
    c, repo, _ = client(tmp_path, mk.repo)
    h = login(c)
    ex = mk.executor(TradingMode.MANUAL_APPROVAL, app_controls=True)
    mk.run(ex)
    repo.save_snapshot({"snapshot_id": 1, "created_utc": "2026-11-30T10:00:00Z",
                        "trading": ex.status(mk.account, mk.terminal)})
    r = c.post("/api/app/trade", json={"setup_id": SETUP} | approve_payload(), headers=h)
    assert r.status_code == 200
    mk.run(ex)
    assert c.get(f"/api/app/commands/{r.json()['command_id']}", headers=h).json()["status"] == "DONE"
    assert len(mk.broker.sent) == 1


def test_manual_trade_refused_outside_manual_mode(tmp_path):
    c, repo, _ = client(tmp_path)
    repo.save_snapshot({"snapshot_id": 1, "created_utc": "2026-11-30T10:00:00Z", "trading": {"mode": "FULL_AUTO"}})
    r = c.post("/api/app/trade", json={"setup_id": SETUP} | approve_payload(), headers=login(c))
    assert r.status_code == 409


def test_scan_chart_overview_mode_and_stop_from_engine(tmp_path):
    repo = Repository(":memory:")
    eng = Engine(M36Parameters(), SyntheticProvider(end_time=END), repo, data_dir=tmp_path, app_controls=True)
    eng.cycle(utc_now=END + 59)
    c, _, _ = client(tmp_path, repo)
    h = login(c)
    scan = c.get("/api/app/scan", headers=h).json()
    assert scan["min_confidence"] == 80 and scan["ea_minimum"] == 70
    assert all(s["quality"] >= 80 for s in scan["signals"]) and all(s["quality"] < 80 for s in scan["watching"])
    ch = c.get("/api/app/chart?tf=m5&bars=100", headers=h).json()
    assert ch["timeframe"] == "M5" and len(ch["candles"]) == 100 and ch["levels"]
    assert all(m["time"] >= ch["candles"][0][0] for m in ch["markers"])
    ov = c.get("/api/app/overview", headers=h).json()
    assert ov["trading"]["mode"] == "SIGNAL_ONLY" and ov["trading"]["min_confidence"] == 80
    assert c.post("/api/app/mode", json={"mode": "FULL_AUTO"}, headers=h).status_code == 422
    assert c.post("/api/app/mode", json={"mode": "MANUAL_APPROVAL"}, headers=h).status_code == 200
    assert c.post("/api/app/confidence", json={"min_confidence": 90}, headers=h).status_code == 200
    assert c.post("/api/app/stop", json={"reason": "phone"}, headers=h).status_code == 200
    assert c.post("/api/app/resume", json={"confirm": "yes"}, headers=h).status_code == 422
    eng.cycle(utc_now=END + 60)
    ov = c.get("/api/app/overview", headers=h).json()
    assert ov["trading"]["mode"] == "MANUAL_APPROVAL" and ov["trading"]["min_confidence"] == 90
    assert ov["trading"]["paused"] is True


def approve_payload() -> dict:
    return {"volume": 0.12, "stop_loss": 101.78, "take_profit": 89.0}


def test_app_demo_simulation_trades_in_auto_mode():
    from xauusd_bot import app_demo

    repo = Repository(":memory:")
    app_control.set_mode(repo, "FULL_AUTO", "test", app_control.AUTO_CONFIRMATION)
    engine, provider, broker, setups = app_demo.build(repo)
    assert engine.provider.source_name == "SIMULATION" and len(setups) >= 4
    provider.set_index(provider.index_at(setups[0] - 3600))
    for _ in range(150):
        app_demo.step(engine, provider, broker)
    orders = repo.recent_orders()
    assert [(o["side"], o["status"], o["mode"]) for o in orders] == [("SELL", "ACCEPTED", "FULL_AUTO")]


def test_app_pages_served_at_root_and_api_still_needs_login(tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>Gold Bot</html>")
    repo = Repository(":memory:")
    c = TestClient(create_app_server(repo, AppAuth(PASSWORD, tmp_path / "s.key"), None, dist))
    assert "Gold Bot" in c.get("/").text
    assert c.get("/api/app/overview").status_code == 401
    assert c.get("/api/health").status_code == 200
