"""In-memory paper broker for the synthetic provider and for tests.

It fills a market order at the current bid/ask and keeps the position. It does not move
prices, so it never hits SL or TP: it exists to exercise the pipeline end to end without
a terminal, not to simulate results (that is Phase 6, backtesting).
"""

from __future__ import annotations

from collections.abc import Callable

from ..core.models import (DEAL_ENTRY_IN, DEAL_TYPE_BUY, DEAL_TYPE_SELL, DealInfo, OrderInfo, PositionInfo,
                           TickSnapshot)
from .orders import RETCODE_DONE, OrderRequest, OrderResult

RETCODE_INVALID_VOLUME, RETCODE_NO_MONEY = 10014, 10019


class PaperBroker:
    def __init__(self, symbol: str, tick: Callable[[], TickSnapshot | None], contract_size: float = 100.0,
                 leverage: int = 100, balance: float = 10_000.0, volume_min: float = 0.01):
        self.symbol = symbol
        self._tick = tick
        self.contract_size = contract_size
        self.leverage = leverage
        self.balance = balance
        self.volume_min = volume_min
        self.position_list: list[PositionInfo] = []
        self.order_list: list[OrderInfo] = []
        self.deal_list: list[DealInfo] = []
        self.sent: list[OrderRequest] = []
        self.next_ticket = 1000
        self.fail_with: int | None = None  # tests: force a broker rejection retcode

    def positions(self) -> list[PositionInfo] | None:
        return list(self.position_list)

    def orders(self) -> list[OrderInfo] | None:
        return list(self.order_list)

    def deals_between(self, server_from: int, server_to: int) -> list[DealInfo] | None:
        return [d for d in self.deal_list if server_from <= d.time <= server_to]

    def calc_profit(self, is_sell: bool, volume: float, price_open: float, price_close: float) -> float | None:
        direction = -1.0 if is_sell else 1.0
        return round((price_close - price_open) * direction * volume * self.contract_size, 2)

    def calc_margin(self, is_sell: bool, volume: float, price: float) -> float | None:
        return round(volume * self.contract_size * price / self.leverage, 2)

    def send_market_order(self, request: OrderRequest) -> OrderResult:
        self.sent.append(request)
        if self.fail_with is not None:
            return OrderResult(retcode=self.fail_with, comment="paper broker forced rejection")
        if request.volume < self.volume_min:
            return OrderResult(retcode=RETCODE_INVALID_VOLUME, comment="Invalid volume")
        tick = self._tick()
        if tick is None:
            return OrderResult(retcode=0, comment="no tick")
        price = tick.bid if request.is_sell else tick.ask
        self.next_ticket += 1
        ticket = self.next_ticket
        self.position_list.append(PositionInfo(ticket, request.symbol, request.magic, not request.is_sell,
                                               request.volume, price, request.stop_loss, request.take_profit,
                                               0.0, 0.0, request.comment, tick.time))
        self.deal_list.append(DealInfo(ticket, request.symbol, request.magic,
                                       DEAL_TYPE_SELL if request.is_sell else DEAL_TYPE_BUY, DEAL_ENTRY_IN,
                                       volume=request.volume, price=price, time=tick.time, order=ticket,
                                       comment=request.comment, position_id=ticket, reason=3))
        return OrderResult(retcode=RETCODE_DONE, deal=ticket, order=ticket, price=price, volume=request.volume,
                           comment="Request executed (paper)")
