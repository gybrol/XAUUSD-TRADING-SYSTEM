"""Phase 14: the live (demo) engine's strategy log against a replay of the same period."""

from __future__ import annotations

import json

import pytest
from _backtest_data import SETUP_DAY, SETUP_START, setup_history

from xauusd_bot.backtesting.historical_data import complete_from_m1, csv_path, save_csv
from xauusd_bot.backtesting.runner import BacktestConfig, run_backtest
from xauusd_bot.config.trading_parameters import M36Parameters
from xauusd_bot.core.models import Timeframe
from xauusd_bot.database.repository import Repository
from xauusd_bot.main import main
from xauusd_bot.parity.live import LIVE_IGNORED, engine_starts, live_log

M1 = Timeframe.M1
FROM, TO = "2026-11-25", "2026-11-26"  # SETUP_DAY is 2026-11-25 (server time)


@pytest.fixture(scope="module")
def history(tmp_path_factory):
    bars, _ = complete_from_m1({M1: setup_history()})
    d = tmp_path_factory.mktemp("history")
    for tf, series in bars.items():
        save_csv(csv_path(d, "XAUUSDm", tf), series)
    end = bars[M1][-1].time
    run = run_backtest(M36Parameters(), bars, SETUP_DAY, end, BacktestConfig(), trading=False)
    return d, run.strategy_log


def live_db(path, strategy_log, drop=lambda t: False):
    """What the live engine writes: the same lines, with the broker server time, in its database."""
    repo = Repository(path)
    repo.add_event("SYSTEM", "ENGINE_START", "XAUUSD bot started")
    for t, category, message in strategy_log:
        if not drop(t):
            repo.add_event(category, "LIFECYCLE" if category == "LIFECYCLE" else "LOG_EVENT", message,
                           server_time=t)
    return repo


def run_cli(tmp_path, monkeypatch, db, data, *extra):
    monkeypatch.setenv("XLS_DB_PATH", str(db))
    monkeypatch.setenv("XLS_ENV_FILE", str(tmp_path / "none.env"))
    out = tmp_path / "report"
    code = main(["live-vs-replay", "--data", str(data), "--from", FROM, "--to", TO, "--output", str(out), *extra])
    return code, out


def test_live_log_reads_strategy_lines_in_the_period(tmp_path, history):
    _, log = history
    repo = live_db(tmp_path / "bot.sqlite3", log)
    lines = live_log(repo, SETUP_DAY, SETUP_DAY + 86400)
    assert len(lines) == len([x for x in log if SETUP_DAY <= x[0] <= SETUP_DAY + 86400]) > 0
    assert lines[0].source.startswith("live:")
    assert live_log(repo, 0, 10) == [] and len(engine_starts(repo)) == 1
    assert {"lifecycle", "order", "risk_preview", "new_bar", "python_only"} <= LIVE_IGNORED


def test_identical_when_the_live_engine_saw_the_same_bars(tmp_path, monkeypatch, history):
    data, log = history
    code, out = run_cli(tmp_path, monkeypatch, tmp_path / "bot.sqlite3", data)
    assert code == 2  # no database yet
    live_db(tmp_path / "bot.sqlite3", log)
    code, out = run_cli(tmp_path, monkeypatch, tmp_path / "bot.sqlite3", data)
    d = json.loads((out / "parity.json").read_text())
    assert code == 0 and d["identical"] and d["labels"] == {"left": "Live", "right": "Replay"}
    assert any(r["kind"] == "sweep" and r["matched"] > 0 for r in d["table"])
    md = (out / "parity_report.md").read_text()
    assert md.startswith("# Live vs Replay consistency") and "| Event kind | Live | Replay |" in md
    assert d["inputs"]["engine_starts_utc"] and d["inputs"]["live_lines_in_period"] > 0


def test_an_engine_outage_shows_as_replay_only_lines(tmp_path, monkeypatch, history):
    data, log = history
    live_db(tmp_path / "bot.sqlite3", log, drop=lambda t: SETUP_START - 1800 <= t <= SETUP_START + 3600)
    code, out = run_cli(tmp_path, monkeypatch, tmp_path / "bot.sqlite3", data)
    d = json.loads((out / "parity.json").read_text())
    assert code == 1 and not d["identical"]
    first = d["first_difference"]
    assert first["status"] == "Replay only" and SETUP_START - 1800 <= first["time"] <= SETUP_START + 3600
    assert first["likely_cause"].startswith("the live log has nothing at that time")
    rows = (out / "differences.csv").read_text().splitlines()
    assert rows[0] == "time,kind,status,live_time,live,replay_time,replay,live_source" and ",Replay only," in rows[1]


def test_no_live_lines_in_the_period(tmp_path, monkeypatch, history):
    data, _ = history
    Repository(tmp_path / "bot.sqlite3").add_event("SYSTEM", "ENGINE_START", "started")
    code, _ = run_cli(tmp_path, monkeypatch, tmp_path / "bot.sqlite3", data)
    assert code == 2
