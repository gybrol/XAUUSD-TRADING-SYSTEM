"""Trading modes. All three run the same pipeline; only the last step differs.

* SIGNAL_ONLY      (default) never sends an order. A READY setup is published as a signal.
* MANUAL_APPROVAL  a READY setup waits for a person to approve it on a dashboard.
* FULL_AUTO        a READY setup is sent as M36.1 does when InpEnableAutoTrading is true.

Sending any order also needs the M36.1 master switch ``enable_auto_trading`` (InpEnableAutoTrading,
default false) and, in this build, a DEMO account.
"""

from __future__ import annotations

from enum import Enum


class TradingMode(str, Enum):
    SIGNAL_ONLY = "SIGNAL_ONLY"
    MANUAL_APPROVAL = "MANUAL_APPROVAL"
    FULL_AUTO = "FULL_AUTO"

    @classmethod
    def parse(cls, text: str | None) -> "TradingMode":
        if not text:
            return cls.SIGNAL_ONLY
        try:
            return cls(text.strip().upper())
        except ValueError as exc:
            raise ValueError(f"XLS_TRADING_MODE must be one of {[m.value for m in cls]}, not {text!r}") from exc
