"""Phase 8: M36.1 vs Python signal parity."""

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
from xauusd_bot.parity.compare import compare_logs, ident, kind_of, normalise
from xauusd_bot.parity.ea_logs import LogLine, mql_to_ts, parse_lifecycle_csv, parse_tester_journal
from xauusd_bot.parity.report import python_log, write_parity_report
from xauusd_bot.strategy.logbook import mql_time

M1 = Timeframe.M1
START, END = SETUP_DAY + 9 * 3600, SETUP_DAY + 13 * 3600


@pytest.fixture(scope="module")
def bars():
    return complete_from_m1({M1: setup_history()})[0]


@pytest.fixture(scope="module")
def py_log(bars):
    return python_log(M36Parameters(), bars, START, END, BacktestConfig())


def journal_line(t: int, msg: str) -> str:
    return f"GH\t0\t21:00:01.123\tXLS M36 (XAUUSDm,M5)\t{mql_time(t, True)}   [XLS M36] {msg}"


def as_ea(lines, shift=1, edit=None):
    """What M36.1 would print for the same events: stamped a second later, without the Python-only line."""
    out = []
    for x in lines:
        if "READY SIGNAL" in x.message:
            continue
        msg = edit(x.message) if edit else x.message
        if msg is not None:
            out.append(LogLine(x.time + shift, msg, "ea"))
    return out


# --- reading M36.1 logs ----------------------------------------------------------------------------

def test_tester_journal_utf16_and_utf8(tmp_path):
    text = "\r\n".join([
        "NO\t0\t21:00:00.000\tTester\tXAUUSDm: history data begins from 2026.10.01",
        journal_line(SETUP_START, "SWEEP_ID=PDH_PERIOD_M5_1 | BEARISH SWEEP above high | PDH @ 101.000"),
        "GH\t0\t21:00:01.200\tXLS M36 (XAUUSDm,M5)\t2026.11.25 10:05:00.250   [XLS M36] LIFECYCLE | x | y | z | w",
        "GH\t0\t21:00:02.000\tXLS M36 (XAUUSDm,M5)\t2026.11.25 10:05:01   XAUUSD MTF Liquidity Sweep EA M36.1 initialized",
    ])
    for enc in ("utf-16", "utf-8"):
        p = tmp_path / f"log_{enc}.log"
        p.write_bytes(text.encode(enc))
        lines = parse_tester_journal(p)
        assert [x.time for x in lines] == [SETUP_START, SETUP_START + 300]  # 10:00 and 10:05, ms dropped
        assert lines[0].message.startswith("SWEEP_ID=PDH") and lines[0].source == f"{p.name}:2"


def test_lifecycle_csv(tmp_path):
    p = tmp_path / "XLS_M36_XAUUSDm_lifecycle.csv"
    p.write_text("2026.11.25 10:04:00;XAUUSDm;SETUP_A;SUPERSEDED;Newer sweep B\nbad line\n", encoding="utf-8")
    [line] = parse_lifecycle_csv(p)
    assert line.time == SETUP_DAY + 10 * 3600 + 240
    assert line.message == "LIFECYCLE | 2026.11.25 10:04:00 | SETUP_A | SUPERSEDED | Newer sweep B"


def test_mql_time_round_trip():
    assert mql_to_ts(mql_time(SETUP_START, True)) == SETUP_START
    assert mql_to_ts("2026.11.25 10:00") == SETUP_START


# --- classification -----------------------------------------------------------------------------

@pytest.mark.parametrize("message, kind", [
    ("SWEEP_ID=PDH_PERIOD_M5_1 | BEARISH SWEEP above high | PDH @ 101.000", "sweep"),
    ("Duplicate timeframe observation suppressed for PDH @ 101.000 (PERIOD_M15 linked to PERIOD_M5)",
     "duplicate_sweep"),
    ("SETUP_ID=S | linked SWEEP_ID=W | Canonical setup started; source PDH @ 101.000", "setup_started"),
    ("SETUP_ID=S | SUPERSEDED by newer sweep event W2", "superseded"),
    ("SETUP_ID=S | SWEEP_ID=W | Chronological displacement confirmed after sweep on M5 | candle x", "displacement"),
    ("SETUP_ID=S | Chronological BEARISH CLOSE BELOW PRIOR RANGE on M5 | candle x | level 98.500", "structure"),
    ("SETUP_ID=S | Chronological FVG formed after linked sweep, displacement and structure on M5 | x", "fvg"),
    ("SETUP_ID=S | Bearish setup FVG invalidated on M1", "fvg_invalidated"),
    ("SETUP_ID=S | FVG rejection confirmed on M5. No order sent in M33 validation build.", "rejection"),
    ("SETUP_ID=S | Setup expired on M5 after 21 bars", "expired"),
    ("SETUP_ID=S | Setup invalidated on M5 by opposite BOS", "invalidated"),
    ("SETUP_ID=S | ORDER REJECTED | 10016", "order"),
    ("SETUP_ID=S | READY SIGNAL SELL | M5 | quality 89/100", "python_only"),
    ("LIFECYCLE | 2026.11.25 10:04:00 | S | EXPIRED | x", "lifecycle"),
    ("Risk preview M5 S | lots 0.13 | RR 2.37", "risk_preview"),
    ("New M5 closed candle at 2026.11.25 10:05", "new_bar"),
    ("UNLINKED MARKET OBSERVATION: Displacement BEARISH on M1", "observation"),
    ("something else", "other"),
])
def test_kind_of(message, kind):
    assert kind_of(message) == kind


def test_normalise_and_ident():
    assert normalise("LIFECYCLE | 2026.11.25 10:04:01 | S | EXPIRED | x") == "LIFECYCLE | S | EXPIRED | x"
    assert ident("SETUP_ID=SETUP_PDH_PERIOD_M5_1 | Setup expired") == "SETUP_PDH_PERIOD_M5_1"
    assert ident("SWEEP_ID=ASIAN HIGH_PERIOD_M1_9 | BEARISH") == "ASIAN HIGH_PERIOD_M1_9"
    assert ident("LIFECYCLE | 2026.11.25 10:04:01 | S | EXPIRED | x") == "S"


# --- comparison -----------------------------------------------------------------------------------

def L(t, m):  # noqa: N802
    return LogLine(t, m, "x")


def test_identical_within_tolerance_and_lifecycle_seconds_ignored():
    ea = [L(100, "SWEEP_ID=A | x"), L(161, "LIFECYCLE | 2026.11.25 10:04:01 | S | EXPIRED | r")]
    py = [L(60, "SWEEP_ID=A | x"), L(120, "LIFECYCLE | 2026.11.25 10:04:00 | S | EXPIRED | r"),
          L(120, "SETUP_ID=S | READY SIGNAL SELL")]
    res = compare_logs(ea, py, 0, 1000, tolerance=90)
    assert res.identical and res.matched == {"sweep": 1, "lifecycle": 1}
    assert dict(res.time_offsets) == {-40: 1, -41: 1}


def test_differences_are_classified():
    ea = [L(100, "SWEEP_ID=A | x"), L(200, "SETUP_ID=S | Setup expired on M5 after 21 bars"),
          L(300, "SWEEP_ID=B | y")]
    py = [L(100, "SWEEP_ID=A | x"), L(260, "SETUP_ID=S | Setup expired on M5 after 22 bars"),
          L(500, "SWEEP_ID=C | z"), L(5000, "SWEEP_ID=D | outside the period")]
    res = compare_logs(ea, py, 0, 1000)
    got = [(d.kind, d.status, d.time) for d in res.differences]
    assert got == [("expired", "text differs", 200), ("sweep", "M36.1 only", 300), ("sweep", "Python only", 500)]
    assert res.first_difference().kind == "expired"
    row = {r["kind"]: r for r in res.table()}["sweep"]
    assert row == {"kind": "sweep", "m36_1": 2, "python": 2, "matched": 1, "text_differs": 0, "m36_1_only": 1,
                   "python_only": 1}


def test_outside_tolerance_is_a_difference():
    res = compare_logs([L(100, "SWEEP_ID=A | x")], [L(400, "SWEEP_ID=A | x")], 0, 1000, tolerance=90)
    assert not res.identical


def test_python_against_itself_is_identical(py_log):
    res = compare_logs(as_ea(py_log), py_log, START, END)
    assert res.identical, res.differences[:3]
    assert res.matched["sweep"] >= 4 and res.matched["rejection"] == 1 and res.matched["expired"] == 1


def test_a_changed_value_and_a_missing_event_are_found(py_log):
    def edit(m):
        if "BEARISH CLOSE BELOW PRIOR RANGE on M5" in m:
            return m.replace("level 98.500", "level 98.400")
        if "Bearish setup FVG invalidated on M1" in m:
            return None
        return m

    res = compare_logs(as_ea(py_log, edit=edit), py_log, START, END)
    got = {(d.kind, d.status) for d in res.differences}
    assert got == {("structure", "text differs"), ("fvg_invalidated", "Python only")}
    assert res.first_difference().kind == "structure"


def test_report_files(py_log, tmp_path):
    res = compare_logs(as_ea(py_log, edit=lambda m: m.replace("level 98.500", "level 98.400")), py_log, START, END)
    d = write_parity_report(res, tmp_path, {"ea_journal": ["x.log"]})
    assert sorted(p.name for p in tmp_path.iterdir()) == ["differences.csv", "parity.json", "parity_report.md"]
    md = (tmp_path / "parity_report.md").read_text()
    assert "## First difference" in md and "level 98.400" in md and "structure lookback" in md
    assert json.loads((tmp_path / "parity.json").read_text())["differences_total"] == d["differences_total"] == 1


# --- replay modes and the event store ------------------------------------------------------------

def test_signal_only_replay_sends_nothing_and_keeps_parameters(bars):
    r = run_backtest(M36Parameters(), bars, START, END, BacktestConfig(), trading=False)
    assert r.order_results == [] and r.broker.deals == [] and r.parameters_changed == {}
    assert any("READY SIGNAL SELL" in m for _, _, m in r.strategy_log)
    assert r.lifecycle_events["EXPIRED"] == 1


def test_all_events_has_no_limit(tmp_path):
    repo = Repository(tmp_path / "x.sqlite3")
    for k in range(1500):
        repo.add_event("SETUP", "LOG_EVENT", f"m{k}")
    rows = repo.all_events(["SETUP"])
    assert len(rows) == 1500 and rows[0]["message"] == "m0"


# --- command ----------------------------------------------------------------------------------------

def write_inputs(tmp_path, py_log, edit=None):
    data = tmp_path / "hist"
    data.mkdir()
    save_csv(csv_path(data, "XAUUSDm", M1), setup_history())
    log = tmp_path / "20261125.log"
    log.write_bytes("\r\n".join(journal_line(x.time, x.message) for x in as_ea(py_log, edit=edit)).encode("utf-16"))
    return data, log


def run_cli(tmp_path, data, *extra):
    return main(["parity", "--data", str(data), "--from", "2026-11-25 09:00", "--to", "2026-11-25 13:00",
                 "--output", str(tmp_path / "out"), *extra])


def test_cli_identical(tmp_path, monkeypatch, py_log):
    monkeypatch.chdir(tmp_path)
    data, log = write_inputs(tmp_path, py_log)
    assert run_cli(tmp_path, data, "--ea-journal", str(log)) == 0
    assert json.loads((tmp_path / "out" / "parity.json").read_text())["identical"] is True


def test_cli_reports_differences(tmp_path, monkeypatch, py_log):
    monkeypatch.chdir(tmp_path)
    data, log = write_inputs(tmp_path, py_log, edit=lambda m: m.replace("level 98.500", "level 98.400"))
    assert run_cli(tmp_path, data, "--ea-journal", str(log)) == 1


def test_cli_lifecycle_csv_only(tmp_path, monkeypatch, py_log):
    monkeypatch.chdir(tmp_path)
    data, _ = write_inputs(tmp_path, py_log)
    csv_file = tmp_path / "XLS_M36_XAUUSDm_lifecycle.csv"
    rows = [x.message.split(" | ", 1)[1] for x in as_ea(py_log) if x.message.startswith("LIFECYCLE | ")]
    csv_file.write_text("\n".join(r.replace(" | ", ";", 0).split(" | ", 1)[0] + ";XAUUSDm;" +
                                  ";".join(r.split(" | ")[1:]) for r in rows) + "\n", encoding="utf-8")
    assert run_cli(tmp_path, data, "--ea-lifecycle", str(csv_file)) == 0
    table = json.loads((tmp_path / "out" / "parity.json").read_text())["table"]
    assert [r["kind"] for r in table] == ["lifecycle"] and table[0]["matched"] >= 4


def test_cli_needs_ea_input_and_tagged_lines(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    data = tmp_path / "hist"
    data.mkdir()
    save_csv(csv_path(data, "XAUUSDm", M1), setup_history())
    assert run_cli(tmp_path, data) == 2
    empty = tmp_path / "empty.log"
    empty.write_text("nothing here\n", encoding="utf-8")
    assert run_cli(tmp_path, data, "--ea-journal", str(empty)) == 2
