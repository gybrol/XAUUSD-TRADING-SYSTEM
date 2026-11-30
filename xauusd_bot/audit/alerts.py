"""Which logged events are alerts, and how serious they are.

Alerts are not a second log: they are the subset of the event log a person should notice
(new READY setups, approvals needed, orders, blocks, disconnections, errors). Both
dashboards poll ``/api/alerts`` with the last ID they have seen; the desktop app shows a
tray notification and the web app a toast for each new one.
"""

from __future__ import annotations

from typing import Any

CRITICAL, WARNING, ACTION, SUCCESS, INFO = "CRITICAL", "WARNING", "ACTION", "SUCCESS", "INFO"

# (category, event) -> (severity, title)
RULES: dict[tuple[str, str], tuple[str, str]] = {
    ("EXECUTION", "APPROVAL_REQUESTED"): (ACTION, "Approval needed"),
    ("EXECUTION", "APPROVAL_EXPIRED"): (WARNING, "Approval expired"),
    ("EXECUTION", "APPROVAL_CANCELLED"): (WARNING, "Approval cancelled"),
    ("LIFECYCLE", "ORDER_ACCEPTED"): (SUCCESS, "Order accepted"),
    ("LIFECYCLE", "ORDER_REJECTED"): (WARNING, "Order rejected by broker"),
    ("LIFECYCLE", "ORDER_OUTCOME_UNKNOWN"): (CRITICAL, "Order outcome unknown - check MT5"),
    ("LIFECYCLE", "EXECUTION_BLOCKED"): (WARNING, "Execution blocked"),
    ("LIFECYCLE", "EXTERNAL_EXPOSURE_DETECTED_OR_CHANGED"): (WARNING, "Manual / other-EA exposure changed"),
    ("RISK", "DAILY_GUARD_BLOCKED"): (CRITICAL, "Daily guard: trading blocked"),
    ("RISK", "DAILY_GUARD_CLEARED"): (INFO, "Daily guard cleared"),
    ("CONNECTION", "DISCONNECTED"): (CRITICAL, "MT5 disconnected"),
    ("CONNECTION", "CONNECTED"): (INFO, "MT5 connected"),
    ("SYSTEM", "CYCLE_ERROR"): (CRITICAL, "Engine error"),
    ("SYSTEM", "ENGINE_START"): (INFO, "Engine started"),
    ("SYSTEM", "ENGINE_STOP"): (WARNING, "Engine stopped"),
    ("EXECUTION", "EMERGENCY_STOP"): (CRITICAL, "STOP ALL TRADING: new orders blocked"),
    ("EXECUTION", "TRADING_RESUMED"): (WARNING, "Trading resumed after an emergency stop"),
    ("EXECUTION", "COMMAND_RESUME_REFUSED"): (WARNING, "Resume refused"),
    ("SERVICE", "WATCHDOG_RESTART"): (CRITICAL, "Engine hung - restarted by the service"),
    ("SERVICE", "ENGINE_EXITED"): (CRITICAL, "Engine process ended - service will restart it"),
    ("SERVICE", "BACKUP_FAILED"): (WARNING, "Database backup failed"),
    ("SERVICE", "SERVICE_START"): (INFO, "Service started"),
    ("SERVICE", "SERVICE_STOP"): (WARNING, "Service stopping"),
}
CATEGORIES = sorted({c for c, _ in RULES} | {"SETUP"})


def classify(event: dict[str, Any]) -> tuple[str, str] | None:
    key = (event["category"], event["event"])
    if key in RULES:
        return RULES[key]
    if event["category"] == "SETUP" and "READY SIGNAL" in event["message"]:
        return ACTION, "READY setup"
    if event["category"] == "SETUP" and " EXECUTED | " in event["message"]:
        return SUCCESS, "Trade executed"
    return None


def alerts_from_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for e in events:
        c = classify(e)
        if c:
            out.append({"id": e["id"], "created_utc": e["created_utc"], "severity": c[0], "title": c[1],
                        "message": e["message"], "category": e["category"], "event": e["event"]})
    return out
