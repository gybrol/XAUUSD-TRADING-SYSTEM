"""Structured event logging to the Python log and the SQLite event table.

Categories used in Phase 1: SYSTEM, CONFIG, CONNECTION, DATA, LIQUIDITY.
Messages that M36.1 prints with the "[XLS M36]" prefix keep the same wording where
there is an equivalent, so logs can be compared side by side.
"""

from __future__ import annotations

import logging
from typing import Any

from ..database.repository import Repository

log = logging.getLogger("xauusd_bot.events")


class EventLogger:
    def __init__(self, repo: Repository, print_events: bool = True):
        self.repo = repo
        self.print_events = print_events

    def event(
        self, category: str, event: str, message: str, detail: Any = None, server_time: int | None = None,
        level: int = logging.INFO,
    ) -> None:
        if self.print_events or level >= logging.WARNING:
            log.log(level, "[%s] %s | %s", category, event, message)
        self.repo.add_event(category, event, message, detail, server_time)
