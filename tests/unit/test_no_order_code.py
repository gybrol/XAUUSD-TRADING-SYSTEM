"""S1 (Phase 4): order code is contained in one module and limited to what M36.1 does.

* Order functions may appear only in ``mt5_connector/order_execution.py``.
* That module calls ``order_send`` exactly once and only with TRADE_ACTION_DEAL (a market
  BUY or SELL with SL/TP). Nothing anywhere modifies, closes or cancels positions or orders,
  because M36.1 has no trade management.
"""

import re
from pathlib import Path

import xauusd_bot

PACKAGE = Path(xauusd_bot.__file__).parent
ORDER_MODULE = Path("mt5_connector/order_execution.py")
FORBIDDEN = re.compile(r"order_send|order_check|TRADE_ACTION_|positions?_close|CTrade|\.Buy\(|\.Sell\(")
NEVER = re.compile(r"TRADE_ACTION_(SLTP|MODIFY|REMOVE|CLOSE_BY|PENDING)|positions?_close|mt5\.ORDER_TYPE_CLOSE_BY|"
                   r"order_modify|PositionClose|PositionModify|OrderDelete")


def _lines():
    for path in PACKAGE.rglob("*.py"):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            yield path.relative_to(PACKAGE), n, line


def test_order_functions_only_in_the_order_module():
    hits = [f"{p}:{n}: {line.strip()}" for p, n, line in _lines() if FORBIDDEN.search(line) and p != ORDER_MODULE]
    assert hits == [], "Order-related code outside the order module:\n" + "\n".join(hits)


def test_no_modify_close_or_cancel_anywhere():
    hits = [f"{p}:{n}: {line.strip()}" for p, n, line in _lines() if NEVER.search(line)]
    assert hits == []


def test_order_module_sends_one_market_deal_type_only():
    text = (PACKAGE / ORDER_MODULE).read_text(encoding="utf-8")
    assert len(re.findall(r"\.order_send\(", text)) == 1
    assert set(re.findall(r"TRADE_ACTION_\w+", text)) == {"TRADE_ACTION_DEAL"}


def test_order_module_refuses_non_demo_account():
    from types import SimpleNamespace

    from xauusd_bot.execution.orders import OrderRequest
    from xauusd_bot.mt5_connector.order_execution import send_market_order

    class FakeMT5:
        TRADE_ACTION_DEAL, ORDER_TYPE_BUY, ORDER_TYPE_SELL, ORDER_TIME_GTC = 1, 0, 1, 0

        def __init__(self, trade_mode):
            self.trade_mode, self.sent = trade_mode, []

        def account_info(self):
            return SimpleNamespace(trade_mode=self.trade_mode)

        def symbol_info_tick(self, symbol):
            return SimpleNamespace(bid=2650.0, ask=2650.2)

        def order_send(self, request):
            self.sent.append(request)
            return SimpleNamespace(retcode=10009, deal=5, order=6, price=2650.0, volume=0.1, comment="done")

        def last_error(self):
            return (1, "Success")

    req = OrderRequest("XAUUSDm", True, 0.1, 2660.0, 2600.0, 30, 9261109, "XLS M36 M5", 0, "SETUP_X")
    for mode in (2, 1):  # REAL, CONTEST
        fake = FakeMT5(mode)
        result = send_market_order(fake, req)
        assert not result.accepted and fake.sent == [] and "not DEMO" in result.comment
    fake = FakeMT5(0)
    result = send_market_order(fake, req)
    assert result.accepted and len(fake.sent) == 1
    assert fake.sent[0] == {"action": 1, "symbol": "XAUUSDm", "volume": 0.1, "type": 1, "price": 2650.0,
                            "sl": 2660.0, "tp": 2600.0, "deviation": 30, "magic": 9261109, "comment": "XLS M36 M5",
                            "type_time": 0, "type_filling": 0}


def test_default_engine_cannot_send():
    import tempfile

    from xauusd_bot.config.trading_parameters import M36Parameters
    from xauusd_bot.database.repository import Repository
    from xauusd_bot.engine.runner import Engine
    from xauusd_bot.market.synthetic import SyntheticProvider

    snap = Engine(M36Parameters(), SyntheticProvider(), Repository(":memory:"),
                  data_dir=Path(tempfile.mkdtemp())).cycle()
    t = snap["trading"]
    assert t["mode"] == "SIGNAL_ONLY" and t["enable_auto_trading"] is False and t["can_send"] is False
    assert "Mode SIGNAL_ONLY: signals only, orders are never sent" in t["blockers"]
