"""Live MetaTrader 5 provider: market data, broker state and broker maths.

Order sending is delegated to ``order_execution.py``, the only module allowed to do it.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from ..config.settings import AppSettings
from ..core.models import (AccountSnapshot, Candle, DealInfo, OrderInfo, PositionInfo, SymbolSpec,
                           TerminalSnapshot, TickSnapshot, Timeframe)
from ..execution.orders import OrderRequest, OrderResult
from ..core.series import Series
from .connection import MT5Connection
from .order_execution import send_market_order

ACCOUNT_TRADE_MODE = {0: "DEMO", 1: "CONTEST", 2: "REAL"}
SYMBOL_TRADE_MODE = {0: "DISABLED", 1: "LONG ONLY", 2: "SHORT ONLY", 3: "CLOSE ONLY", 4: "FULL"}


def _tf_constant(mt5: Any, tf: Timeframe) -> int:
    return {
        Timeframe.M1: mt5.TIMEFRAME_M1,
        Timeframe.M5: mt5.TIMEFRAME_M5,
        Timeframe.M15: mt5.TIMEFRAME_M15,
        Timeframe.M30: mt5.TIMEFRAME_M30,
        Timeframe.H1: mt5.TIMEFRAME_H1,
        Timeframe.H4: mt5.TIMEFRAME_H4,
        Timeframe.D1: mt5.TIMEFRAME_D1,
        Timeframe.W1: mt5.TIMEFRAME_W1,
        Timeframe.MN1: mt5.TIMEFRAME_MN1,
    }[tf]


def rates_to_series(raw: Any) -> Series:
    """Convert MT5's oldest-first numpy record array into a Series."""
    if raw is None:
        return Series(())
    bars = [
        Candle(
            time=int(r["time"]),
            open=float(r["open"]),
            high=float(r["high"]),
            low=float(r["low"]),
            close=float(r["close"]),
            tick_volume=int(r["tick_volume"]),
            spread=int(r["spread"]),
            real_volume=int(r["real_volume"]),
        )
        for r in raw
    ]
    return Series(bars)


class MT5Provider:
    source_name = "MT5"

    def __init__(self, settings: AppSettings, symbol: str, mt5_module: Any | None = None):
        self.conn = MT5Connection(settings, mt5_module)
        self.symbol = symbol
        self._symbol_selected = False
        self._error = ""

    @property
    def mt5(self) -> Any:
        return self.conn.mt5

    def connect(self) -> bool:
        if not self.conn.ensure():
            return False
        # M36.1 OnInit line 277: SymbolSelect(symbol, true), fail if unavailable.
        if not self.mt5.symbol_select(self.symbol, True):
            self._error = (
                f"cannot select symbol {self.symbol}: {self.mt5.last_error()}. "
                "Set XLS_SYMBOL to your broker's exact gold symbol."
            )
            self._symbol_selected = False
            return False
        self._symbol_selected = True
        self._error = ""
        return True

    def shutdown(self) -> None:
        self.conn.shutdown()

    def is_connected(self) -> bool:
        return self._symbol_selected and self.conn.is_connected()

    def last_error(self) -> str:
        return self._error or self.conn.last_error()

    def rates(self, tf: Timeframe, count: int) -> Series:
        raw = self.mt5.copy_rates_from_pos(self.symbol, _tf_constant(self.mt5, tf), 0, count)
        return rates_to_series(raw)

    def tick(self) -> TickSnapshot | None:
        t = self.mt5.symbol_info_tick(self.symbol)
        if t is None:
            return None
        return TickSnapshot(int(t.time), int(t.time_msc), float(t.bid), float(t.ask), float(getattr(t, "last", 0.0)))

    def symbol_spec(self) -> SymbolSpec | None:
        s = self.mt5.symbol_info(self.symbol)
        if s is None:
            return None
        return SymbolSpec(
            name=s.name,
            digits=int(s.digits),
            point=float(s.point),
            volume_min=float(s.volume_min),
            volume_max=float(s.volume_max),
            volume_step=float(s.volume_step),
            trade_stops_level=int(s.trade_stops_level),
            trade_freeze_level=int(s.trade_freeze_level),
            trade_contract_size=float(s.trade_contract_size),
            trade_tick_value=float(s.trade_tick_value),
            trade_tick_size=float(s.trade_tick_size),
            trade_mode=int(s.trade_mode),
            trade_mode_text=SYMBOL_TRADE_MODE.get(int(s.trade_mode), str(s.trade_mode)),
            filling_mode=int(s.filling_mode),
            currency_profit=str(s.currency_profit),
            currency_margin=str(s.currency_margin),
            description=str(getattr(s, "description", "")),
        )

    def account(self) -> AccountSnapshot | None:
        a = self.mt5.account_info()
        if a is None:
            return None
        return AccountSnapshot(
            login=int(a.login),
            server=str(a.server),
            company=str(a.company),
            name=str(a.name),
            currency=str(a.currency),
            leverage=int(a.leverage),
            balance=float(a.balance),
            equity=float(a.equity),
            margin=float(a.margin),
            margin_free=float(a.margin_free),
            profit=float(a.profit),
            trade_mode=int(a.trade_mode),
            trade_mode_text=ACCOUNT_TRADE_MODE.get(int(a.trade_mode), str(a.trade_mode)),
            trade_allowed=bool(a.trade_allowed),
            trade_expert=bool(a.trade_expert),
        )

    def terminal(self) -> TerminalSnapshot | None:
        t = self.mt5.terminal_info()
        if t is None:
            return None
        return TerminalSnapshot(
            connected=bool(t.connected),
            trade_allowed=bool(t.trade_allowed),
            company=str(t.company),
            name=str(t.name),
            build=int(t.build),
            path=str(t.path),
        )

    # Broker state (Phase 4) ----------------------------------------------
    def positions(self) -> list[PositionInfo] | None:
        raw = self.mt5.positions_get(symbol=self.symbol)
        if raw is None:
            return None if self._failed() else []
        return [PositionInfo(int(x.ticket), str(x.symbol), int(x.magic), int(x.type) == 0, float(x.volume),
                             float(x.price_open), float(x.sl), float(x.tp), float(x.profit), float(x.swap),
                             str(x.comment), int(x.time)) for x in raw]

    def orders(self) -> list[OrderInfo] | None:
        raw = self.mt5.orders_get(symbol=self.symbol)
        if raw is None:
            return None if self._failed() else []
        return [OrderInfo(int(x.ticket), str(x.symbol), int(x.magic), int(x.type), float(x.volume_current),
                          float(x.price_open), float(x.sl), float(x.tp), str(x.comment), int(x.time_setup))
                for x in raw]

    def deals_between(self, server_from: int, server_to: int) -> list[DealInfo] | None:
        """HistorySelect + deals. Times are server time, passed the same way bar times are read."""
        raw = self.mt5.history_deals_get(datetime.fromtimestamp(server_from, tz=timezone.utc),
                                         datetime.fromtimestamp(server_to, tz=timezone.utc))
        if raw is None:
            return None if self._failed() else []
        return [DealInfo(int(x.ticket), str(x.symbol), int(x.magic), int(x.type), int(x.entry), float(x.profit),
                         float(x.swap), float(x.commission), float(getattr(x, "fee", 0.0)), float(x.volume),
                         float(x.price), int(x.time), int(x.order), str(x.comment),
                         int(getattr(x, "position_id", 0)), int(getattr(x, "reason", 0))) for x in raw]

    def _failed(self) -> bool:
        """MT5 returns None both for errors and, on some builds, for 'nothing found' (error code 1)."""
        err = self.mt5.last_error()
        return not (isinstance(err, tuple) and err and err[0] == 1)

    def calc_profit(self, is_sell: bool, volume: float, price_open: float, price_close: float) -> float | None:
        kind = self.mt5.ORDER_TYPE_SELL if is_sell else self.mt5.ORDER_TYPE_BUY
        v = self.mt5.order_calc_profit(kind, self.symbol, volume, price_open, price_close)
        return None if v is None else float(v)

    def calc_margin(self, is_sell: bool, volume: float, price: float) -> float | None:
        kind = self.mt5.ORDER_TYPE_SELL if is_sell else self.mt5.ORDER_TYPE_BUY
        v = self.mt5.order_calc_margin(kind, self.symbol, volume, price)
        return None if v is None else float(v)

    def send_market_order(self, request: OrderRequest) -> OrderResult:
        return send_market_order(self.mt5, request)

    def activity_counts(self, days: int = 30) -> dict:
        """Read-only counts used as the baseline for acceptance test I4 (no orders sent).

        Run ``xauusd-bot check`` before and after an engine run: every count must be unchanged.
        """
        from datetime import datetime, timedelta

        now = datetime.now() + timedelta(days=1)
        start = now - timedelta(days=days + 1)
        return {
            "positions_open": self.mt5.positions_total(),
            "orders_pending": self.mt5.orders_total(),
            f"history_deals_last_{days}d": self.mt5.history_deals_total(start, now),
            f"history_orders_last_{days}d": self.mt5.history_orders_total(start, now),
        }
