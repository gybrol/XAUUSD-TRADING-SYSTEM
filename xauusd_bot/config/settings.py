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
  XLS_ENV_FILE          settings file read at start-up, default xls.env in the working folder
  XLS_BACKUP_DIR        database backups, default data/backups
  XLS_BACKUP_KEEP_DAYS  backups older than this are deleted (the newest is always kept), default 14
  XLS_BACKUP_EVERY_HOURS  service backup interval, default 24
  XLS_WATCHDOG_SECONDS  the service restarts an engine whose snapshot is older than this, default 120
  XLS_APP_PASSWORD      turns on the phone / web app server (12+ characters). Blank = no app server.
  XLS_APP_PORT          app server port on 127.0.0.1, default 8766 (point the tunnel here)
  XLS_APP_ORIGINS       comma list of web addresses allowed to call it, e.g. https://my-bot.netlify.app
                        (blank = any; safe because sign-in uses a token in a header, not a cookie)
  XLS_APP_SESSION_DAYS  how long a phone stays signed in, default 7
  XLS_APP_STATIC_DIR    built app pages to serve at / (default webapp/dist when it has been built)
  XLS_TELEGRAM_BOT_TOKEN, XLS_TELEGRAM_CHAT_ID  optional: send alerts to Telegram (both needed)
  XLS_TELEGRAM_SEVERITIES  comma list, default CRITICAL,ACTION,WARNING,SUCCESS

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
    backup_dir: Path = Path("data/backups")
    backup_keep_days: int = 14
    backup_every_hours: float = 24.0
    watchdog_seconds: int = 120
    app_password: str | None = None
    app_port: int = 8766
    app_origins: tuple[str, ...] = ()
    app_session_days: float = 7.0
    app_static_dir: Path | None = None
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    telegram_severities: tuple[str, ...] = ("CRITICAL", "ACTION", "WARNING", "SUCCESS")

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
            backup_dir=Path(get("XLS_BACKUP_DIR") or "data/backups"),
            backup_keep_days=int(get("XLS_BACKUP_KEEP_DAYS") or 14),
            backup_every_hours=float(get("XLS_BACKUP_EVERY_HOURS") or 24),
            watchdog_seconds=int(get("XLS_WATCHDOG_SECONDS") or 120),
            app_password=get("XLS_APP_PASSWORD"),
            app_port=int(get("XLS_APP_PORT") or 8766),
            app_origins=tuple(x.strip().rstrip("/") for x in (get("XLS_APP_ORIGINS") or "").split(",") if x.strip()),
            app_session_days=float(get("XLS_APP_SESSION_DAYS") or 7),
            app_static_dir=Path(d) if (d := get("XLS_APP_STATIC_DIR")) else None,
            telegram_bot_token=get("XLS_TELEGRAM_BOT_TOKEN"),
            telegram_chat_id=get("XLS_TELEGRAM_CHAT_ID"),
            telegram_severities=tuple(x.strip().upper() for x in (get("XLS_TELEGRAM_SEVERITIES") or
                                      "CRITICAL,ACTION,WARNING,SUCCESS").split(",") if x.strip()),
        )

    @property
    def data_dir(self) -> Path:
        return self.db_path.parent

    def redacted(self) -> dict:
        """Settings safe to log or display (password removed)."""
        d = self.model_dump(mode="json")
        d["mt5_password"] = "***" if self.mt5_password else None
        d["api_token"] = "***" if self.api_token else None
        d["app_password"] = "***" if self.app_password else None
        d["telegram_bot_token"] = "***" if self.telegram_bot_token else None
        return d
