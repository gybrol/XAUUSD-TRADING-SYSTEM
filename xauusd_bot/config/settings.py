"""Application (non-strategy) settings, read from environment variables.

Credentials are never stored in the repository. Set them in the environment of the
Windows account that runs the engine, or in a local ``.env`` file loaded by your
service wrapper (``.env`` is git-ignored).

Environment variables (all optional):
  XLS_SYMBOL            trading symbol, default XAUUSDm
  XLS_MT5_PATH          path to terminal64.exe (blank = let MetaTrader5 find it)
  XLS_MT5_LOGIN         account number (blank = use the terminal's logged-in account)
  XLS_MT5_PASSWORD      account password
  XLS_MT5_SERVER        broker server name, e.g. Exness-MT5Trial
  XLS_DB_PATH           SQLite file, default data/xauusd_bot.sqlite3
  XLS_API_HOST          default 127.0.0.1 (keep local; use an SSH tunnel for remote viewing)
  XLS_API_PORT          default 8765
  XLS_PARAMETERS_FILE   strategy profile TOML, default the M36.1 parity profile
  XLS_TRADING_MODE      SIGNAL_ONLY (default), MANUAL_APPROVAL or FULL_AUTO
  XLS_APPROVAL_TIMEOUT_SECONDS  how long a dashboard approval stays valid, default 60
  XLS_ALLOW_SETUP_REENTRY  true = M36.1 behaviour: the same setup may be traded again after its first
                        trade has closed. Default false: one order per setup ID.
  XLS_API_TOKEN         if set, approve/reject/pause/resume calls must send it in the X-API-Token header

Sending any order needs all of: XLS_TRADING_MODE = MANUAL_APPROVAL or FULL_AUTO,
enable_auto_trading = true in the strategy profile (InpEnableAutoTrading, default false),
and a DEMO account. Live accounts are refused in this build.
"""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, ConfigDict


class AppSettings(BaseModel):
    model_config = ConfigDict(frozen=True)

    symbol: str = "XAUUSDm"
    mt5_path: str | None = None
    mt5_login: int | None = None
    mt5_password: str | None = None
    mt5_server: str | None = None
    db_path: Path = Path("data/xauusd_bot.sqlite3")
    api_host: str = "127.0.0.1"
    api_port: int = 8765
    parameters_file: Path | None = None
    trading_mode: str = "SIGNAL_ONLY"
    approval_timeout_seconds: int = 60
    api_token: str | None = None
    allow_setup_reentry: bool = False

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "AppSettings":
        e = dict(os.environ if env is None else env)

        def get(key: str) -> str | None:
            v = e.get(key, "").strip()
            return v or None

        login = get("XLS_MT5_LOGIN")
        return cls(
            symbol=get("XLS_SYMBOL") or "XAUUSDm",
            mt5_path=get("XLS_MT5_PATH"),
            mt5_login=int(login) if login else None,
            mt5_password=get("XLS_MT5_PASSWORD"),
            mt5_server=get("XLS_MT5_SERVER"),
            db_path=Path(get("XLS_DB_PATH") or "data/xauusd_bot.sqlite3"),
            api_host=get("XLS_API_HOST") or "127.0.0.1",
            api_port=int(get("XLS_API_PORT") or 8765),
            parameters_file=Path(p) if (p := get("XLS_PARAMETERS_FILE")) else None,
            trading_mode=(get("XLS_TRADING_MODE") or "SIGNAL_ONLY").upper(),
            approval_timeout_seconds=int(get("XLS_APPROVAL_TIMEOUT_SECONDS") or 60),
            api_token=get("XLS_API_TOKEN"),
            allow_setup_reentry=(get("XLS_ALLOW_SETUP_REENTRY") or "false").lower() in ("1", "true", "yes", "on"),
        )

    def redacted(self) -> dict:
        """Settings safe to log or display (password removed)."""
        d = self.model_dump(mode="json")
        d["mt5_password"] = "***" if self.mt5_password else None
        d["api_token"] = "***" if self.api_token else None
        return d
