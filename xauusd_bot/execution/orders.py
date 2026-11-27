"""Order request and result types shared by the MT5 and paper brokers.

Only one kind of order exists, as in M36.1: a market BUY or SELL with stop loss and
take profit attached (the EA's Buy / Sell calls, lines 1987-1995). Nothing here
modifies, closes or cancels anything.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

# MT5 constants (same values in MQL5 and the MetaTrader5 Python package)
SYMBOL_FILLING_FOK, SYMBOL_FILLING_IOC = 1, 2
ORDER_FILLING_FOK, ORDER_FILLING_IOC, ORDER_FILLING_RETURN = 0, 1, 2
FILLING_NAMES = {0: "FOK", 1: "IOC", 2: "RETURN"}

RETCODE_PLACED, RETCODE_DONE, RETCODE_DONE_PARTIAL = 10008, 10009, 10010
ACCEPTED_RETCODES = (RETCODE_DONE, RETCODE_PLACED, RETCODE_DONE_PARTIAL)  # lines 1998-2000


def filling_by_symbol(symbol_filling_mode: int) -> int:
    """SetTypeFillingBySymbol (MQL5 trade class): FOK if allowed, else IOC.

    When the symbol allows neither, the MQL5 class keeps its default; this port uses RETURN, the
    only remaining policy (documented difference, it does not affect the strategy).
    """
    if symbol_filling_mode & SYMBOL_FILLING_FOK:
        return ORDER_FILLING_FOK
    if symbol_filling_mode & SYMBOL_FILLING_IOC:
        return ORDER_FILLING_IOC
    return ORDER_FILLING_RETURN


@dataclass(frozen=True, slots=True)
class OrderRequest:
    symbol: str
    is_sell: bool
    volume: float
    stop_loss: float
    take_profit: float
    deviation_points: int
    magic: int
    comment: str
    filling: int
    setup_id: str = ""

    def to_dict(self) -> dict:
        return asdict(self) | {"side": "SELL" if self.is_sell else "BUY",
                               "filling_text": FILLING_NAMES.get(self.filling, str(self.filling))}


@dataclass(frozen=True, slots=True)
class OrderResult:
    retcode: int
    deal: int = 0
    order: int = 0
    price: float = 0.0
    volume: float = 0.0
    comment: str = ""

    @property
    def accepted(self) -> bool:
        return self.retcode in ACCEPTED_RETCODES

    def to_dict(self) -> dict:
        return asdict(self) | {"accepted": self.accepted}
