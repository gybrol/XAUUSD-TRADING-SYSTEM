"""Phase 5: performance from deals, alerts, chart data and overlays, re-entry setting."""

from _helpers import ts
from fastapi.testclient import TestClient

from xauusd_bot.api.server import create_app
from xauusd_bot.audit.alerts import alerts_from_events
from xauusd_bot.audit.performance import closed_trades, performance
from xauusd_bot.config.settings import AppSettings
from xauusd_bot.config.trading_parameters import M36Parameters
from xauusd_bot.core.models import DealInfo
from xauusd_bot.dashboard.chart_data import overlays, visible_range
from xauusd_bot.dashboard.client import performance_rows, trade_rows
from xauusd_bot.database.repository import Repository
from xauusd_bot.engine.runner import Engine
from xauusd_bot.market.synthetic import SyntheticProvider

MAGIC = 9261109
DAY = 1_795_564_800


def deal(ticket, pos, entry, type_, time, profit=0.0, magic=MAGIC, volume=0.1, price=2650.0, reason=3,
         commission=0.0, symbol="XAUUSDm"):
    return DealInfo(ticket, symbol, magic, type_, entry, profit, 0.0, commission, 0.0, volume, price, time,
                    position_id=pos, reason=reason, comment="XLS M36 M5")


def sample_deals():
    return [
        deal(1, 100, 0, 1, DAY - 7200, commission=-0.5),            # SELL in
        deal(2, 100, 1, 0, DAY - 3600, profit=60.0, magic=0, reason=5),  # TP exit, broker stamps magic 0
        deal(3, 200, 0, 0, DAY + 600),                               # BUY in
        deal(4, 200, 1, 1, DAY + 1200, profit=-25.0, reason=4),      # SL exit
        deal(5, 300, 0, 0, DAY + 1800),                              # still open
        deal(6, 400, 0, 0, DAY + 100, magic=5),                      # another EA: ignored
        deal(7, 400, 1, 1, DAY + 200, profit=999.0, magic=5),
    ]


def test_closed_trades_follow_position_ids():
    trades = closed_trades(sample_deals(), "XAUUSDm", MAGIC)
    assert [(t.position_id, t.side, t.net, t.exit_reason) for t in trades] == [(100, "SELL", 59.5, "TP"),
                                                                              (200, "BUY", -25.0, "SL")]


def test_performance_summary():
    p = performance(closed_trades(sample_deals(), "XAUUSDm", MAGIC), DAY)
    assert (p.trades, p.wins, p.losses, p.win_rate) == (2, 1, 1, 50.0)
    assert (p.net, p.gross_profit, p.gross_loss, p.profit_factor) == (34.5, 59.5, -25.0, 2.38)
    assert (p.max_drawdown, p.today_trades, p.today_net) == (25.0, 1, -25.0)
    assert p.equity_curve == [(DAY - 3600, 59.5), (DAY + 1200, 34.5)]
    empty = performance([], DAY)
    assert empty.profit_factor is None and empty.win_rate == 0.0


def test_performance_rows_for_dashboards():
    trades = closed_trades(sample_deals(), "XAUUSDm", MAGIC)
    snap = {"symbol_spec": {"digits": 3}, "performance": {"days": 30, "summary": performance(trades, DAY).to_dict(),
                                                          "trades": [t.to_dict() for t in trades]}}
    rows = dict(performance_rows(snap))
    assert rows["Closed trades (30 days)"] == "2 (1 won, 1 lost)" and rows["Profit factor"] == "2.38"
    assert trade_rows(snap)[1][7] == "-25.00"
    assert performance_rows({}) == [("History", "deal history not available yet")]


def test_alert_classification():
    events = [
        {"id": 1, "created_utc": "t", "category": "SETUP", "event": "LOG_EVENT", "message": "SETUP_ID=X | READY SIGNAL SELL"},
        {"id": 2, "created_utc": "t", "category": "SETUP", "event": "LOG_EVENT", "message": "SETUP_ID=X | sweep"},
        {"id": 3, "created_utc": "t", "category": "LIFECYCLE", "event": "ORDER_ACCEPTED", "message": "m"},
        {"id": 4, "created_utc": "t", "category": "CONNECTION", "event": "DISCONNECTED", "message": "m"},
        {"id": 5, "created_utc": "t", "category": "DATA", "event": "NEW_CLOSED_BAR", "message": "m"},
    ]
    got = [(a["id"], a["severity"], a["title"]) for a in alerts_from_events(events)]
    assert got == [(1, "ACTION", "READY setup"), (3, "SUCCESS", "Order accepted"), (4, "CRITICAL", "MT5 disconnected")]


def test_alerts_and_chart_api():
    repo = Repository(":memory:")
    client = TestClient(create_app(repo))
    assert client.get("/api/chart").status_code == 503
    repo.add_event("DATA", "NEW_CLOSED_BAR", "bar")
    first = repo.add_event("CONNECTION", "DISCONNECTED", "lost")
    second = repo.add_event("EXECUTION", "APPROVAL_REQUESTED", "approve me")
    assert [a["id"] for a in client.get("/api/alerts").json()] == [first, second]
    assert [a["id"] for a in client.get(f"/api/alerts?after_id={first}").json()] == [second]
    repo.save_chart(7, {"M5": [[i, 1, 2, 0, 1] for i in range(200)]})
    body = client.get("/api/chart?tf=m5&bars=50").json()
    assert body["timeframe"] == "M5" and body["snapshot_id"] == 7 and len(body["candles"]) == 50
    assert body["candles"][-1][0] == 199
    assert client.get("/api/chart?tf=D1").status_code == 404


def test_engine_publishes_chart_performance_and_guard_events(tmp_path):
    end = ts(2026, 11, 25, 12, 30)
    prov = SyntheticProvider(end_time=end, paper_trading=True)
    repo = Repository(":memory:")
    eng = Engine(M36Parameters(), prov, repo, data_dir=tmp_path)
    snap = eng.cycle(utc_now=end + 59)
    chart = repo.latest_chart()["timeframes"]
    assert set(chart) == {"M1", "M5", "M15", "M30", "H1", "H4"} and len(chart["M5"]) == 300
    assert chart["M1"][-1][0] == end  # forming bar last
    assert snap["performance"]["summary"]["trades"] == 0
    # a losing closed trade today of 400 > 3% of 10,000 -> daily guard blocks, and an alert is logged
    t = end - 600
    prov.paper.deal_list += [deal(1, 9, 0, 1, t), deal(2, 9, 1, 0, t + 60, profit=-400.0)]
    eng._history_read_at = -10**9
    snap = eng.cycle(utc_now=end + 60)
    assert snap["daily_guard"]["reason"] == "DAILY LOSS LIMIT REACHED"
    assert snap["performance"]["summary"]["net"] == -400.0
    b = snap["performance"]["breakdown"]  # no order of ours for position 9: source unknown, R not guessed
    assert b["side"]["SELL"]["net"] == -400.0 and list(b["source"]) == ["Unknown"] and b["overall"]["average_r"] is None
    assert snap["performance"]["trades"][0]["source"] is None
    assert [e["event"] for e in repo.events(category="RISK")] == ["DAILY_GUARD_BLOCKED"]


def test_chart_overlays_from_snapshot():
    snap = {
        "liquidity": {"levels": [{"name": "PDH", "price": 101.0, "side": "HIGH"}]},
        "parameters": {"values": {"magic_number": MAGIC}},
        "strategy": {
            "candidates": [{"timeframe": "M5", "active": True, "direction": "SELL", "phase": "P", "fvg_time": 50,
                            "fvg_upper": 98.5, "fvg_lower": 98.0,
                            "risk": {"valid": True, "entry": 97.9, "stop_loss": 101.78, "take_profit": 89.0}},
                           {"timeframe": "M15", "active": True, "direction": "BUY", "phase": "P", "fvg_time": 0}],
            "sweeps": [{"timeframe": "M5", "candle_time": 40, "candle_high": 101.5, "candle_low": 99.8,
                        "direction": "BEARISH", "level_name": "PDH", "active": True},
                       {"timeframe": "M1", "candle_time": 41, "candle_high": 1, "candle_low": 0,
                        "direction": "BULLISH", "level_name": "X", "active": True}],
        },
        "exposure": {"positions": [{"ticket": 5, "magic": MAGIC, "is_buy": False, "volume": 0.12,
                                    "price_open": 97.9, "sl": 101.78, "tp": 89.0},
                                   {"ticket": 6, "magic": 0, "is_buy": True, "volume": 1, "price_open": 1}]},
    }
    ov = overlays(snap, "M5")
    assert ov["fvg"] == {"upper": 98.5, "lower": 98.0, "from_time": 50, "label": "SELL FVG (P)"}
    assert ov["sweeps"] == [{"time": 40, "price": 101.5, "direction": "BEARISH", "level": "PDH", "active": True}]
    assert [(x["kind"], x["price"]) for x in ov["lines"]] == [("ENTRY", 97.9), ("SL", 101.78), ("TP", 89.0),
                                                              ("POSITION", 97.9), ("SL", 101.78), ("TP", 89.0)]
    lo, hi = visible_range([[0, 98, 99, 97, 98.5]], ov)
    assert lo < 89.0 and hi > 101.78  # trade lines always visible
    assert overlays(snap, "M15")["fvg"] is None and overlays({}, "M5")["lines"] == []


def test_reentry_setting():
    assert AppSettings.from_env({}).allow_setup_reentry is False
    assert AppSettings.from_env({"XLS_ALLOW_SETUP_REENTRY": "true"}).allow_setup_reentry is True
