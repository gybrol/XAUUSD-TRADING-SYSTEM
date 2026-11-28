"""Shared domain models. No MetaTrader5 imports here.

Time convention: every ``int`` timestamp is MT5 *server time* expressed as seconds,
exactly as MT5 returns bar and tick times (server wall-clock encoded as if it were
UTC). Use ``core.clock`` to turn them into calendar fields. This matches M36.1,
which works in server time throughout (TimeCurrent, bar times, D1 boundaries).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, IntEnum


class Timeframe(str, Enum):
    M1 = "M1"
    M5 = "M5"
    M15 = "M15"
    M30 = "M30"
    H1 = "H1"
    H4 = "H4"
    D1 = "D1"
    W1 = "W1"
    MN1 = "MN1"

    @property
    def seconds(self) -> int:
        """Same values as MQL5 PeriodSeconds(); MN1 uses MQL5's fixed 30 days."""
        return _PERIOD_SECONDS[self]


_PERIOD_SECONDS = {
    Timeframe.M1: 60,
    Timeframe.M5: 300,
    Timeframe.M15: 900,
    Timeframe.M30: 1800,
    Timeframe.H1: 3600,
    Timeframe.H4: 14400,
    Timeframe.D1: 86400,
    Timeframe.W1: 604800,
    Timeframe.MN1: 2592000,
}

# M36.1 g_timeframes order (lines 148-152). Order matters for parity.
ALL_TIMEFRAMES: tuple[Timeframe, ...] = tuple(Timeframe)


class LevelSource(IntEnum):
    """ENUM_LEVEL_SOURCE (lines 61-67)."""

    PREVIOUS_DAY = 0
    ASIAN_SESSION = 1
    H1_SWING = 2
    M15_SWING = 3

    @property
    def label(self) -> str:
        # SourceName() lines 2078-2088
        return {0: "PREVIOUS DAY", 1: "ASIAN", 2: "H1 SWING", 3: "M15 SWING"}[int(self)]


@dataclass(frozen=True, slots=True)
class Candle:
    time: int  # bar open time, server time seconds
    open: float
    high: float
    low: float
    close: float
    tick_volume: int = 0
    spread: int = 0
    real_volume: int = 0


@dataclass(frozen=True, slots=True)
class LiquidityLevel:
    """LiquidityLevel struct (lines 69-77). ``valid`` is implicit: only valid levels are stored."""

    name: str
    price: float
    formed: int
    source: LevelSource
    is_high: bool

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "price": self.price,
            "formed": self.formed,
            "source": self.source.label,
            "side": "HIGH" if self.is_high else "LOW",
        }


@dataclass(frozen=True, slots=True)
class SymbolSpec:
    name: str
    digits: int
    point: float
    volume_min: float
    volume_max: float
    volume_step: float
    trade_stops_level: int
    trade_freeze_level: int
    trade_contract_size: float
    trade_tick_value: float
    trade_tick_size: float
    trade_mode: int
    trade_mode_text: str
    filling_mode: int
    currency_profit: str
    currency_margin: str
    description: str = ""

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__slots__}


@dataclass(frozen=True, slots=True)
class TickSnapshot:
    time: int  # server time seconds
    time_msc: int
    bid: float
    ask: float
    last: float = 0.0

    def spread_points(self, point: float) -> int:
        # M36.1 line 1759: (int)MathRound((ask-bid)/point)
        from .mqlmath import mql_round

        return mql_round((self.ask - self.bid) / point) if point > 0 else 0

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__slots__}


@dataclass(frozen=True, slots=True)
class AccountSnapshot:
    login: int
    server: str
    company: str
    name: str
    currency: str
    leverage: int
    balance: float
    equity: float
    margin: float
    margin_free: float
    profit: float
    trade_mode: int
    trade_mode_text: str  # DEMO / CONTEST / REAL
    trade_allowed: bool
    trade_expert: bool

    @property
    def is_demo(self) -> bool:
        return self.trade_mode_text == "DEMO"

    def to_dict(self) -> dict:
        d = {k: getattr(self, k) for k in self.__slots__}
        d["is_demo"] = self.is_demo
        return d


@dataclass(frozen=True, slots=True)
class TerminalSnapshot:
    connected: bool
    trade_allowed: bool
    company: str
    name: str
    build: int
    path: str

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__slots__}


@dataclass(slots=True)
class TimeframeStatus:
    """Per-TF scanner state, as in ScanOneTimeframe (lines 394-427) plus validation."""

    timeframe: Timeframe
    ready: bool = False
    bars_available: int = 0
    status: str = "WAITING FOR DATA"
    last_closed_bar: int = 0
    last_closed_close: float = 0.0
    forming_bar: int = 0
    validation_issues: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "timeframe": self.timeframe.value,
            "ready": self.ready,
            "bars_available": self.bars_available,
            "status": self.status,
            "last_closed_bar": self.last_closed_bar,
            "last_closed_close": self.last_closed_close,
            "forming_bar": self.forming_bar,
            "validation_issues": list(self.validation_issues),
        }


# --- Trading state (Phase 4) -------------------------------------------------
# MT5 enum values, identical in MQL5 and the MetaTrader5 Python package.
ORDER_TYPE_NAMES = {
    0: "ORDER_TYPE_BUY", 1: "ORDER_TYPE_SELL", 2: "ORDER_TYPE_BUY_LIMIT", 3: "ORDER_TYPE_SELL_LIMIT",
    4: "ORDER_TYPE_BUY_STOP", 5: "ORDER_TYPE_SELL_STOP", 6: "ORDER_TYPE_BUY_STOP_LIMIT",
    7: "ORDER_TYPE_SELL_STOP_LIMIT", 8: "ORDER_TYPE_CLOSE_BY",
}
BUY_ORDER_TYPES = (0, 2, 4, 6)
SELL_ORDER_TYPES = (1, 3, 5, 7)
DEAL_TYPE_BUY, DEAL_TYPE_SELL = 0, 1
DEAL_ENTRY_IN, DEAL_ENTRY_OUT, DEAL_ENTRY_INOUT, DEAL_ENTRY_OUT_BY = 0, 1, 2, 3


@dataclass(frozen=True, slots=True)
class PositionInfo:
    ticket: int
    symbol: str
    magic: int
    is_buy: bool
    volume: float
    price_open: float
    sl: float = 0.0
    tp: float = 0.0
    profit: float = 0.0
    swap: float = 0.0
    comment: str = ""
    time: int = 0

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__slots__}


@dataclass(frozen=True, slots=True)
class OrderInfo:
    """A pending order (MT5 ``orders_get``)."""

    ticket: int
    symbol: str
    magic: int
    type: int
    volume: float = 0.0
    price_open: float = 0.0
    sl: float = 0.0
    tp: float = 0.0
    comment: str = ""
    time_setup: int = 0

    @property
    def type_text(self) -> str:
        return ORDER_TYPE_NAMES.get(self.type, f"ORDER_TYPE_{self.type}")

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__slots__} | {"type_text": self.type_text}


@dataclass(frozen=True, slots=True)
class DealInfo:
    ticket: int
    symbol: str
    magic: int
    type: int
    entry: int
    profit: float = 0.0
    swap: float = 0.0
    commission: float = 0.0
    fee: float = 0.0
    volume: float = 0.0
    price: float = 0.0
    time: int = 0
    order: int = 0
    comment: str = ""
    position_id: int = 0
    reason: int = 0  # DEAL_REASON_*: 0 client, 1 mobile, 2 web, 3 expert, 4 SL, 5 TP, 6 stop out

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__slots__}


DEAL_REASON_NAMES = {0: "CLIENT", 1: "MOBILE", 2: "WEB", 3: "EXPERT", 4: "SL", 5: "TP", 6: "STOP OUT",
                     7: "ROLLOVER", 8: "VMARGIN", 9: "SPLIT"}
