"""Phase 4 wiring: engine snapshot, command API, MT5 broker-state reads."""

from types import SimpleNamespace

from _helpers import ts
from fastapi.testclient import TestClient

from xauusd_bot.api.server import create_app
from xauusd_bot.config.settings import AppSettings
from xauusd_bot.config.trading_parameters import M36Parameters
from xauusd_bot.core.models import OrderInfo, PositionInfo
from xauusd_bot.database.repository import Repository
from xauusd_bot.engine.runner import Engine
from xauusd_bot.execution.modes import TradingMode
from xauusd_bot.market.synthetic import SyntheticProvider
from xauusd_bot.mt5_connector.provider import MT5Provider

END = ts(2026, 11, 25, 12, 30)


def engine(tmp_path, mode=TradingMode.SIGNAL_ONLY, paper=False, **params):
    repo = Repository(":memory:")
    prov = SyntheticProvider(end_time=END, paper_trading=paper)
    return Engine(M36Parameters(**params), prov, repo, data_dir=tmp_path, mode=mode), repo, prov


def test_snapshot_has_trading_exposure_and_daily_guard(tmp_path):
    eng, _, _ = engine(tmp_path)
    snap = eng.cycle(utc_now=END + 59)
    t = snap["trading"]
    assert t["order_code_present"] is True and t["mode"] == "SIGNAL_ONLY" and not t["can_send"]
    assert snap["exposure"]["available"] and snap["exposure"]["external"]["details"] == "NONE"
    assert snap["daily_guard"] == {"ok": True, "reason": "DAILY GUARD OK", "trades_today": 0, "daily_net": 0.0,
                                   "daily_limit_money": 300.0}
    assert all("risk" in c for c in snap["strategy"]["candidates"])


def test_paper_mode_full_auto_has_no_blockers(tmp_path):
    eng, _, _ = engine(tmp_path, TradingMode.FULL_AUTO, paper=True, enable_auto_trading=True)
    assert eng.cycle(utc_now=END + 59)["trading"]["blockers"] == []


def test_exposure_audit_and_classification_in_engine(tmp_path):
    eng, _, prov = engine(tmp_path)
    eng.cycle(utc_now=END + 59)
    prov.paper.position_list.append(PositionInfo(5, "XAUUSDm", 0, True, 0.1, 2650.0))
    prov.paper.order_list.append(OrderInfo(6, "XAUUSDm", 777, 3))
    snap = eng.cycle(utc_now=END + 60)
    ex = snap["exposure"]
    assert ex["manual"]["buy_positions"] == 1 and ex["other_ea"]["details"] == "OTHER EA PENDING ORDER #6 MAGIC 777"
    life = [l for l in snap["strategy"]["lifecycle_history"] if "SYMBOL_EXPOSURE" in l]
    assert "EXTERNAL_EXPOSURE_DETECTED_OR_CHANGED" in life[0] and "EXTERNAL_EXPOSURE_CLEARED" in life[1]


def test_command_api_queues_and_engine_answers(tmp_path):
    eng, repo, _ = engine(tmp_path)
    client = TestClient(create_app(repo))
    r = client.post("/api/commands", json={"kind": "pause"})
    assert r.status_code == 200 and r.json()["status"] == "PENDING"
    cid = r.json()["command_id"]
    snap = eng.cycle(utc_now=END + 59)
    assert snap["trading"]["paused"] is True
    assert client.get(f"/api/commands/{cid}").json()["status"] == "DONE"
    assert client.post("/api/commands", json={"kind": "SELL"}).status_code == 422
    assert client.post("/api/commands", json={"kind": "APPROVE", "setup_id": "X"}).status_code == 422
    assert client.post("/api/commands", json={"kind": "REJECT"}).status_code == 422


def test_command_api_token(tmp_path):
    repo = Repository(":memory:")
    client = TestClient(create_app(repo, api_token="s3cret"))
    assert client.post("/api/commands", json={"kind": "PAUSE"}).status_code == 401
    assert client.post("/api/commands", json={"kind": "PAUSE"}, headers={"X-API-Token": "nope"}).status_code == 401
    assert client.post("/api/commands", json={"kind": "PAUSE"}, headers={"X-API-Token": "s3cret"}).status_code == 200
    assert client.get("/api/health").status_code == 200  # reads stay open on localhost


def test_settings_trading_defaults():
    s = AppSettings.from_env({})
    assert s.trading_mode == "SIGNAL_ONLY" and s.approval_timeout_seconds == 60 and s.api_token is None
    s = AppSettings.from_env({"XLS_TRADING_MODE": "manual_approval", "XLS_API_TOKEN": "t"})
    assert s.trading_mode == "MANUAL_APPROVAL" and s.redacted()["api_token"] == "***"


class FakeMT5:
    ORDER_TYPE_BUY, ORDER_TYPE_SELL = 0, 1

    def __init__(self, none_error=(1, "Success")):
        self.none_error = none_error
        self.calls = []

    def last_error(self):
        return self.none_error

    def positions_get(self, symbol):
        return (SimpleNamespace(ticket=1, symbol=symbol, magic=0, type=1, volume=0.2, price_open=2650.0, sl=0.0,
                                tp=0.0, profit=-3.0, swap=0.0, comment="", time=5),)

    def orders_get(self, symbol):
        return None

    def history_deals_get(self, date_from, date_to):
        self.calls.append((date_from.timestamp(), date_to.timestamp()))
        return None

    def order_calc_profit(self, kind, symbol, volume, open_, close):
        return (close - open_) * volume * 100 * (1 if kind == 0 else -1)

    def order_calc_margin(self, kind, symbol, volume, price):
        return None


def provider(fake):
    p = MT5Provider(AppSettings(), "XAUUSDm")
    p.conn._mt5 = fake
    return p


def test_mt5_broker_state_reads():
    p = provider(FakeMT5())
    pos = p.positions()
    assert pos[0].is_buy is False and pos[0].volume == 0.2
    assert p.orders() == []  # None with error code 1 means "nothing found"
    assert p.deals_between(100, 200) == [] and p.mt5.calls == [(100.0, 200.0)]
    assert p.calc_profit(True, 1.0, 100.0, 101.0) == -100.0
    assert p.calc_margin(False, 1.0, 100.0) is None
    p = provider(FakeMT5(none_error=(-10004, "No IPC connection")))
    assert p.orders() is None and p.deals_between(0, 1) is None  # real errors fail closed


def test_dashboard_trading_rows(tmp_path):
    from _trading import M5, Market

    from xauusd_bot.dashboard.client import (ORDER_COLUMNS, RISK_COLUMNS, approve_payload, exposure_rows,
                                             header_rows, order_rows, proposal, proposal_text, risk_rows)

    mk = Market(params=M36Parameters(enable_auto_trading=True))
    ex = mk.executor(TradingMode.MANUAL_APPROVAL)
    mk.run(ex)
    snap = {"symbol_spec": {"digits": 3}, "strategy": mk.strategy.snapshot(),
            "trading": ex.status(mk.account, mk.terminal),
            "exposure": {"available": True, "ours": False, "manual": {}, "other_ea": {"details": "NONE"},
                         "external": {"details": "NONE"}},
            "daily_guard": {"reason": "DAILY GUARD OK", "trades_today": 0, "daily_net": 0.0,
                            "daily_limit_money": 300.0}}
    m5 = next(r for r in risk_rows(snap) if r[0] == "M5")
    assert len(m5) == len(RISK_COLUMNS) and m5[2:5] == ["YES", "BROKER-BASED RISK CHECKS PASSED - DRY RUN ONLY", "97.900"]
    pr = proposal(snap)
    assert approve_payload(pr) == {"volume": 0.12, "stop_loss": 101.78, "take_profit": 89.0}
    assert proposal_text(pr, 3).startswith("SELL 0.12 lots on M5 | entry about 97.900 | SL 101.780 | TP 89.000")
    assert dict(exposure_rows(snap))["Daily net / loss limit"] == "0.00 / -300.00"
    assert dict(header_rows(snap))["Can send orders"] == "YES (demo account)"
    mk.repo.add_command("APPROVE", pr["setup_id"], approve_payload(pr))
    mk.run(ex)
    snap["trading"] = ex.status(mk.account, mk.terminal)
    rows = order_rows(snap)
    assert len(rows) == 1 and len(rows[0]) == len(ORDER_COLUMNS) and rows[0][9] == "ACCEPTED"
    assert mk.strategy.analysis[M5].setup_phase == "ORDER EXECUTED"
