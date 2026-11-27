"""MetaTrader 5 terminal connection.

The ``MetaTrader5`` package exists only for Windows and talks to an installed,
running terminal. It is imported lazily so the rest of the application (and the
unit tests) run on any OS.

Phase 1 is read-only: this package contains no functions that place, modify or
cancel orders.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from ..config.settings import AppSettings

log = logging.getLogger(__name__)


def import_mt5() -> Any:
    try:
        import MetaTrader5 as mt5  # type: ignore[import-not-found]
    except ImportError as exc:  # pragma: no cover - depends on platform
        raise RuntimeError(
            "The MetaTrader5 package is not installed. It is available on Windows only: "
            "pip install MetaTrader5 (inside the project's virtual environment)."
        ) from exc
    return mt5


class MT5Connection:
    """Owns the single MT5 session of this process, with reconnect backoff."""

    def __init__(self, settings: AppSettings, mt5_module: Any | None = None):
        self.settings = settings
        self._mt5 = mt5_module
        self._connected = False
        self._last_error = ""
        self._next_attempt = 0.0
        self._backoff = 2.0

    @property
    def mt5(self) -> Any:
        if self._mt5 is None:
            self._mt5 = import_mt5()
        return self._mt5

    def connect(self) -> bool:
        if time.monotonic() < self._next_attempt:
            return False
        kwargs: dict[str, Any] = {}
        s = self.settings
        if s.mt5_path:
            kwargs["path"] = s.mt5_path
        if s.mt5_login:
            kwargs["login"] = s.mt5_login
            if s.mt5_password:
                kwargs["password"] = s.mt5_password
            if s.mt5_server:
                kwargs["server"] = s.mt5_server
        ok = bool(self.mt5.initialize(**kwargs))
        if ok:
            self._connected = True
            self._last_error = ""
            self._backoff = 2.0
            log.info("MT5 connected (terminal %s)", getattr(self.mt5.terminal_info(), "name", "?"))
        else:
            self._connected = False
            self._last_error = f"initialize failed: {self.mt5.last_error()}"
            self._next_attempt = time.monotonic() + self._backoff
            self._backoff = min(self._backoff * 2, 60.0)
            log.warning("MT5 %s; next attempt in %.0fs", self._last_error, self._backoff)
        return ok

    def shutdown(self) -> None:
        if self._mt5 is not None and self._connected:
            self.mt5.shutdown()
        self._connected = False

    def is_connected(self) -> bool:
        if not self._connected:
            return False
        info = self.mt5.terminal_info()
        if info is None or not getattr(info, "connected", False):
            self._connected = False
            self._last_error = f"terminal disconnected: {self.mt5.last_error()}"
            return False
        return True

    def ensure(self) -> bool:
        return self.is_connected() or self.connect()

    def last_error(self) -> str:
        return self._last_error
