"""Phase 13: demo validation report (evidence only, no pass marks)."""

from __future__ import annotations

import csv
import json
from datetime import datetime, timezone

from _trading import Market
from test_execution import AUTO

from xauusd_bot.audit.demo_validation import demo_report, markdown, slippage_points, write_demo_report
from xauusd_bot.database.repository import Repository
from xauusd_bot.execution.modes import TradingMode
from xauusd_bot.execution.stop_control import stop_all_trading
from xauusd_bot.main import main


def traded_market():
    mk = Market(params=AUTO)
    mk.run(mk.executor(TradingMode.FULL_AUTO))
    return mk


def test_executor_stores_the_plan_and_send_time():
    mk = traded_market()
    (o,) = mk.repo.all_orders()
    req = o["request"]
    assert req["planned_entry"] == 97.9 and req["spread_points_at_send"] == 20 and req["point"] == 0.001
    assert isinstance(req["send_ms"], float) and req["send_ms"] >= 0
    assert req["comment"] == "XLS M36 M5"  # what the broker received is unchanged


def test_slippage_sign_is_worse_positive():
    base = {"request": {"planned_entry": 100.0, "point": 0.001}}
    assert slippage_points(base | {"side": "BUY", "price": 100.012}) == 12.0     # paid more
    assert slippage_points(base | {"side": "BUY", "price": 99.995}) == -5.0      # better
    assert slippage_points(base | {"side": "SELL", "price": 99.990}) == 10.0     # received less
    assert slippage_points(base | {"side": "SELL", "price": None}) is None
    assert slippage_points({"side": "SELL", "price": 99.0, "request": {}}) is None  # order from before 0.13.0


def test_report_from_a_traded_demo_run():
    mk = traded_market()
    stop_all_trading(mk.repo, "dashboard", "test")
    mk.repo.add_event("CONNECTION", "DISCONNECTED", "IPC timeout")
    mk.repo.add_event("LIFECYCLE", "EXECUTION_BLOCKED", "LIFECYCLE | t | S1 | EXECUTION_BLOCKED | Spread too wide")
    mk.repo.add_event("LIFECYCLE", "EXECUTION_BLOCKED", "LIFECYCLE | t | S2 | EXECUTION_BLOCKED | Spread too wide")
    mk.repo.save_snapshot({"data_source": "MT5", "app_version": "0.13.0",
                           "account": {"trade_mode_text": "DEMO", "server": "Exness-MT5Trial", "login": 1,
                                       "currency": "USD", "equity": 10_000.0},
                           "trading": {"mode": "FULL_AUTO"}})
    r = demo_report(mk.repo)
    assert r["orders"]["sent"] == 1 and r["orders"]["by_status"] == {"ACCEPTED": 1}
    assert r["orders"]["unknown_outcome"] == [] and r["orders"]["by_mode"] == {"FULL_AUTO": 1}
    q = r["execution_quality"]
    assert q["slippage_points"]["count"] == 1 and q["slippage_points"]["average"] == 0.0  # paper broker fills at bid
    assert q["spread_points_at_send"]["worst"] == 20 and q["accepted_without_plan"] == 0
    assert r["stability"]["Emergency stops"] == 1 and r["stability"]["MT5 disconnections"] == 1
    assert r["execution_blocked"] == {"Spread too wide": 2}
    assert r["account"]["type"] == "DEMO"
    md = markdown(r)
    assert "sets no pass marks" in md and "Orders sent: **1**" in md and "| Slippage (points) | 1 |" in md
    assert "Not a broker connection" not in md
    assert "| V1-V7 | VPS service checks | docs/VPS_SETUP.md |" in md


def test_report_flags_synthetic_or_non_demo_data_and_unknown_outcomes():
    repo = Repository(":memory:")
    oid = repo.begin_order("S1", "M5", "BUY", 0.1, 99.0, 103.0, "FULL_AUTO", {})
    assert oid  # stays SENDING: outcome unknown
    repo.save_snapshot({"data_source": "SYNTHETIC", "account": {"trade_mode_text": "REAL"}})
    r = demo_report(repo)
    assert r["orders"]["unknown_outcome"] == ["S1"]
    md = markdown(r)
    assert "Not a broker connection (SYNTHETIC)" in md and "not DEMO" in md
    assert "Unknown outcome (check these in MT5): S1." in md
    assert "No closed-trade statistics" in md


def test_since_filters_old_records():
    mk = traded_market()
    future = datetime(2100, 1, 1, tzinfo=timezone.utc)
    r = demo_report(mk.repo, future)
    assert r["orders"]["sent"] == 0 and r["period"]["since"] == "2100-01-01" and r["period"]["first_record_utc"] is None


def test_report_files_and_command(tmp_path, monkeypatch, capsys):
    db = tmp_path / "data" / "bot.sqlite3"
    monkeypatch.setenv("XLS_DB_PATH", str(db))
    monkeypatch.setenv("XLS_ENV_FILE", str(tmp_path / "none.env"))
    out = tmp_path / "reports"
    assert main(["demo-report", "--output", str(out)]) == 2  # no database yet
    db.parent.mkdir(parents=True)
    repo = Repository(db)
    repo.begin_order("S1", "M5", "SELL", 0.1, 101.0, 97.0, "MANUAL_APPROVAL", {"planned_entry": 100.0})
    assert main(["demo-report", "--output", str(out), "--since", "2026-01-01"]) == 0
    assert "does not decide readiness" in capsys.readouterr().out
    assert sorted(p.name for p in out.iterdir()) == ["demo_report.json", "demo_report.md", "orders.csv"]
    rows = list(csv.DictReader((out / "orders.csv").open()))
    assert len(rows) == 1 and rows[0]["status"] == "SENDING" and rows[0]["planned_entry"] == "100.0"
    body = json.loads((out / "demo_report.json").read_text())
    assert "order_rows" not in body and body["orders"]["by_mode"] == {"MANUAL_APPROVAL": 1}
    write_demo_report(demo_report(repo), out)  # rewriting is fine
