"""Engine cycle, SQLite snapshot/event store and the shared API (I5 prerequisites)."""

import tempfile
from pathlib import Path

from _helpers import ts
from fastapi.testclient import TestClient

from xauusd_bot.api.server import create_app
from xauusd_bot.config.trading_parameters import M36Parameters
from xauusd_bot.dashboard.client import header_rows
from xauusd_bot.database.repository import Repository
from xauusd_bot.engine.runner import Engine
from xauusd_bot.main import run_check
from xauusd_bot.market.synthetic import SyntheticProvider

END = ts(2026, 11, 25, 12, 30)


def tmp_dir() -> Path:
    return Path(tempfile.mkdtemp())


def make_engine(**params):
    repo = Repository(":memory:")
    return Engine(M36Parameters(**params), SyntheticProvider(end_time=END), repo, data_dir=tmp_dir()), repo


def test_cycle_builds_full_snapshot():
    eng, repo = make_engine()
    snap = eng.cycle(utc_now=END + 59)
    assert snap["connection"]["connected"] is True
    assert snap["data_source"] == "SYNTHETIC"
    assert [t["timeframe"] for t in snap["timeframes"]] == ["M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1", "MN1"]
    assert all(t["ready"] for t in snap["timeframes"])
    assert snap["liquidity"]["count"] == len(snap["liquidity"]["levels"]) > 0
    assert {lv["source"] for lv in snap["liquidity"]["levels"]} >= {"PREVIOUS DAY", "ASIAN"}
    assert snap["tick"]["spread_points"] == 160
    assert snap["parameters"]["changed_from_m36_1"] == {}
    assert repo.latest_snapshot()["snapshot_id"] == snap["snapshot_id"]


def test_events_logged_and_searchable():
    eng, repo = make_engine()
    eng.cycle(utc_now=END + 59)
    names = {e["event"] for e in repo.events(limit=50)}
    assert {"ENGINE_START", "PARAMETERS_M36_1_PARITY", "CONNECTED", "LIQUIDITY_MAP_CHANGED"} <= names
    assert repo.events(category="LIQUIDITY")[0]["detail"]["added"]
    assert repo.events(search="PDH")


def test_changed_parameters_are_logged():
    eng, repo = make_engine(risk_percent=1.0)
    snap = eng.cycle(utc_now=END + 59)
    assert snap["parameters"]["changed_from_m36_1"] == {"risk_percent": {"m36_1": 0.5, "current": 1.0}}
    assert repo.events(search="PARAMETERS_CHANGED_FROM_M36_1")


def test_levels_rebuilt_only_after_five_server_seconds():
    eng, _ = make_engine()
    eng.cycle(utc_now=END)
    first = eng.last_level_build
    eng.cycle(utc_now=END)
    assert eng.last_level_build == first  # same server time: no rebuild


def test_disconnected_snapshot_reports_error():
    class Down(SyntheticProvider):
        def is_connected(self):
            return False

        def connect(self):
            return False

        def last_error(self):
            return "initialize failed: (-10003, 'IPC initialize failed')"

    repo = Repository(":memory:")
    snap = Engine(M36Parameters(), Down(end_time=END), repo, data_dir=tmp_dir()).cycle()
    assert snap["connection"] == {"connected": False, "error": "initialize failed: (-10003, 'IPC initialize failed')",
                                  "terminal": None}
    assert repo.events(category="CONNECTION")[0]["event"] == "DISCONNECTED"


def test_api_serves_same_snapshot_to_every_client():
    eng, repo = make_engine()
    api = TestClient(create_app(repo))
    assert api.get("/api/snapshot").status_code == 503
    snap = eng.cycle(utc_now=END + 59)
    h = api.get("/api/health").json()
    assert h["has_snapshot"] and h["snapshot_id"] == snap["snapshot_id"]
    a = api.get("/api/snapshot").json()
    b = api.get("/api/snapshot").json()
    assert a == b and a["snapshot_id"] == snap["snapshot_id"]
    ev = api.get("/api/events", params={"category": "SYSTEM"}).json()
    assert ev and all(e["category"] == "SYSTEM" for e in ev)
    rows = dict(header_rows(a))
    assert rows["Data source"] == "SYNTHETIC" and rows["Trading mode"].startswith("SIGNAL_ONLY")


def test_api_only_write_endpoint_is_commands():
    app = create_app(Repository(":memory:"))
    writes = {(r.path, m) for r in app.routes for m in getattr(r, "methods", set()) if m not in ("GET", "HEAD")}
    assert writes == {("/api/commands", "POST")}


def test_run_check_on_synthetic_passes():
    report = run_check(SyntheticProvider(end_time=END), M36Parameters())
    assert report["pass"] is True
    assert len(report["timeframes"]) == 9


def test_snapshot_includes_strategy_state():
    eng, _ = make_engine()
    snap = eng.cycle(utc_now=END + 59)
    st = snap["strategy"]
    assert [c["timeframe"] for c in st["candidates"]] == ["M1", "M5", "M15", "M30"]
    assert len(st["timeframe_analysis"]) == 9
    d1 = next(x for x in st["timeframe_analysis"] if x["timeframe"] == "D1")
    assert d1["structure"] == "WAITING"  # never analysed, as in M36.1
    assert st["htf_priority"]["text"].startswith("HTF PRIORITY:")
    assert isinstance(st["sweeps"], list)


def test_engine_runs_many_cycles_on_synthetic_data():
    eng, repo = make_engine()
    for _ in range(3):
        snap = eng.cycle(utc_now=END + 59)
    assert snap["snapshot_id"] == 3 and repo.latest_snapshot()["strategy"]
