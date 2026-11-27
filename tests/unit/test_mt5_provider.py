"""MT5 provider behaviour against a fake MetaTrader5 module (no terminal needed)."""

from types import SimpleNamespace

from xauusd_bot.config.settings import AppSettings
from xauusd_bot.core.models import Timeframe
from xauusd_bot.mt5_connector.provider import MT5Provider


class FakeMT5:
    TIMEFRAME_M1, TIMEFRAME_M5, TIMEFRAME_M15, TIMEFRAME_M30 = 1, 5, 15, 30
    TIMEFRAME_H1, TIMEFRAME_H4, TIMEFRAME_D1, TIMEFRAME_W1, TIMEFRAME_MN1 = 16385, 16388, 16408, 32769, 49153

    def __init__(self, init_ok=True, select_ok=True):
        self.init_ok, self.select_ok = init_ok, select_ok
        self.init_kwargs = None
        self.calls = []

    def initialize(self, **kw):
        self.init_kwargs = kw
        return self.init_ok

    def last_error(self):
        return (-10003, "IPC initialize failed")

    def shutdown(self):
        self.calls.append("shutdown")

    def terminal_info(self):
        return SimpleNamespace(connected=True, trade_allowed=False, company="Exness", name="MetaTrader 5",
                               build=4755, path="C:/MT5")

    def symbol_select(self, symbol, enable):
        return self.select_ok

    def copy_rates_from_pos(self, symbol, tf, start, count):
        self.calls.append(("rates", symbol, tf, start, count))
        row = lambda t, c: {"time": t, "open": c, "high": c + 1, "low": c - 1, "close": c,  # noqa: E731
                            "tick_volume": 5, "spread": 16, "real_volume": 0}
        return [row(60, 10.0), row(120, 11.0), row(180, 12.0)]  # oldest first, like MT5

    def account_info(self):
        return SimpleNamespace(login=123, server="Exness-MT5Trial", company="Exness", name="x", currency="USD",
                               leverage=200, balance=1000.0, equity=1001.0, margin=0.0, margin_free=1001.0,
                               profit=1.0, trade_mode=0, trade_allowed=True, trade_expert=True)


def test_initialize_uses_credentials_only_when_login_given():
    fake = FakeMT5()
    MT5Provider(AppSettings(), "XAUUSDm", fake).connect()
    assert fake.init_kwargs == {}
    fake = FakeMT5()
    s = AppSettings(mt5_login=123, mt5_password="pw", mt5_server="Exness-MT5Trial", mt5_path="C:/t.exe")
    MT5Provider(s, "XAUUSDm", fake).connect()
    assert fake.init_kwargs == {"path": "C:/t.exe", "login": 123, "password": "pw", "server": "Exness-MT5Trial"}


def test_rates_converted_to_newest_first_series():
    fake = FakeMT5()
    p = MT5Provider(AppSettings(), "XAUUSDm", fake)
    s = p.rates(Timeframe.H4, 3)
    assert fake.calls[-1] == ("rates", "XAUUSDm", 16388, 0, 3)
    assert [s[i].time for i in range(3)] == [180, 120, 60]
    assert s[1].close == 11.0 and s[1].spread == 16


def test_symbol_select_failure_reported():
    p = MT5Provider(AppSettings(), "XAUUSD", FakeMT5(select_ok=False))
    assert p.connect() is False
    assert "cannot select symbol XAUUSD" in p.last_error()


def test_initialize_failure_reported():
    p = MT5Provider(AppSettings(), "XAUUSDm", FakeMT5(init_ok=False))
    assert p.connect() is False and "IPC initialize failed" in p.last_error()


def test_account_mode_mapping():
    a = MT5Provider(AppSettings(), "XAUUSDm", FakeMT5()).account()
    assert a.trade_mode_text == "DEMO" and a.is_demo


def test_settings_from_env_and_redaction():
    s = AppSettings.from_env({"XLS_MT5_LOGIN": "42", "XLS_MT5_PASSWORD": "secret", "XLS_SYMBOL": "XAUUSDm"})
    assert s.mt5_login == 42 and s.redacted()["mt5_password"] == "***"
    assert "secret" not in str(s.redacted())
