"""Daily protection: port of GetDailyGuardStatus (M36.1 lines 1514-1564).

Counts only this bot's deals (symbol + magic) since broker-server midnight. If the deal
history cannot be read, risk approval fails closed, exactly as the EA.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..config.trading_parameters import M36Parameters
from ..core.models import (DEAL_ENTRY_IN, DEAL_ENTRY_INOUT, DEAL_TYPE_BUY, DEAL_TYPE_SELL, DealInfo,
                           PositionInfo)


@dataclass(slots=True)
class DailyGuard:
    ok: bool = True
    reason: str = "DAILY GUARD OK"
    trades_today: int = 0
    daily_net: float = 0.0
    daily_limit_money: float = 0.0

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in self.__slots__}


def daily_guard_status(deals: list[DealInfo] | None, positions: list[PositionInfo], symbol: str, balance: float,
                       p: M36Parameters) -> DailyGuard:
    g = DailyGuard()
    if deals is None:
        g.ok, g.reason = False, "DAILY HISTORY UNAVAILABLE - BLOCKED"
        return g
    realized = 0.0
    for d in deals:
        if d.ticket == 0 or d.symbol != symbol or d.magic != p.magic_number:
            continue
        if d.type not in (DEAL_TYPE_BUY, DEAL_TYPE_SELL):
            continue
        net = d.profit + d.swap + d.commission + d.fee
        realized += net
        g.daily_net += net
        if d.entry in (DEAL_ENTRY_IN, DEAL_ENTRY_INOUT):
            g.trades_today += 1
    for pos in reversed(positions):
        if pos.ticket == 0 or pos.symbol != symbol or pos.magic != p.magic_number:
            continue
        g.daily_net += pos.profit + pos.swap
    day_start_balance = balance - realized
    if day_start_balance <= 0 or p.daily_loss_limit_percent <= 0 or p.max_trades_per_day < 1:
        g.ok, g.reason = False, "INVALID DAILY GUARD CONFIGURATION - BLOCKED"
        return g
    g.daily_limit_money = day_start_balance * p.daily_loss_limit_percent / 100.0
    if g.daily_net <= -g.daily_limit_money:
        g.ok, g.reason = False, "DAILY LOSS LIMIT REACHED"
    elif g.trades_today >= p.max_trades_per_day:
        g.ok, g.reason = False, "MAXIMUM DAILY TRADES REACHED"
    return g
