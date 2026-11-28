"""Phase 6: historical data, replay, simulated broker, backtest runner, report, walk-forward, CLI."""

from __future__ import annotations

import csv
import json

import pytest
from _backtest_data import DAY, SETUP_DAY, SETUP_START, setup_history

from xauusd_bot.backtesting.historical_data import (complete_from_m1, csv_path, load_csv, load_history, load_spec,
                                                    save_csv, save_spec)
from xauusd_bot.backtesting.replay import ReplayProvider
from xauusd_bot.backtesting.report import summarize, write_report
from xauusd_bot.backtesting.runner import BacktestConfig, run_backtest
from xauusd_bot.backtesting.simulator import SimBroker
from xauusd_bot.backtesting.walk_forward import walk_forward, windows
from xauusd_bot.config.trading_parameters import M36Parameters
from xauusd_bot.core.models import Candle, TickSnapshot, Timeframe
from xauusd_bot.execution.orders import RETCODE_DONE, OrderRequest
from xauusd_bot.main import main

M1, M5, H1, D1 = Timeframe.M1, Timeframe.M5, Timeframe.H1, Timeframe.D1
MAGIC = 9261109


@pytest.fixture(scope="module")
def setup_bars():
    bars, _ = complete_from_m1({M1: setup_history()})
    return bars


@pytest.fixture(scope="module")
def traded(setup_bars):
    end = setup_bars[M1][-1].time
    return run_backtest(M36Parameters(), setup_bars, SETUP_DAY + 9 * 3600, end, BacktestConfig())


def ramp(n: int, start: int = SETUP_DAY, price: float = 100.0, step: float = 0.01, spread: int = 20) -> list[Candle]:
    out = []
    for k in range(n):
        o = round(price + k * step, 3)
        out.append(Candle(start + 60 * k, o, round(o + 0.05, 3), round(o - 0.05, 3), round(o + step, 3), 60, spread))
    return out


# --- historical data ---------------------------------------------------------------------------

def test_csv_round_trip_and_duplicates(tmp_path):
    bars = ramp(5)
    path = csv_path(tmp_path, "XAUUSDm", M1)
    assert path.name == "XAUUSDm_M1.csv"
    save_csv(path, bars + [bars[2]])  # a duplicate time is dropped on load
    assert load_csv(path) == bars


def test_mt5_export_bars_format(tmp_path):
    p = tmp_path / "export.csv"
    p.write_text("<DATE>\t<TIME>\t<OPEN>\t<HIGH>\t<LOW>\t<CLOSE>\t<TICKVOL>\t<VOL>\t<SPREAD>\n"
                 "2026.11.25\t10:01:00\t2650.10\t2651.00\t2649.90\t2650.50\t120\t0\t160\n"
                 "2026.11.25\t10:00:00\t2650.00\t2650.20\t2649.80\t2650.10\t100\t0\t150\n", encoding="utf-8")
    bars = load_csv(p)
    assert [b.time for b in bars] == [SETUP_START, SETUP_START + 60]  # sorted
    assert bars[0] == Candle(SETUP_START, 2650.0, 2650.2, 2649.8, 2650.1, 100, 150, 0)


def test_mt5_export_daily_without_time_column(tmp_path):
    p = tmp_path / "d1.csv"
    p.write_text("<DATE>\t<OPEN>\t<HIGH>\t<LOW>\t<CLOSE>\t<TICKVOL>\t<VOL>\t<SPREAD>\n"
                 "2026.11.25\t1\t2\t0.5\t1.5\t10\t0\t0\n", encoding="utf-8")
    assert load_csv(p)[0].time == SETUP_DAY


def test_load_history_builds_missing_timeframes_from_m1(tmp_path):
    save_csv(csv_path(tmp_path, "XAUUSDm", M1), ramp(600))
    h1 = [Candle(SETUP_DAY + 3600 * k, 1, 2, 0.5, 1.5) for k in range(3)]
    save_csv(csv_path(tmp_path, "XAUUSDm", H1), h1)
    data, built = load_history(tmp_path, "XAUUSDm")
    assert H1 not in [Timeframe(b) for b in built] and data[H1] == h1  # a supplied file wins
    assert "M5" in built and "D1" in built
    m5 = data[M5]
    assert len(m5) == 120 and m5[0].open == 100.0 and m5[0].close == round(100.0 + 5 * 0.01, 3)


def test_load_history_needs_m1(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_history(tmp_path, "XAUUSDm")


def test_symbol_spec_saved_beside_data(tmp_path):
    spec = BacktestConfig().spec()
    save_spec(tmp_path, spec)
    loaded = load_spec(tmp_path, "XAUUSDm")
    assert loaded["digits"] == 3 and loaded["trade_contract_size"] == 100.0
    assert load_spec(tmp_path, "OTHER") is None


# --- replay ------------------------------------------------------------------------------------

def make_replay(m1, spread=None):
    bars, _ = complete_from_m1({M1: m1})
    cfg = BacktestConfig()
    broker = SimBroker("XAUUSDm", cfg.spec())
    return ReplayProvider("XAUUSDm", bars, cfg.spec(), broker, spread), broker, bars


def test_replay_never_shows_future_prices():
    m1 = ramp(30)
    rp, broker, bars = make_replay(m1)
    rp.set_index(12)  # now = 00:12, inside the M5 bar 00:10-00:15
    r = rp.rates(M5, 3)
    forming = r[0]
    assert forming.time == SETUP_DAY + 600
    assert forming.open == m1[10].open
    assert forming.high == max(m1[10].high, m1[11].high, m1[12].open)  # bars 10-11 closed, 12 has only opened
    assert forming.close == m1[12].open
    assert r[1] == bars[M5][1]  # the last closed M5 bar is the real one
    assert rp.tick().bid == m1[12].open and rp.tick().ask == round(m1[12].open + 0.020, 3)
    assert rp.rates(M1, 2)[0].time == m1[12].time and rp.rates(M1, 2)[1] == m1[11]


def test_replay_advance_matches_fresh_index():
    m1 = ramp(40)
    a, _, _ = make_replay(m1)
    b, _, _ = make_replay(m1)
    a.set_index(3)
    for _ in range(30):
        a.advance()
    b.set_index(33)
    for tf in (M1, M5, Timeframe.M15, H1, D1):
        assert list(a.rates(tf, 5)) == list(b.rates(tf, 5)), tf


def test_replay_spread_fixed_or_per_bar():
    m1 = ramp(10, spread=160)
    per_bar, _, _ = make_replay(m1)
    fixed, _, _ = make_replay(m1, spread=40)
    per_bar.set_index(5)
    fixed.set_index(5)
    assert per_bar.spread_points() == 160 and fixed.spread_points() == 40


# --- simulated broker --------------------------------------------------------------------------

def broker_at(bid=100.0, ask=100.02, **kw):
    b = SimBroker("XAUUSDm", BacktestConfig().spec(), **kw)
    b.tick_now = TickSnapshot(SETUP_START, SETUP_START * 1000, bid, ask)
    return b


def order(is_sell=True, sl=101.0, tp=98.0, volume=0.1):
    return OrderRequest("XAUUSDm", is_sell, volume, sl, tp, 30, MAGIC, "XLS M36 M5", 0, "SETUP_X")


def test_fill_at_bid_for_sell_and_ask_for_buy_with_slippage():
    b = broker_at(slippage_points=5)
    assert b.send_market_order(order()).price == 99.995
    res = b.send_market_order(order(is_sell=False, sl=99.0, tp=102.0))
    assert res.retcode == RETCODE_DONE and res.price == 100.025
    assert len(b.positions()) == 2


def test_order_rejected_when_stops_are_on_the_wrong_side():
    b = broker_at()
    assert b.send_market_order(order(sl=99.5)).retcode == 10016
    assert b.positions() == []


def test_order_rejected_without_margin():
    b = broker_at(balance=100.0, leverage=10)
    assert b.send_market_order(order(volume=1.0)).retcode == 10019


def bar(o, h, l, c, t=SETUP_START):  # noqa: E741
    return Candle(t, o, h, l, c)


def test_sell_take_profit_uses_ask_and_records_deals():
    b = broker_at(commission_per_lot=7.0)
    b.send_market_order(order())  # sell 0.1 at 100.0, TP 98.0
    b.process_bar(bar(99.0, 99.1, 97.99, 98.5), 0.02)  # ask low 98.01: TP not reached
    assert len(b.open) == 1
    b.process_bar(bar(98.5, 98.6, 97.97, 98.2, SETUP_START + 60), 0.02)  # ask low 97.99
    assert b.open == []
    out = b.deals[-1]
    assert out.reason == 5 and out.price == 98.0 and out.profit == 20.0
    assert round(b.balance, 2) == round(10_000 + 20.0 - 0.7 - 0.7, 2)


def test_gap_through_stop_fills_at_the_open():
    b = broker_at()
    b.send_market_order(order(is_sell=False, sl=99.0, tp=102.0))
    b.process_bar(bar(98.5, 98.9, 98.0, 98.7), 0.02)
    assert b.deals[-1].reason == 4 and b.deals[-1].price == 98.5


def test_sl_and_tp_in_one_bar_assumes_stop_and_counts_it():
    b = broker_at()
    b.send_market_order(order(is_sell=False, sl=99.0, tp=101.0))
    b.process_bar(bar(100.0, 101.5, 98.5, 100.0), 0.02)
    assert b.deals[-1].reason == 4 and b.ambiguous_exits == 1
    assert b.closed_info[1]["ambiguous"]


def test_close_all_marks_positions_closed_at_end():
    b = broker_at()
    b.send_market_order(order())
    b.close_all(SETUP_START + 600)
    assert b.open == [] and b.closed_info[1]["closed_at_end"] and b.deals[-1].reason == 3


# --- end-to-end ----------------------------------------------------------------------------------

def test_backtest_trades_the_crafted_setup_through_the_real_engine(traded):
    s = summarize(traded, MAGIC)
    t = s["trades"]
    assert t["trades"] == 1 and t["wins"] == 1 and t["exit_reasons"] == {"TP": 1}
    assert t["by_timeframe"] == {"M5": 1}
    o = traded.order_results[0]
    assert o["status"] == "ACCEPTED" and o["side"] == "SELL" and o["mode"] == "FULL_AUTO"
    assert o["setup_id"] == f"SETUP_PDH_PERIOD_M5_{SETUP_START}"
    assert o["take_profit"] == 89.0 and o["price"] == 97.9
    assert s["setups"] == {"fully_confirmed": 1, "outcomes": {"TRADED": 1}}
    assert s["account"]["return_pct"] > 0 and t["average_r"] > 2
    assert s["parameters_changed_from_m36_1"] == {}  # enable_auto_trading is forced on inside the simulation only


def test_spread_above_limit_blocks_the_setup_and_report_says_why(setup_bars):
    end = setup_bars[M1][-1].time
    r = run_backtest(M36Parameters(), setup_bars, SETUP_DAY + 9 * 3600, end, BacktestConfig(spread_points=160))
    s = summarize(r, MAGIC)
    assert s["trades"]["trades"] == 0 and r.order_results == []
    assert s["setups"]["outcomes"] == {"NOT TRADED: SPREAD LIMIT EXCEEDED": 1}  # defect D11 on XAUUSDm


def test_backtest_period_must_have_history_before_it(setup_bars):
    with pytest.raises(ValueError):
        run_backtest(M36Parameters(), setup_bars, setup_bars[M1][0].time - DAY, setup_bars[M1][0].time)


def test_report_files(traded, tmp_path):
    write_report(traded, MAGIC, tmp_path)
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == ["equity.csv", "report.md", "setups.csv", "summary.json", "trades.csv"]
    rows = list(csv.DictReader((tmp_path / "trades.csv").open()))
    assert len(rows) == 1 and rows[0]["exit"] == "TP" and float(rows[0]["r_multiple"]) > 2
    md = (tmp_path / "report.md").read_text()
    assert "Known differences from live trading" in md and "none (parity)" in md
    assert json.loads((tmp_path / "summary.json").read_text())["trades"]["trades"] == 1


def test_walk_forward_windows_cover_the_period(setup_bars):
    w = windows(0, 100, 3)
    assert w == [(0, 33), (33, 66), (66, 100)]
    start, end = SETUP_DAY - DAY, setup_bars[M1][-1].time
    result = walk_forward(M36Parameters(), setup_bars, start, end, 2, BacktestConfig())
    assert [r["trades"] for r in result["windows"]] == [0, 1]
    assert result["profitable_windows"] == 1 and result["windows_with_trades"] == 1


def test_cli_backtest(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    data = tmp_path / "hist"
    data.mkdir()
    save_csv(csv_path(data, "XAUUSDm", M1), setup_history())
    out = tmp_path / "out"
    code = main(["backtest", "--data", str(data), "--from", "2026-11-25", "--to", "2026-11-25 13:00",
                 "--output", str(out)])
    assert code == 0
    s = json.loads((out / "summary.json").read_text())
    assert s["trades"]["trades"] == 1 and "D1" in s["built_from_m1"]
    assert main(["backtest", "--data", str(data), "--from", "2020-01-01", "--to", "2020-02-01",
                 "--output", str(out)]) == 2


def test_cli_backtest_requires_spread_when_data_has_none(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    save_csv(csv_path(tmp_path, "XAUUSDm", M1), ramp(700, spread=0))
    assert main(["backtest", "--data", str(tmp_path), "--from", "2026-11-25", "--to", "2026-11-26",
                 "--output", str(tmp_path / "o")]) == 2


def test_light_engine_skips_dashboard_work(tmp_path):
    from xauusd_bot.database.repository import Repository
    from xauusd_bot.engine.runner import Engine

    rp, _, _ = make_replay(ramp(700))
    rp.set_index(650)
    repo = Repository(":memory:")
    engine = Engine(M36Parameters(), rp, repo, data_dir=tmp_path, light=True)
    snap = engine.cycle()
    rp.advance()
    engine.cycle()
    assert "exposure" in snap and "strategy" not in snap and "chart" not in snap
    assert engine.scanner.validate is False and engine.strategy is not None
    assert repo.latest_chart() is None and repo.latest_snapshot() is None
