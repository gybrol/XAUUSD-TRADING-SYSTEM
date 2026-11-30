"""Phase 15: read-only online preview (Streamlit Community Cloud), no MT5, no trading."""

from __future__ import annotations

from pathlib import Path

from streamlit.testing.v1 import AppTest

from xauusd_bot.dashboard.preview import PREVIEW_REFUSAL, PreviewClient

ROOT = Path(__file__).resolve().parents[2]


def test_preview_client_serves_a_snapshot_and_refuses_every_command():
    c = PreviewClient()
    snap, err = c.snapshot()
    assert err == "" and snap["data_source"] == "SYNTHETIC"
    t = snap["trading"]
    assert t["mode"] == "SIGNAL_ONLY" and t["can_send"] is False and t["enable_auto_trading"] is False
    assert snap["account"]["trade_allowed"] is False  # trading permission reported off as well
    for result in (c.command("APPROVE", "S", volume=1, stop_loss=1, take_profit=1), c.command("PAUSE"),
                   c.stop_all_trading("x"), c.resume_trading("RESUME TRADING")):
        assert result == (False, PREVIEW_REFUSAL)
    assert c.repo.pending_commands() == []  # nothing was even queued
    assert len(c.chart("m5", 50)) == 50 and c.chart("XX") == []
    assert any(e["event"] == "ENGINE_START" for e in c.events(limit=50))
    assert isinstance(c.alerts(), list)


def test_streamlit_cloud_entry_runs_the_dashboard_in_preview_mode(monkeypatch):
    monkeypatch.setenv("XLS_PREVIEW", "0")  # streamlit_app.py sets it to 1; undone after the test
    at = AppTest.from_file(str(ROOT / "streamlit_app.py"), default_timeout=120).run()
    assert not at.exception
    assert any("ONLINE PREVIEW" in e.value for e in at.error)
    assert [b.label for b in at.sidebar.button if b.label == "STOP ALL TRADING"] == []
    assert any("SYNTHETIC DATA" in w.value for w in at.warning)


def test_requirements_for_the_preview_have_no_mt5_or_desktop_packages():
    reqs = (ROOT / "requirements.txt").read_text().lower()
    assert "streamlit" in reqs and "metatrader5" not in reqs and "pyside6" not in reqs
