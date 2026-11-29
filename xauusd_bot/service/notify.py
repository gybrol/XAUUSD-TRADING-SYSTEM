"""Optional Telegram alerts, for a VPS where desktop notifications reach nobody.

Off unless both XLS_TELEGRAM_BOT_TOKEN and XLS_TELEGRAM_CHAT_ID are set. Uses the same
alert rules as the dashboards (``audit/alerts.py``). Messages carry the alert title,
the event text and the time, never credentials. History is not replayed: on first use
the notifier starts from the newest event.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

from ..audit.alerts import CATEGORIES, alerts_from_events
from ..database.repository import Repository

log = logging.getLogger(__name__)
FLAG = "telegram_last_event_id"
MAX_PER_MINUTE = 15
MAX_TEXT = 3500

Sender = Callable[[str], bool]


def telegram_sender(token: str, chat_id: str, timeout: float = 10.0) -> Sender:
    import requests

    url = f"https://api.telegram.org/bot{token}/sendMessage"

    def send(text: str) -> bool:
        try:
            r = requests.post(url, json={"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
                              timeout=timeout)
        except requests.RequestException as exc:  # message text only: the URL contains the token
            log.warning("Telegram send failed: %s", type(exc).__name__)
            return False
        if r.status_code != 200:
            log.warning("Telegram send failed: HTTP %s", r.status_code)
        return r.status_code == 200

    return send


class AlertNotifier:
    def __init__(self, repo: Repository, send: Sender, severities: tuple[str, ...], label: str = "XLS M36",
                 clock: Callable[[], float] = time.time):
        self.repo = repo
        self.send = send
        self.severities = set(severities)
        self.label = label
        self.clock = clock
        self._sent_times: list[float] = []
        if not self.repo.get_flag(FLAG):
            self.repo.set_flag(FLAG, str(self.repo.max_event_id()))

    def poll(self) -> int:
        """Send alerts newer than the last one sent. Returns how many messages went out."""
        last = int(self.repo.get_flag(FLAG, "0") or 0)
        events = self.repo.events_after(last, CATEGORIES, 500, oldest_first=True)  # the rest next poll
        if not events:
            return 0
        newest = max(e["id"] for e in events)
        alerts = [a for a in alerts_from_events(events) if a["severity"] in self.severities]
        now = self.clock()
        self._sent_times = [t for t in self._sent_times if now - t < 60]
        room = MAX_PER_MINUTE - len(self._sent_times)
        sent = 0
        if alerts and room <= 0:
            return 0  # wait for the rate window; nothing is skipped
        batch, rest = (alerts, []) if len(alerts) <= room else (alerts[:room - 1], alerts[room - 1:])
        for a in batch:
            if not self.send(self._text(a)):
                self.repo.set_flag(FLAG, str(a["id"] - 1))  # retry from here next poll
                return sent
            self._sent_times.append(now)
            sent += 1
        if rest:
            counts: dict[str, int] = {}
            for a in rest:
                counts[a["title"]] = counts.get(a["title"], 0) + 1
            summary = "; ".join(f"{k} x{v}" for k, v in counts.items())
            if not self.send(f"[{self.label}] {len(rest)} more alerts: {summary}"[:MAX_TEXT]):
                self.repo.set_flag(FLAG, str(rest[0]["id"] - 1))
                return sent
            self._sent_times.append(now)
            sent += 1
        self.repo.set_flag(FLAG, str(newest))
        return sent

    def _text(self, a: dict) -> str:
        return f"[{self.label}] {a['severity']}: {a['title']}\n{a['message']}\n{a['created_utc']} UTC"[:MAX_TEXT]
