"""Symbol exposure classification: port of M36.1 lines 1439-1491 and 1566-1704.

Ownership is decided by the magic number, exactly as the EA:
  * magic == InpMagicNumber  -> this bot ("ours")
  * magic == 0               -> manual (placed by hand in the terminal)
  * any other magic          -> another EA

Only positions and pending orders on the bot's own symbol are considered. The EA walks
positions and orders from the highest index down; the lists here are walked in the same
order so the detail strings match.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..core.models import BUY_ORDER_TYPES, SELL_ORDER_TYPES, OrderInfo, PositionInfo


def _mine(items, symbol):
    return [x for x in reversed(items) if x.ticket != 0 and x.symbol == symbol]


@dataclass(slots=True)
class ExternalExposure:
    details: str = "NONE"
    position_count: int = 0
    order_count: int = 0
    manual_positions: int = 0
    manual_orders: int = 0
    other_ea_positions: int = 0
    other_ea_orders: int = 0

    @property
    def found(self) -> bool:
        return self.position_count + self.order_count > 0

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__slots__}


def external_symbol_exposure(positions: list[PositionInfo], orders: list[OrderInfo], symbol: str,
                             magic: int) -> ExternalExposure:
    """GetExternalSymbolExposure (1439-1482)."""
    e = ExternalExposure()
    found = ""
    for p in _mine(positions, symbol):
        if p.magic == magic:
            continue
        e.position_count += 1
        side = "BUY" if p.is_buy else "SELL"
        if p.magic == 0:
            e.manual_positions += 1
        else:
            e.other_ea_positions += 1
        found += f"POSITION {side} #{p.ticket} {'MANUAL' if p.magic == 0 else 'OTHER_EA'} magic={p.magic};"
    for o in _mine(orders, symbol):
        if o.magic == magic:
            continue
        e.order_count += 1
        if o.magic == 0:
            e.manual_orders += 1
        else:
            e.other_ea_orders += 1
        found += f"ORDER {o.type_text} #{o.ticket} {'MANUAL' if o.magic == 0 else 'OTHER_EA'} magic={o.magic};"
    if e.found:
        e.details = (f"manual positions={e.manual_positions} orders={e.manual_orders}; other-EA positions="
                     f"{e.other_ea_positions} orders={e.other_ea_orders} | {found}")
    return e


class ExposureAuditor:
    """AuditExposureChanges (1484-1491): one lifecycle record per change."""

    def __init__(self):
        self.last = ""

    def audit(self, e: ExternalExposure, book) -> None:
        snapshot = f"{e.details}|P={e.position_count}|O={e.order_count}"
        if snapshot == self.last:
            return
        event = "EXTERNAL_EXPOSURE_DETECTED_OR_CHANGED" if e.found else "EXTERNAL_EXPOSURE_CLEARED"
        book.record_lifecycle("SYMBOL_EXPOSURE", event, snapshot)
        self.last = snapshot


def manual_exposure_allows_direction(positions: list[PositionInfo], orders: list[OrderInfo], symbol: str,
                                     candidate_sell: bool, block_on_manual_exposure: bool) -> tuple[bool, str]:
    """ManualExposureAllowsDirection (1566-1623)."""
    reason = "NO MANUAL EXPOSURE"
    if not block_on_manual_exposure:
        return True, reason
    found = manual_buy = manual_sell = False
    detail = ""
    for p in _mine(positions, symbol):
        if p.magic != 0:
            continue
        found = True
        if p.is_buy:
            manual_buy = True
        else:
            manual_sell = True
        detail += f"position#{p.ticket} "
    for o in _mine(orders, symbol):
        if o.magic != 0:
            continue
        is_buy = o.type in BUY_ORDER_TYPES
        is_sell = o.type in SELL_ORDER_TYPES
        if not is_buy and not is_sell:
            continue
        found = True
        manual_buy |= is_buy
        manual_sell |= is_sell
        detail += f"order#{o.ticket} "
    if not found:
        return True, reason
    if manual_buy and manual_sell:
        return False, "MANUAL BUY AND SELL EXPOSURE BOTH PRESENT - BLOCKED"
    if candidate_sell and manual_buy:
        return False, "MANUAL BUY EXPOSURE CONFLICTS WITH EA SELL - BLOCKED"
    if not candidate_sell and manual_sell:
        return False, "MANUAL SELL EXPOSURE CONFLICTS WITH EA BUY - BLOCKED"
    return True, f"MANUAL EXPOSURE SAME DIRECTION - COMPATIBLE ({detail})"


@dataclass(slots=True)
class ManualBreakdown:
    buy_positions: int = 0
    sell_positions: int = 0
    buy_pending: int = 0
    sell_pending: int = 0
    pending_types: str = "NONE"

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__slots__}


def manual_exposure_breakdown(positions: list[PositionInfo], orders: list[OrderInfo], symbol: str) -> ManualBreakdown:
    """GetManualExposureBreakdown (1627-1655). Pending counts exclude market order types, as the EA."""
    b = ManualBreakdown()
    for p in _mine(positions, symbol):
        if p.magic != 0:
            continue
        if p.is_buy:
            b.buy_positions += 1
        else:
            b.sell_positions += 1
    for o in _mine(orders, symbol):
        if o.magic != 0:
            continue
        is_buy = o.type in (2, 4, 6)
        is_sell = o.type in (3, 5, 7)
        b.buy_pending += is_buy
        b.sell_pending += is_sell
        if is_buy or is_sell:
            b.pending_types = o.type_text if b.pending_types == "NONE" else f"{b.pending_types}; {o.type_text}"
    return b


def other_ea_exposure(positions: list[PositionInfo], orders: list[OrderInfo], symbol: str,
                      magic: int) -> tuple[bool, str]:
    """HasOtherEAExposure (1657-1685)."""
    for p in _mine(positions, symbol):
        if p.magic != 0 and p.magic != magic:
            return True, f"OTHER EA POSITION #{p.ticket} MAGIC {p.magic}"
    for o in _mine(orders, symbol):
        if o.magic != 0 and o.magic != magic:
            return True, f"OTHER EA PENDING ORDER #{o.ticket} MAGIC {o.magic}"
    return False, "NONE"


def our_open_exposure(positions: list[PositionInfo], orders: list[OrderInfo], symbol: str, magic: int) -> bool:
    """HasOurOpenExposure (1687-1704)."""
    return any(x.magic == magic for x in _mine(positions, symbol)) or \
        any(x.magic == magic for x in _mine(orders, symbol))
