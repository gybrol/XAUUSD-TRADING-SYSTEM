"""The only module that can send an order to MetaTrader 5.

It sends one kind of order, as M36.1 does: a market BUY or SELL with SL and TP attached
(CTrade.Buy/Sell with price 0, which uses the current ask/bid). It never modifies, closes
or cancels anything. ``tests/unit/test_no_order_code.py`` fails if order functions
appear in any other module.

Defence in depth: the account mode is read again here, immediately before sending, and
anything other than a DEMO account is refused regardless of configuration.
"""

from __future__ import annotations

from typing import Any

from ..execution.orders import OrderRequest, OrderResult

ACCOUNT_TRADE_MODE_DEMO = 0


def build_request(mt5: Any, req: OrderRequest, bid: float, ask: float) -> dict:
    return {
        "action": mt5.TRADE_ACTION_DEAL,
        "symbol": req.symbol,
        "volume": float(req.volume),
        "type": mt5.ORDER_TYPE_SELL if req.is_sell else mt5.ORDER_TYPE_BUY,
        "price": bid if req.is_sell else ask,
        "sl": float(req.stop_loss),
        "tp": float(req.take_profit),
        "deviation": int(req.deviation_points),
        "magic": int(req.magic),
        "comment": req.comment,
        "type_time": mt5.ORDER_TIME_GTC,
        "type_filling": int(req.filling),
    }


def send_market_order(mt5: Any, req: OrderRequest) -> OrderResult:
    account = mt5.account_info()
    if account is None or int(account.trade_mode) != ACCOUNT_TRADE_MODE_DEMO:
        return OrderResult(retcode=0, comment="REFUSED BEFORE SENDING: account is not DEMO")
    tick = mt5.symbol_info_tick(req.symbol)
    if tick is None:
        return OrderResult(retcode=0, comment=f"REFUSED BEFORE SENDING: no tick ({mt5.last_error()})")
    result = mt5.order_send(build_request(mt5, req, float(tick.bid), float(tick.ask)))
    if result is None:
        return OrderResult(retcode=0, comment=f"order_send returned None: {mt5.last_error()}")
    return OrderResult(retcode=int(result.retcode), deal=int(result.deal), order=int(result.order),
                       price=float(result.price), volume=float(result.volume), comment=str(result.comment))
