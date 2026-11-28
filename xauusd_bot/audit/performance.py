"""Closed-trade history and performance for this bot, from the broker's deal history.

A trade is one MT5 position. Its deals are found through the position ID of this bot's
entry deals (symbol + magic), so a stop-loss or take-profit exit is included even when the
broker stamps the exit deal differently. Net = profit + swap + commission + fee over all of
the position's deals. Only positions that are fully closed (no volume left) count.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

from ..core.models import (DEAL_ENTRY_IN, DEAL_ENTRY_INOUT, DEAL_REASON_NAMES, DEAL_TYPE_BUY, DEAL_TYPE_SELL,
                           DealInfo)


@dataclass(slots=True)
class ClosedTrade:
    position_id: int
    side: str
    volume: float
    open_time: int
    open_price: float
    close_time: int
    close_price: float
    net: float
    exit_reason: str
    comment: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(slots=True)
class Performance:
    trades: int = 0
    wins: int = 0
    losses: int = 0
    win_rate: float = 0.0
    gross_profit: float = 0.0
    gross_loss: float = 0.0
    net: float = 0.0
    profit_factor: float | None = None
    average_win: float = 0.0
    average_loss: float = 0.0
    largest_win: float = 0.0
    largest_loss: float = 0.0
    max_drawdown: float = 0.0  # on the closed-trade equity curve, in account currency
    today_net: float = 0.0
    today_trades: int = 0
    equity_curve: list[tuple[int, float]] = field(default_factory=list)  # (close time, cumulative net)

    def to_dict(self) -> dict:
        return asdict(self)


def closed_trades(deals: list[DealInfo], symbol: str, magic: int) -> list[ClosedTrade]:
    ours = {d.position_id for d in deals if d.symbol == symbol and d.magic == magic
            and d.entry in (DEAL_ENTRY_IN, DEAL_ENTRY_INOUT) and d.position_id}
    by_position: dict[int, list[DealInfo]] = {}
    for d in deals:
        if d.position_id in ours and d.type in (DEAL_TYPE_BUY, DEAL_TYPE_SELL):
            by_position.setdefault(d.position_id, []).append(d)
    trades = []
    for pid, ds in by_position.items():
        ds.sort(key=lambda d: (d.time, d.ticket))
        entries = [d for d in ds if d.entry == DEAL_ENTRY_IN]
        exits = [d for d in ds if d.entry != DEAL_ENTRY_IN]
        if not entries or not exits:
            continue
        opened = sum(d.volume for d in entries)
        closed = sum(d.volume for d in exits)
        if closed + 1e-9 < opened:
            continue  # still partly open
        first, last = entries[0], exits[-1]
        trades.append(ClosedTrade(
            position_id=pid, side="BUY" if first.type == DEAL_TYPE_BUY else "SELL", volume=opened,
            open_time=first.time, open_price=first.price, close_time=last.time, close_price=last.price,
            net=round(sum(d.profit + d.swap + d.commission + d.fee for d in ds), 2),
            exit_reason=DEAL_REASON_NAMES.get(last.reason, str(last.reason)), comment=first.comment,
        ))
    trades.sort(key=lambda t: t.close_time)
    return trades


def performance(trades: list[ClosedTrade], day_start: int) -> Performance:
    p = Performance(trades=len(trades))
    wins = [t.net for t in trades if t.net > 0]
    losses = [t.net for t in trades if t.net < 0]
    p.wins, p.losses = len(wins), len(losses)
    p.win_rate = round(100.0 * p.wins / p.trades, 1) if p.trades else 0.0
    p.gross_profit = round(sum(wins), 2)
    p.gross_loss = round(sum(losses), 2)
    p.net = round(sum(t.net for t in trades), 2)
    p.profit_factor = round(p.gross_profit / -p.gross_loss, 2) if p.gross_loss < 0 else None
    p.average_win = round(p.gross_profit / p.wins, 2) if p.wins else 0.0
    p.average_loss = round(p.gross_loss / p.losses, 2) if p.losses else 0.0
    p.largest_win = max(wins, default=0.0)
    p.largest_loss = min(losses, default=0.0)
    equity = peak = 0.0
    for t in trades:
        equity += t.net
        peak = max(peak, equity)
        p.max_drawdown = max(p.max_drawdown, round(peak - equity, 2))
        p.equity_curve.append((t.close_time, round(equity, 2)))
        if t.close_time >= day_start:
            p.today_net += t.net
            p.today_trades += 1
    p.today_net = round(p.today_net, 2)
    return p
