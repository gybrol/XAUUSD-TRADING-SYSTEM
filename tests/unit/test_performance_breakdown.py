"""Phase 10: long/short, timeframe and liquidity-source statistics (brief part 16)."""

from _trading import Market
from test_backtesting import MAGIC, setup_bars, traded  # noqa: F401  (pytest fixtures)
from test_execution import AUTO
from test_phase5 import DAY, deal

from xauusd_bot.audit.performance import breakdown, closed_trades, source_group, trade_context
from xauusd_bot.backtesting.report import markdown, summarize
from xauusd_bot.dashboard.client import BREAKDOWN_COLUMNS, breakdown_rows, trade_rows
from xauusd_bot.execution.modes import TradingMode



def test_source_group_from_setup_id():
    assert source_group("SETUP_PDH_PERIOD_M5_1") == "Previous day"
    assert source_group("SETUP_PDL_PERIOD_M15_1") == "Previous day"
    assert source_group("SETUP_ASIAN HIGH_PERIOD_M30_1") == "Asian session"
    assert source_group("SETUP_H1 SWING LOW_PERIOD_M5_1") == "H1 swing"
    assert source_group("SETUP_M15 SWING HIGH_PERIOD_M5_1") == "M15 swing"
    assert source_group("SOMETHING_ELSE") == "Unknown"


def orders():
    return [
        {"order_ticket": 100, "setup_id": "SETUP_PDH_PERIOD_M5_1", "timeframe": "M5", "status": "ACCEPTED",
         "request": {"planned_risk_money": 20.0, "planned_reward_risk": 3.0}},
        {"order_ticket": 200, "setup_id": "SETUP_ASIAN LOW_PERIOD_M15_2", "timeframe": "M15", "status": "ACCEPTED",
         "request": {}},  # an order stored before planned risk was recorded
        {"order_ticket": None, "setup_id": "SETUP_PDL_PERIOD_M5_3", "timeframe": "M5", "status": "ACCEPTED",
         "request": {}},
    ]


def trades():
    return closed_trades([
        deal(1, 100, 0, 1, DAY, commission=-0.5),
        deal(2, 100, 1, 0, DAY + 600, profit=60.5, magic=0, reason=5),   # SELL, +60 net, TP
        deal(3, 200, 0, 0, DAY + 900),
        deal(4, 200, 1, 1, DAY + 1200, profit=-25.0, reason=4),          # BUY, -25 net, SL
        deal(5, 300, 0, 0, DAY + 1300),
        deal(6, 300, 1, 1, DAY + 1400, profit=10.0, reason=4),           # BUY, no matching order
    ], "XAUUSDm", MAGIC)


def test_trade_context_maps_positions_to_setups():
    ctx = trade_context(orders())
    assert set(ctx) == {100, 200}
    assert ctx[100] == {"setup_id": "SETUP_PDH_PERIOD_M5_1", "timeframe": "M5", "source": "Previous day",
                        "risk_money": 20.0, "planned_reward_risk": 3.0}
    assert ctx[200]["risk_money"] is None and ctx[200]["source"] == "Asian session"


def test_breakdown_by_side_timeframe_and_source():
    b = breakdown(trades(), trade_context(orders()))
    o = b["overall"]
    assert (o["trades"], o["wins"], o["win_rate"], o["net"], o["profit_factor"]) == (3, 2, 66.7, 45.0, 2.8)
    # R only where planned risk is known: never guessed
    assert (o["average_r"], o["r_known"], o["average_planned_rr"]) == (3.0, 1, 3.0)
    assert set(b["side"]) == {"BUY", "SELL"}
    assert (b["side"]["BUY"]["trades"], b["side"]["BUY"]["net"], b["side"]["BUY"]["average_r"]) == (2, -15.0, None)
    assert b["side"]["SELL"]["profit_factor"] is None  # no losing trade: undefined, not infinite
    # timeframe: from the order, else from the order comment
    assert {k: v["trades"] for k, v in b["timeframe"].items()} == {"M15": 1, "M5": 2}
    assert {k: v["trades"] for k, v in b["source"].items()} == {"Asian session": 1, "Previous day": 1,
                                                                "Unknown": 1}


def test_breakdown_of_no_trades():
    b = breakdown([], {})
    assert b["overall"]["trades"] == 0 and b["overall"]["average_r"] is None and b["side"] == {}


def test_breakdown_rows_for_dashboards():
    rows = breakdown_rows(breakdown(trades(), trade_context(orders())))
    assert all(len(r) == len(BREAKDOWN_COLUMNS) for r in rows)
    assert rows[0] == ["All", "All trades", 3, "66.7 %", "45.00", "2.80", "+3.00 R (1/3)", "3.00"]
    assert ["Side", "BUY", 2, "50.0 %", "-15.00", "0.40", "-", "-"] in rows
    assert [r[1] for r in rows if r[0] == "Liquidity source"] == ["Asian session", "Previous day", "Unknown"]
    assert breakdown_rows(None) == [] and breakdown_rows({}) == []


def test_trade_rows_show_source():
    t = trades()[0].to_dict() | {"source": "Previous day"}
    assert trade_rows({"performance": {"trades": [t]}})[0][9] == "Previous day"
    assert trade_rows({"performance": {"trades": [trades()[1].to_dict()]}})[0][9] == "-"


def test_executor_records_planned_risk_with_the_order():
    mk = Market(params=AUTO)
    mk.run(mk.executor(TradingMode.FULL_AUTO))
    (o,) = mk.repo.accepted_orders()
    assert o["order_ticket"] == 1001 and o["request"]["planned_risk_money"] == 46.56
    assert round(o["request"]["planned_reward_risk"], 2) == 2.29
    assert o["request"]["comment"] == "XLS M36 M5"  # the request sent to the broker is unchanged


def test_backtest_report_has_the_breakdown(traded):
    s = summarize(traded, MAGIC)
    b = s["breakdown"]
    assert b["overall"]["trades"] == 1 and b["overall"]["r_known"] == 1 and b["overall"]["average_r"] > 2
    assert list(b["side"]) == ["SELL"] and list(b["timeframe"]) == ["M5"]
    assert list(b["source"]) == ["Previous day"]
    assert 2.0 < b["overall"]["average_planned_rr"] < 3.5
    md = markdown(s)
    assert "## Long/short, timeframe and liquidity source" in md and "| Liquidity source | Previous day | 1 |" in md
