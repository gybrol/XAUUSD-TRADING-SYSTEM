"""Phase 12: emergency STOP ALL TRADING (brief: 'Implement an emergency STOP ALL TRADING control')."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient
from _trading import Market
from test_execution import AUTO, SETUP, approve

from xauusd_bot.api.server import create_app
from xauusd_bot.audit.alerts import classify
from xauusd_bot.dashboard.client import stop_text, trading_text
from xauusd_bot.database.repository import Repository
from xauusd_bot.execution.modes import TradingMode
from xauusd_bot.execution.stop_control import (
    RESUME_CONFIRMATION,
    is_stopped,
    resume_trading,
    stop_all_trading,
    stop_info,
)
from xauusd_bot.main import main


def events(repo, name):
    return [e for e in repo.events(limit=100, category="EXECUTION") if e["event"] == name]


def test_stop_latch_records_who_and_when_and_logs_once():
    repo = Repository(":memory:")
    assert not is_stopped(repo) and stop_info(repo) is None
    assert stop_all_trading(repo, "command line", "news spike") is True
    assert stop_all_trading(repo, "dashboard") is False  # already stopped: the first stop's details stay
    info = stop_info(repo)
    assert info["source"] == "command line" and info["reason"] == "news spike" and info["since_utc"].endswith("Z")
    (e,) = events(repo, "EMERGENCY_STOP")
    assert "STOP ALL TRADING from command line: news spike" in e["message"]
    assert classify(e) == ("CRITICAL", "STOP ALL TRADING: new orders blocked")


def test_resume_needs_the_exact_confirmation():
    repo = Repository(":memory:")
    stop_all_trading(repo, "dashboard")
    for wrong in (None, "", "yes", "resume"):
        ok, message = resume_trading(repo, "dashboard", wrong)
        assert not ok and "RESUME TRADING" in message and is_stopped(repo)
    assert resume_trading(repo, "dashboard", " resume trading ") == (True, "Trading resumed")
    assert not is_stopped(repo) and stop_info(repo) is None
    (e,) = events(repo, "TRADING_RESUMED")
    assert e["detail"] and classify(e)[0] == "WARNING"
    assert resume_trading(repo, "dashboard", RESUME_CONFIRMATION) == (True, "Trading was not stopped")


def test_stop_survives_an_engine_restart():
    mk = Market(params=AUTO)
    stop_all_trading(mk.repo, "command line")
    ex = mk.executor(TradingMode.FULL_AUTO)  # a fresh executor, as after a restart, on the same database
    mk.run(ex)
    assert ex.paused and mk.broker.sent == []
    st = ex.status(mk.account, mk.terminal)
    assert st["can_send"] is False and "EMERGENCY STOP is on: all new orders are blocked" in st["blockers"]
    assert st["stop"]["source"] == "command line"


def test_stop_cancels_an_approved_trade_and_resume_needs_a_new_approval():
    clock = [1000.0]
    mk = Market(params=AUTO)
    ex = mk.executor(TradingMode.MANUAL_APPROVAL, clock=lambda: clock[0])
    mk.run(ex)
    stop_all_trading(mk.repo, "dashboard")  # the API sets the latch first ...
    approve(mk)                              # ... an approval sent at the same moment ...
    mk.repo.add_command("PAUSE")             # ... and the queued STOP command
    mk.run(ex)
    assert mk.broker.sent == [] and ex.proposal.approved_utc is None  # still shown, no longer approved
    assert any(e == "APPROVAL_CANCELLED" for _, e, _ in mk.sc.events)
    mk.repo.add_command("RESUME", payload={"confirm": RESUME_CONFIRMATION})
    mk.run(ex)
    assert not ex.paused and mk.broker.sent == [] and ex.proposal.setup_id == SETUP
    assert ex.proposal.approved_utc is None  # the old approval does not come back
    approve(mk)
    mk.run(ex)
    assert len(mk.broker.sent) == 1


def test_api_stop_takes_effect_without_the_engine_and_resume_carries_the_confirmation():
    repo = Repository(":memory:")
    client = TestClient(create_app(repo))
    r = client.post("/api/commands", json={"kind": "PAUSE", "reason": "test"})
    assert r.status_code == 200 and is_stopped(repo)  # no engine cycle has run
    assert stop_info(repo)["source"] == "dashboard"
    r = client.post("/api/commands", json={"kind": "RESUME", "confirm": "RESUME TRADING"})
    assert json.loads(repo.command(r.json()["command_id"])["payload"]) == {"confirm": "RESUME TRADING"}
    assert is_stopped(repo)  # resume only happens when the engine answers the command


def test_command_line_stop_and_resume(tmp_path, monkeypatch, capsys):
    db = tmp_path / "data" / "bot.sqlite3"
    monkeypatch.setenv("XLS_DB_PATH", str(db))
    monkeypatch.setenv("XLS_ENV_FILE", str(tmp_path / "none.env"))
    assert main(["stop-trading", "--reason", "VPS check"]) == 0
    assert "STOP ALL TRADING is now ON" in capsys.readouterr().out
    assert is_stopped(Repository(db)) and stop_info(Repository(db))["reason"] == "VPS check"
    assert main(["stop-trading"]) == 0 and "already ON" in capsys.readouterr().out
    assert main(["resume-trading"]) == 1 and is_stopped(Repository(db))
    assert main(["resume-trading", "--confirm"]) == 0 and not is_stopped(Repository(db))
    assert main(["resume-trading"]) == 0 and "not stopped" in capsys.readouterr().out


def test_dashboard_banner_text():
    snap = {"trading": {"mode": "FULL_AUTO", "paused": True,
                        "stop": {"since_utc": "2026-11-30T01:00:00Z", "source": "dashboard", "reason": "news"}}}
    text = stop_text(snap)
    assert text.startswith("ALL TRADING STOPPED since 2026-11-30T01:00:00Z (from dashboard: news)")
    assert "keep their stop loss and take profit" in text and trading_text(snap).endswith("| STOPPED")
    assert stop_text({"trading": {"paused": False}}) is None and stop_text({}) is None
