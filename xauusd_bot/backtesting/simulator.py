"""Simulated broker for backtests.

Fills and exits use M1 bars, which MT5 stores as BID prices:
  * a BUY opens at the ask (bid + spread) and closes at the bid;
  * a SELL opens at the bid and closes at the ask (bid + spread).
Stop loss and take profit are checked on every closed M1 bar after the fill:
  * BUY:  SL if low <= SL, TP if high >= TP;
  * SELL: SL if high + spread >= SL, TP if low + spread <= TP.
If the bar opens beyond the level (a gap), the exit is at the bar's open. If SL and TP are
both inside one M1 bar, the order inside the bar is unknown: the SL is assumed (the
pessimistic choice) and the trade is counted as *ambiguous* in the report.

Profit uses the contract size (100 oz for XAUUSDm) in the profit currency, which equals the
account currency for a USD account. Commission is charged per lot per side; swap is not
modelled (M36.1 trades are intraday, but overnight holds are possible: see the report).
"""

from __future__ import annotations

from dataclasses import dataclass

from ..core.models import (DEAL_ENTRY_IN, DEAL_ENTRY_OUT, DEAL_TYPE_BUY, DEAL_TYPE_SELL, AccountSnapshot, Candle,
                           DealInfo, OrderInfo, PositionInfo, SymbolSpec, TerminalSnapshot, TickSnapshot)
from ..execution.orders import RETCODE_DONE, OrderRequest, OrderResult

DEAL_REASON_EXPERT, DEAL_REASON_SL, DEAL_REASON_TP = 3, 4, 5
RETCODE_NO_MONEY, RETCODE_INVALID_STOPS = 10019, 10016


@dataclass(slots=True)
class SimPosition:
    ticket: int
    is_buy: bool
    volume: float
    price_open: float
    sl: float
    tp: float
    time: int
    magic: int
    comment: str
    risk_money: float  # loss at SL when opened, for R multiples


class SimBroker:
    def __init__(self, symbol: str, spec: SymbolSpec, balance: float = 10_000.0, leverage: int = 200,
                 commission_per_lot: float = 0.0, slippage_points: int = 0):
        self.symbol = symbol
        self.spec = spec
        self.balance = balance
        self.leverage = leverage
        self.commission_per_lot = commission_per_lot
        self.slippage = slippage_points * spec.point
        self.tick_now: TickSnapshot | None = None
        self.open: list[SimPosition] = []
        self.deals: list[DealInfo] = []
        self.next_ticket = 1
        self.ambiguous_exits = 0
        self.closed_info: dict[int, dict] = {}  # ticket -> details for the report

    # Broker maths -------------------------------------------------------
    def calc_profit(self, is_sell: bool, volume: float, price_open: float, price_close: float) -> float | None:
        direction = -1.0 if is_sell else 1.0
        return round((price_close - price_open) * direction * volume * self.spec.trade_contract_size, 2)

    def calc_margin(self, is_sell: bool, volume: float, price: float) -> float | None:
        return round(volume * self.spec.trade_contract_size * price / self.leverage, 2)

    # State ------------------------------------------------------------
    def floating(self) -> float:
        t = self.tick_now
        if t is None:
            return 0.0
        return sum(self.calc_profit(not p.is_buy, p.volume, p.price_open, t.bid if p.is_buy else t.ask)
                   for p in self.open)

    def margin_used(self) -> float:
        return sum(self.calc_margin(not p.is_buy, p.volume, p.price_open) for p in self.open)

    def account(self) -> AccountSnapshot:
        equity = self.balance + self.floating()
        margin = self.margin_used()
        return AccountSnapshot(0, "BACKTEST", "BACKTEST", "Backtest", "USD", self.leverage, round(self.balance, 2),
                               round(equity, 2), round(margin, 2), round(equity - margin, 2),
                               round(equity - self.balance, 2), 0, "DEMO", True, True)

    def terminal(self) -> TerminalSnapshot:
        return TerminalSnapshot(True, True, "BACKTEST", "Simulated broker", 0, "")

    def positions(self) -> list[PositionInfo]:
        out = []
        for p in self.open:
            close = (self.tick_now.bid if p.is_buy else self.tick_now.ask) if self.tick_now else p.price_open
            out.append(PositionInfo(p.ticket, self.symbol, p.magic, p.is_buy, p.volume, p.price_open, p.sl, p.tp,
                                    self.calc_profit(not p.is_buy, p.volume, p.price_open, close), 0.0, p.comment,
                                    p.time))
        return out

    def orders(self) -> list[OrderInfo]:
        return []

    def deals_between(self, server_from: int, server_to: int) -> list[DealInfo]:
        return [d for d in self.deals if server_from <= d.time <= server_to]

    # Orders -----------------------------------------------------------
    def send_market_order(self, request: OrderRequest) -> OrderResult:
        t = self.tick_now
        if t is None:
            return OrderResult(0, comment="no tick")
        price = (t.bid - self.slippage) if request.is_sell else (t.ask + self.slippage)
        price = round(price, self.spec.digits)
        if request.is_sell and not (request.stop_loss > price > request.take_profit) or \
                not request.is_sell and not (request.stop_loss < price < request.take_profit):
            return OrderResult(RETCODE_INVALID_STOPS, comment="Invalid stops (price moved through SL/TP)")
        margin = self.calc_margin(request.is_sell, request.volume, price)
        if margin > self.account().margin_free:
            return OrderResult(RETCODE_NO_MONEY, comment="No money")
        ticket = self.next_ticket
        self.next_ticket += 1
        risk = abs(self.calc_profit(request.is_sell, request.volume, price, request.stop_loss))
        self.open.append(SimPosition(ticket, not request.is_sell, request.volume, price, request.stop_loss,
                                     request.take_profit, t.time, request.magic, request.comment, risk))
        commission = -round(self.commission_per_lot * request.volume, 2)
        self.balance += commission
        self.deals.append(DealInfo(ticket, self.symbol, request.magic, DEAL_TYPE_SELL if request.is_sell
                                   else DEAL_TYPE_BUY, DEAL_ENTRY_IN, 0.0, 0.0, commission, 0.0, request.volume, price,
                                   t.time, ticket, request.comment, ticket, DEAL_REASON_EXPERT))
        self.closed_info[ticket] = {"setup_id": request.setup_id, "risk_money": risk, "entry": price,
                                    "sl": request.stop_loss, "tp": request.take_profit}
        return OrderResult(RETCODE_DONE, deal=ticket, order=ticket, price=price, volume=request.volume,
                           comment="Request executed (simulated)")

    def process_bar(self, bar: Candle, spread_price: float) -> None:
        """Check SL/TP of open positions against one closed M1 bar (prices are bid)."""
        still = []
        for p in self.open:
            if p.time > bar.time:  # opened after this bar started: never true for M1 steps, kept as a guard
                still.append(p)
                continue
            if p.is_buy:
                sl_hit, tp_hit = bar.low <= p.sl, bar.high >= p.tp
                gap_sl, gap_tp = bar.open <= p.sl, bar.open >= p.tp
                o = bar.open
            else:
                sl_hit, tp_hit = bar.high + spread_price >= p.sl, bar.low + spread_price <= p.tp
                gap_sl, gap_tp = bar.open + spread_price >= p.sl, bar.open + spread_price <= p.tp
                o = bar.open + spread_price
            if not (sl_hit or tp_hit):
                still.append(p)
                continue
            if gap_sl or gap_tp:
                price, reason = o, DEAL_REASON_SL if gap_sl else DEAL_REASON_TP
            elif sl_hit:
                price, reason = p.sl, DEAL_REASON_SL
                if tp_hit:
                    self.ambiguous_exits += 1
                    self.closed_info[p.ticket]["ambiguous"] = True
            else:
                price, reason = p.tp, DEAL_REASON_TP
            self._close(p, price, bar.time + 59, reason)
        self.open = still

    def _close(self, p: SimPosition, price: float, time: int, reason: int) -> None:
        profit = self.calc_profit(not p.is_buy, p.volume, p.price_open, price)
        commission = -round(self.commission_per_lot * p.volume, 2)
        self.balance += profit + commission
        self.deals.append(DealInfo(p.ticket + 1_000_000, self.symbol, p.magic,
                                   DEAL_TYPE_SELL if p.is_buy else DEAL_TYPE_BUY, DEAL_ENTRY_OUT, profit, 0.0,
                                   commission, 0.0, p.volume, price, time, p.ticket, p.comment, p.ticket, reason))

    def close_all(self, time: int) -> None:
        """End of test: close what is still open at the last price (reason EXPERT)."""
        t = self.tick_now
        for p in self.open:
            self._close(p, (t.bid if p.is_buy else t.ask) if t else p.price_open, time, DEAL_REASON_EXPERT)
            self.closed_info[p.ticket]["closed_at_end"] = True
        self.open = []
