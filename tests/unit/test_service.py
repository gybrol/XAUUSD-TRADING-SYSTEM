"""Phase 7: settings file, single instance, backups, health, alerts, supervisor, CLI."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

import pytest

from xauusd_bot.audit.alerts import classify
from xauusd_bot.config.settings import AppSettings
from xauusd_bot.database.repository import Repository
from xauusd_bot.main import _watch_stop_file, main
from xauusd_bot.service import supervisor as sv
from xauusd_bot.service.backup import backup_database, backups, last_backup_age
from xauusd_bot.service.envfile import load_env_file, parse_env_file
from xauusd_bot.service.health import exit_code, health_report
from xauusd_bot.service.instance_lock import AlreadyRunning, InstanceLock
from xauusd_bot.service.notify import FLAG, MAX_PER_MINUTE, AlertNotifier

NOW = 1_795_600_000.0


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def settings(tmp_path: Path, **kw) -> AppSettings:
    return AppSettings(db_path=tmp_path / "data" / "bot.sqlite3", backup_dir=tmp_path / "data" / "backups", **kw)


def snapshot(created: float, connected=True, paused=False, guard_ok=True, source="MT5") -> dict:
    return {"snapshot_id": 7, "created_utc": iso(created), "app_version": "0.7.0", "data_source": source,
            "connection": {"connected": connected, "error": "" if connected else "IPC timeout"},
            "account": {"trade_mode_text": "DEMO", "equity": 10_000.0, "currency": "USD"},
            "trading": {"mode": "SIGNAL_ONLY", "can_send": False, "paused": paused},
            "daily_guard": {"ok": guard_ok, "reason": "" if guard_ok else "DAILY LOSS LIMIT REACHED"}}


# --- settings file -------------------------------------------------------------------------------

def test_parse_env_file():
    text = ("# comment\n\nXLS_SYMBOL=XAUUSDm\nexport XLS_API_PORT = 8770\nXLS_MT5_PATH=C:\\Program Files\\MT5\\t.exe\n"
            "XLS_API_TOKEN=\"a b # c\"\nXLS_TRADING_MODE=SIGNAL_ONLY # safe default\nXLS_MT5_LOGIN=\n")
    assert parse_env_file(text) == {"XLS_SYMBOL": "XAUUSDm", "XLS_API_PORT": "8770",
                                    "XLS_MT5_PATH": "C:\\Program Files\\MT5\\t.exe", "XLS_API_TOKEN": "a b # c",
                                    "XLS_TRADING_MODE": "SIGNAL_ONLY", "XLS_MT5_LOGIN": ""}
    with pytest.raises(ValueError, match="line 1"):
        parse_env_file("not a setting")
    with pytest.raises(ValueError, match="invalid name"):
        parse_env_file("BAD-NAME=1")


def test_environment_wins_over_the_file(tmp_path):
    f = tmp_path / "xls.env"
    f.write_text("XLS_SYMBOL=FROMFILE\nXLS_API_PORT=9000\nXLS_DB_PATH=x.db\n", encoding="utf-8")
    env = {"XLS_SYMBOL": "FROMENV", "XLS_DB_PATH": "  "}
    assert sorted(load_env_file(f, env)) == ["XLS_API_PORT", "XLS_DB_PATH"]
    assert env["XLS_SYMBOL"] == "FROMENV" and env["XLS_API_PORT"] == "9000" and env["XLS_DB_PATH"] == "x.db"
    assert load_env_file(tmp_path / "missing.env", {}) == []


def test_env_file_named_by_variable(tmp_path):
    f = tmp_path / "other.env"
    f.write_text("XLS_SYMBOL=GOLD\n", encoding="utf-8")
    env = {"XLS_ENV_FILE": str(f)}
    load_env_file(environ=env)
    assert env["XLS_SYMBOL"] == "GOLD"


def test_example_settings_file_parses_to_safe_defaults():
    values = parse_env_file(Path("xls.env.example").read_text(encoding="utf-8"))
    s = AppSettings.from_env(values)
    assert s.trading_mode == "SIGNAL_ONLY" and s.allow_setup_reentry is False
    assert s.api_host == "127.0.0.1" and s.telegram_bot_token is None and s.mt5_password is None


def test_new_settings_and_redaction():
    s = AppSettings.from_env({"XLS_TELEGRAM_BOT_TOKEN": "123:abc", "XLS_TELEGRAM_CHAT_ID": "42",
                              "XLS_TELEGRAM_SEVERITIES": "critical, action", "XLS_WATCHDOG_SECONDS": "90",
                              "XLS_BACKUP_EVERY_HOURS": "6", "XLS_DB_PATH": "d/bot.db"})
    assert s.telegram_severities == ("CRITICAL", "ACTION") and s.watchdog_seconds == 90
    assert s.backup_every_hours == 6.0 and s.data_dir == Path("d")
    assert s.redacted()["telegram_bot_token"] == "***"


# --- single instance -----------------------------------------------------------------------------

def test_instance_lock(tmp_path):
    path = tmp_path / "engine.lock"
    first = InstanceLock(path).acquire()
    with pytest.raises(AlreadyRunning, match="pid"):
        InstanceLock(path).acquire()
    first.release()
    with InstanceLock(path):
        pass


def test_engine_refuses_to_start_twice(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XLS_DB_PATH", str(tmp_path / "data" / "bot.sqlite3"))
    with InstanceLock(tmp_path / "data" / "engine.lock"):
        assert main(["engine", "--synthetic", "--no-api"]) == 3


def test_engine_stops_when_the_stop_file_appears(tmp_path):
    stop = threading.Event()
    f = tmp_path / "engine.stop"
    t = threading.Thread(target=_watch_stop_file, args=(f, stop, 0.01))
    t.start()
    f.write_text("x")
    t.join(2)
    assert stop.is_set() and not t.is_alive()


# --- backups -------------------------------------------------------------------------------------

def test_backup_is_a_readable_copy_and_old_ones_are_pruned(tmp_path):
    s = settings(tmp_path)
    repo = Repository(s.db_path)
    repo.add_event("SYSTEM", "X", "hello")
    first = backup_database(s.db_path, s.backup_dir, keep_days=14, now=NOW - 20 * 86400)
    import os
    os.utime(first, (NOW - 20 * 86400, NOW - 20 * 86400))
    second = backup_database(s.db_path, s.backup_dir, keep_days=14, now=NOW)
    assert backups(s.backup_dir) == [second]  # 20-day-old copy removed
    rows = sqlite3.connect(second).execute("SELECT message FROM events").fetchall()
    assert ("hello",) in rows
    assert last_backup_age(s.backup_dir) < 60


def test_newest_backup_is_never_pruned(tmp_path):
    s = settings(tmp_path)
    Repository(s.db_path)
    only = backup_database(s.db_path, s.backup_dir, keep_days=14)
    import os
    os.utime(only, (NOW - 99 * 86400, NOW - 99 * 86400))
    from xauusd_bot.service.backup import prune_backups
    assert prune_backups(s.backup_dir, 14, NOW) == [] and only.exists()


# --- health --------------------------------------------------------------------------------------

def healthy(tmp_path):
    s = settings(tmp_path)
    repo = Repository(s.db_path)
    backup_database(s.db_path, s.backup_dir)
    return s, repo


def status_of(report, name):
    return next(c["status"] for c in report["checks"] if c["check"] == name)


def test_health_ok(tmp_path):
    s, repo = healthy(tmp_path)
    import time
    repo.save_snapshot(snapshot(time.time() - 2))
    r = health_report(s, repo)
    assert r["status"] == "OK" and exit_code(r) == 0, r


def test_health_critical_when_snapshot_is_stale_or_missing(tmp_path):
    s, repo = healthy(tmp_path)
    r = health_report(s, repo, now=NOW)
    assert status_of(r, "engine") == "CRITICAL" and exit_code(r) == 2
    repo.save_snapshot(snapshot(NOW - 300))
    assert status_of(health_report(s, repo, now=NOW), "engine") == "CRITICAL"


def test_health_flags_disconnection_pause_guard_and_synthetic(tmp_path):
    s, repo = healthy(tmp_path)
    import time
    repo.save_snapshot(snapshot(time.time(), connected=False, paused=True, guard_ok=False, source="SYNTHETIC"))
    r = health_report(s, repo)
    assert status_of(r, "mt5") == "CRITICAL"
    assert status_of(r, "paused") == "WARNING" and status_of(r, "daily_guard") == "WARNING"
    assert status_of(r, "data") == "WARNING"


def test_health_warns_without_recent_backup(tmp_path):
    s = settings(tmp_path)
    repo = Repository(s.db_path)
    import time
    repo.save_snapshot(snapshot(time.time()))
    r = health_report(s, repo)
    assert status_of(r, "backup") == "WARNING" and exit_code(r) == 1


# --- alerts --------------------------------------------------------------------------------------

def test_service_events_are_alerts():
    assert classify({"category": "SERVICE", "event": "WATCHDOG_RESTART", "message": ""})[0] == "CRITICAL"
    assert classify({"category": "SERVICE", "event": "ENGINE_EXITED", "message": ""})[0] == "CRITICAL"
    assert classify({"category": "SERVICE", "event": "ENGINE_STOPPED", "message": ""}) is None


def test_notifier_skips_history_and_sends_new_alerts(tmp_path):
    repo = Repository(tmp_path / "bot.sqlite3")
    repo.add_event("CONNECTION", "DISCONNECTED", "old news")
    sent: list[str] = []
    n = AlertNotifier(repo, lambda t: sent.append(t) or True, ("CRITICAL", "ACTION"))
    assert n.poll() == 0 and sent == []
    repo.add_event("CONNECTION", "CONNECTED", "back (INFO, filtered out)")
    repo.add_event("CONNECTION", "DISCONNECTED", "IPC timeout")
    repo.add_event("EXECUTION", "APPROVAL_REQUESTED", "SELL 0.12 waiting")
    assert n.poll() == 2
    assert "CRITICAL: MT5 disconnected" in sent[0] and "IPC timeout" in sent[0]
    assert "ACTION: Approval needed" in sent[1]
    assert n.poll() == 0
    assert int(repo.get_flag(FLAG)) == repo.max_event_id()


def test_notifier_retries_after_a_failed_send(tmp_path):
    repo = Repository(tmp_path / "bot.sqlite3")
    ok = {"value": False}
    sent: list[str] = []

    def send(text):
        if ok["value"]:
            sent.append(text)
        return ok["value"]

    n = AlertNotifier(repo, send, ("CRITICAL",))
    repo.add_event("SYSTEM", "CYCLE_ERROR", "boom")
    assert n.poll() == 0
    ok["value"] = True
    assert n.poll() == 1 and "boom" in sent[0]


def test_notifier_rate_limit_summarises_the_rest(tmp_path):
    repo = Repository(tmp_path / "bot.sqlite3")
    sent: list[str] = []
    n = AlertNotifier(repo, lambda t: sent.append(t) or True, ("CRITICAL",), clock=lambda: NOW)
    for k in range(MAX_PER_MINUTE + 5):
        repo.add_event("SYSTEM", "CYCLE_ERROR", f"error {k}")
    assert n.poll() == MAX_PER_MINUTE
    assert "6 more alerts: Engine error x6" in sent[-1]


def test_notifier_does_not_skip_alerts_after_a_long_gap(tmp_path):
    repo = Repository(tmp_path / "bot.sqlite3")
    sent: list[str] = []
    n = AlertNotifier(repo, lambda t: sent.append(t) or True, ("CRITICAL",), clock=lambda: NOW)
    repo.add_event("SYSTEM", "CYCLE_ERROR", "first error")
    for k in range(600):
        repo.add_event("CONNECTION", "CONNECTED", f"info {k}")  # filtered out, but fills the window
    n.poll()
    assert any("first error" in t for t in sent)


def test_telegram_sender_hides_the_token_in_logs(monkeypatch, caplog):
    import requests

    from xauusd_bot.service.notify import telegram_sender

    def boom(*a, **k):
        raise requests.ConnectionError("https://api.telegram.org/botSECRET/sendMessage unreachable")

    monkeypatch.setattr(requests, "post", boom)
    assert telegram_sender("SECRET", "1")("hi") is False
    assert "SECRET" not in caplog.text


# --- supervisor ----------------------------------------------------------------------------------

class FakeChild:
    count = 0

    def __init__(self):
        FakeChild.count += 1
        self.pid = 1000 + FakeChild.count
        self.code: int | None = None
        self.terminated = False

    def poll(self):
        return self.code

    def wait(self, timeout=None):
        return self.code

    def terminate(self):
        self.terminated = True
        self.code = 1

    def kill(self):
        self.code = -9


class Clock:
    def __init__(self, t=NOW):
        self.t = t

    def __call__(self):
        return self.t


def make_supervisor(tmp_path, **kw):
    s = settings(tmp_path, **kw)
    repo = Repository(s.db_path)
    clock = Clock()
    children: list[FakeChild] = []

    def spawn():
        children.append(FakeChild())
        return children[-1]

    backups_taken: list[float] = []
    sup = sv.Supervisor(s, repo, spawn, clock=clock, backup=lambda: backups_taken.append(clock()) or Path("b"))
    return sup, clock, children, repo, backups_taken


def test_supervisor_restarts_with_growing_pause(tmp_path):
    sup, clock, children, repo, _ = make_supervisor(tmp_path)
    sup.step()
    assert len(children) == 1
    children[0].code = 1
    clock.t += 30
    sup.step()  # exit noticed: restart after 5 s
    assert sup.child is None and len(children) == 1
    clock.t += 5
    sup.step()
    assert len(children) == 2
    children[1].code = 1
    clock.t += 30
    sup.step()
    clock.t += 9
    sup.step()
    assert len(children) == 2  # second pause is 10 s
    clock.t += 1
    sup.step()
    assert len(children) == 3 and sup.st.restarts == 2
    events = [e["event"] for e in repo.events(category="SERVICE")]
    assert events.count("ENGINE_EXITED") == 2 and events.count("ENGINE_SPAWNED") == 3


def test_pause_resets_after_a_healthy_run_and_is_long_when_locked(tmp_path):
    sup, clock, children, _, _ = make_supervisor(tmp_path)
    sup.st.backoff = 160
    sup.step()
    children[0].code = 1
    clock.t += sv.HEALTHY_RUN + 1
    sup.step()
    assert sup.st.next_start == clock.t + sv.MIN_BACKOFF
    clock.t += sv.MIN_BACKOFF
    sup.step()
    children[1].code = 3  # another engine holds the lock
    clock.t += 1
    sup.step()
    assert sup.st.next_start == clock.t + sv.MAX_BACKOFF


def test_watchdog_restarts_a_hung_engine(tmp_path):
    sup, clock, children, repo, _ = make_supervisor(tmp_path, watchdog_seconds=120)
    sup.step()
    repo.save_snapshot(snapshot(clock.t))
    clock.t += sv.STARTUP_GRACE + 10  # snapshot now 190 s old
    sup.step()
    assert children[0].terminated and sup.child is None
    assert sup.st.last_exit_reason == "hung"
    assert "WATCHDOG_RESTART" in [e["event"] for e in repo.events(category="SERVICE")]


def test_watchdog_leaves_a_fresh_engine_alone(tmp_path):
    sup, clock, children, repo, _ = make_supervisor(tmp_path)
    sup.step()
    clock.t += sv.STARTUP_GRACE + 10
    repo.save_snapshot(snapshot(clock.t - 3))
    sup.step()
    assert not children[0].terminated and sup.child is children[0]


def test_clean_stop_asks_the_engine_first(tmp_path):
    sup, clock, children, repo, _ = make_supervisor(tmp_path)
    sup.step()
    child = children[0]
    seen = {}

    def engine_reacts(_):
        seen["stop_file"] = (sup.data_dir / sv.ENGINE_STOP).exists()
        child.code = 0

    sup._stop_child("service stop", clock(), wait=engine_reacts)
    assert seen["stop_file"] and not child.terminated and sup.child is None
    assert repo.events(category="SERVICE")[0]["event"] == "ENGINE_STOPPED"


def test_run_until_stop_file_and_status_file(tmp_path):
    sup, clock, children, _, _ = make_supervisor(tmp_path)
    calls = {"n": 0}

    def sleep(_):
        calls["n"] += 1
        if calls["n"] == 2:
            sv.request_stop(sup.data_dir)
            children[0].code = 0  # the engine obeys engine.stop

    assert sup.run(sleep=sleep) == 0
    status = sv.read_status(sup.data_dir)
    assert status["running"] is False and status["restarts"] == 0
    assert not (sup.data_dir / sv.SERVICE_STOP).exists()


def test_backup_runs_when_due(tmp_path):
    sup, clock, _, _, taken = make_supervisor(tmp_path, backup_every_hours=24)
    sup.step()
    clock.t += 3600
    sup.step()
    assert len(taken) == 1
    clock.t += 24 * 3600
    sup.step()
    assert len(taken) == 2
    status = json.loads((sup.data_dir / sv.STATUS_FILE).read_text())
    assert status["last_backup_utc"] and status["engine_pid"] == 1000 + FakeChild.count


def test_notifier_failure_does_not_stop_the_service(tmp_path):
    sup, _, children, _, _ = make_supervisor(tmp_path)

    class Broken:
        def poll(self):
            raise RuntimeError("telegram down")

    sup.notifier = Broken()
    sup.step()
    assert sup.child is children[0]


# --- CLI -------------------------------------------------------------------------------------------

def test_cli_health_backup_and_stop(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "xls.env").write_text("XLS_DB_PATH=data/bot.sqlite3\n", encoding="utf-8")
    monkeypatch.delenv("XLS_DB_PATH", raising=False)
    assert main(["health"]) == 2  # no database yet
    Repository(tmp_path / "data" / "bot.sqlite3")
    assert main(["backup"]) == 0
    assert len(backups(tmp_path / "data" / "backups")) == 1
    assert main(["health", "--json"]) == 2  # no snapshot: engine never ran
    out = capsys.readouterr().out
    assert '"status": "CRITICAL"' in out
    assert main(["stop"]) == 0 and (tmp_path / "data" / sv.SERVICE_STOP).exists()


def test_deploy_scripts_present_and_never_enable_trading():
    scripts = sorted(p.name for p in Path("deploy/windows").glob("*.ps1"))
    assert scripts == ["common.ps1", "install.ps1", "register_tasks.ps1", "resume_trading.ps1", "start.ps1",
                       "status.ps1", "stop.ps1", "stop_trading.ps1", "uninstall.ps1"]
    text = "".join(p.read_text(encoding="utf-8") for p in Path("deploy/windows").glob("*.ps1"))
    assert "FULL_AUTO" not in text and "enable_auto_trading" not in text
