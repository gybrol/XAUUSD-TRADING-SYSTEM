"""``xauusd-bot service``: keeps the engine running on the VPS.

* Starts the engine as a child process and restarts it if it exits, with a growing pause
  (5 s doubling to 5 min; back to 5 s after 10 minutes of healthy running).
* Watchdog: if the engine is alive but its snapshot is older than XLS_WATCHDOG_SECONDS
  (default 120) after a start-up grace period, it is treated as hung and restarted.
* Stop: ``xauusd-bot stop`` (or the stop script) writes ``service.stop``. The supervisor
  asks the engine to stop by writing ``engine.stop``; the engine finishes its current cycle
  and exits. Only if it has not exited after 30 s is it terminated.
* Database backup every XLS_BACKUP_EVERY_HOURS (default 24) and optional Telegram alerts.
* Writes ``service_status.json`` every loop for the health check and the dashboards.

A hard stop never leaves a duplicate order behind: an order whose outcome is unknown is
recorded as SENDING before it is sent and blocks every further attempt for that setup.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from ..config.settings import AppSettings
from ..database.repository import Repository
from .backup import backup_database, last_backup_age

log = logging.getLogger(__name__)

SERVICE_STOP = "service.stop"
ENGINE_STOP = "engine.stop"
STATUS_FILE = "service_status.json"
MIN_BACKOFF, MAX_BACKOFF, HEALTHY_RUN = 5.0, 300.0, 600.0
STARTUP_GRACE = 180.0
STOP_TIMEOUT = 30.0


class Child(Protocol):
    pid: int

    def poll(self) -> int | None: ...

    def wait(self, timeout: float | None = None) -> int: ...

    def terminate(self) -> None: ...

    def kill(self) -> None: ...


def spawn_engine(extra_args: list[str]) -> Child:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    return subprocess.Popen([sys.executable, "-m", "xauusd_bot", "engine", *extra_args], creationflags=flags)


def _iso(ts: float | None) -> str | None:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds") if ts else None


@dataclass
class SupervisorState:
    started: float = 0.0
    child_started: float = 0.0
    restarts: int = 0
    backoff: float = MIN_BACKOFF
    next_start: float = 0.0
    last_exit_code: int | None = None
    last_exit_reason: str = ""
    last_backup: float | None = None
    history: list[dict[str, Any]] = field(default_factory=list)


class Supervisor:
    def __init__(self, settings: AppSettings, repo: Repository, spawn: Callable[[], Child],
                 clock: Callable[[], float] = time.time, notifier=None,
                 backup: Callable[[], Path] | None = None):
        self.settings = settings
        self.repo = repo
        self.spawn = spawn
        self.clock = clock
        self.notifier = notifier
        self.backup = backup or (lambda: backup_database(settings.db_path, settings.backup_dir,
                                                         settings.backup_keep_days))
        self.data_dir = settings.data_dir
        self.child: Child | None = None
        self.st = SupervisorState(started=clock())
        age = last_backup_age(settings.backup_dir, clock())
        self.st.last_backup = None if age is None else clock() - age

    # files ------------------------------------------------------------------
    def path(self, name: str) -> Path:
        return self.data_dir / name

    def stop_requested(self) -> bool:
        return self.path(SERVICE_STOP).exists()

    # one loop iteration ------------------------------------------------------
    def step(self) -> None:
        now = self.clock()
        if self.child is not None:
            code = self.child.poll()
            if code is not None:
                self._child_ended(code, "exited", now)
            elif self._hung(now):
                self._event("WATCHDOG_RESTART", f"Engine snapshot older than {self.settings.watchdog_seconds} s; "
                            "restarting the engine")
                self._stop_child("hung", now)
        if self.child is None and now >= self.st.next_start:
            self._start_child(now)
        self._maybe_backup(now)
        if self.notifier is not None:
            try:
                self.notifier.poll()
            except Exception:  # alerts must never stop the service
                log.exception("alert notifier failed")
        self.write_status(now)

    def _start_child(self, now: float) -> None:
        self.path(ENGINE_STOP).unlink(missing_ok=True)
        self.child = self.spawn()
        self.st.child_started = now
        self._event("ENGINE_SPAWNED", f"Engine process {self.child.pid} started (restart {self.st.restarts})")

    def _child_ended(self, code: int, reason: str, now: float) -> None:
        ran = now - self.st.child_started
        self.child = None
        self.st.last_exit_code, self.st.last_exit_reason = code, reason
        self.st.history = (self.st.history + [{"ended_utc": _iso(now), "code": code, "reason": reason,
                                               "ran_seconds": round(ran)}])[-20:]
        if code == 3:  # another engine holds the lock: retrying fast would only spam the log
            self.st.backoff = MAX_BACKOFF
        elif ran >= HEALTHY_RUN:
            self.st.backoff = MIN_BACKOFF
        if reason == "service stop":
            self._event("ENGINE_STOPPED", f"Engine stopped by the service (code {code})")
            return
        self.st.restarts += 1
        self.st.next_start = now + self.st.backoff
        self._event("ENGINE_EXITED", f"Engine {reason} with code {code} after {ran:.0f} s; restart in "
                    f"{self.st.backoff:.0f} s", level=logging.WARNING)
        self.st.backoff = min(MAX_BACKOFF, self.st.backoff * 2)

    def _hung(self, now: float) -> bool:
        if now - self.st.child_started < STARTUP_GRACE:
            return False
        snap = self.repo.latest_snapshot()
        if not snap or not snap.get("created_utc"):
            return True
        return now - datetime.fromisoformat(snap["created_utc"]).timestamp() > self.settings.watchdog_seconds

    def _stop_child(self, reason: str, now: float, wait=time.sleep) -> None:
        child = self.child
        if child is None:
            return
        self.path(ENGINE_STOP).write_text(reason, encoding="utf-8")
        deadline = time.monotonic() + (0 if reason == "hung" else STOP_TIMEOUT)
        while child.poll() is None and time.monotonic() < deadline:
            wait(0.5)
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(10)
            except Exception:
                child.kill()
        code = child.poll()
        self._child_ended(code if code is not None else -1, reason, now)

    def _maybe_backup(self, now: float) -> None:
        due = self.st.last_backup is None or now - self.st.last_backup >= self.settings.backup_every_hours * 3600
        if not due or not self.settings.db_path.exists():
            return
        self.st.last_backup = now  # also on failure, so a broken disk is not hammered every 5 s
        try:
            target = self.backup()
            self._event("BACKUP_DONE", f"Database backed up to {target}")
        except Exception as exc:
            self._event("BACKUP_FAILED", f"Database backup failed: {exc}", level=logging.ERROR)

    def shutdown(self) -> None:
        self._event("SERVICE_STOP", "Service stopping")
        self._stop_child("service stop", self.clock())
        self.path(SERVICE_STOP).unlink(missing_ok=True)
        self.write_status(self.clock(), running=False)

    def run(self, poll_seconds: float = 5.0, sleep=time.sleep) -> int:
        self.path(SERVICE_STOP).unlink(missing_ok=True)
        self._event("SERVICE_START", f"Service started (pid {os.getpid()})")
        try:
            while not self.stop_requested():
                self.step()
                sleep(poll_seconds)
        except KeyboardInterrupt:
            pass
        finally:
            self.shutdown()
        return 0

    # reporting ---------------------------------------------------------------
    def status(self, now: float, running: bool = True) -> dict[str, Any]:
        return {
            "running": running,
            "pid": os.getpid(),
            "heartbeat_utc": _iso(now),
            "service_started_utc": _iso(self.st.started),
            "engine_pid": self.child.pid if self.child else None,
            "engine_started_utc": _iso(self.st.child_started) if self.child else None,
            "next_engine_start_utc": None if self.child else _iso(self.st.next_start),
            "restarts": self.st.restarts,
            "last_exit_code": self.st.last_exit_code,
            "last_exit_reason": self.st.last_exit_reason,
            "last_backup_utc": _iso(self.st.last_backup),
            "recent_exits": self.st.history,
        }

    def write_status(self, now: float, running: bool = True) -> None:
        tmp = self.path(STATUS_FILE + ".tmp")
        tmp.write_text(json.dumps(self.status(now, running), indent=2), encoding="utf-8")
        os.replace(tmp, self.path(STATUS_FILE))

    def _event(self, event: str, message: str, level: int = logging.INFO) -> None:
        log.log(level, message)
        self.repo.add_event("SERVICE", event, message)


def read_status(data_dir: Path) -> dict[str, Any] | None:
    p = Path(data_dir) / STATUS_FILE
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def request_stop(data_dir: Path) -> Path:
    p = Path(data_dir) / SERVICE_STOP
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("stop", encoding="utf-8")
    return p
