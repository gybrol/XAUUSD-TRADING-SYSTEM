"""Market data provider interface.

The engine and strategy depend only on this protocol. Implementations:
  * ``mt5_connector.MT5Provider``  live MetaTrader 5 terminal (Windows only)
  * ``market.synthetic.SyntheticProvider``  generated data for demos and tests
"""

from __future__ import annotations

from typing import Protocol

from ..core.models import (AccountSnapshot, DealInfo, OrderInfo, PositionInfo, SymbolSpec, TerminalSnapshot,
                           TickSnapshot, Timeframe)
from ..execution.orders import OrderRequest, OrderResult
from ..core.series import Series


class MarketDataProvider(Protocol):
    source_name: str  # "MT5" or "SYNTHETIC"
    symbol: str

    def connect(self) -> bool: ...

    def shutdown(self) -> None: ...

    def is_connected(self) -> bool: ...

    def last_error(self) -> str: ...

    def rates(self, tf: Timeframe, count: int) -> Series:
        """Like CopyRates(symbol, tf, 0, count): newest-first, shift 0 = forming bar."""
        ...

    def tick(self) -> TickSnapshot | None: ...

    def symbol_spec(self) -> SymbolSpec | None: ...

    def account(self) -> AccountSnapshot | None: ...

    def terminal(self) -> TerminalSnapshot | None: ...

    # Broker state and maths (Phase 4). ``None`` means "could not be read": callers fail closed.
    def positions(self) -> list[PositionInfo] | None: ...

    def orders(self) -> list[OrderInfo] | None: ...

    def deals_between(self, server_from: int, server_to: int) -> list[DealInfo] | None: ...

    def calc_profit(self, is_sell: bool, volume: float, price_open: float, price_close: float) -> float | None: ...

    def calc_margin(self, is_sell: bool, volume: float, price: float) -> float | None: ...

    def send_market_order(self, request: OrderRequest) -> OrderResult: ...
