"""PySide6 Windows desktop dashboard.

Run with:  xauusd-bot desktop
Reads the same local API as the web dashboard, so both always show the same snapshot.
Its only actions (pause, resume, approve, reject) are queued through the API; the engine
checks each one before acting.
"""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QComboBox,
    QPushButton,
    QSystemTrayIcon,
    QLabel,
    QLineEdit,
    QMainWindow,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from xauusd_bot.dashboard.client import (
    ANALYSIS_COLUMNS,
    ORDER_COLUMNS,
    BREAKDOWN_COLUMNS,
    TRADE_COLUMNS,
    QUALITY_COLUMNS,
    RISK_COLUMNS,
    SETUP_COLUMNS,
    STALE_AFTER_SECONDS,
    SWEEP_COLUMNS,
    analysis_rows,
    approve_payload,
    exposure_rows,
    order_rows,
    breakdown_rows,
    performance_rows,
    proposal,
    proposal_text,
    quality_rows,
    risk_rows,
    selection_text,
    setup_rows,
    stop_text,
    sweep_rows,
    trade_rows,
    ApiClient,
    fmt_money,
    fmt_price,
    header_rows,
    snapshot_age_seconds,
)

from xauusd_bot.dashboard.chart_data import CHART_TIMEFRAMES, overlays
from xauusd_bot.dashboard.desktop_chart import CandleChart

REFRESH_MS = 2000
TRAY_SEVERITIES = ("CRITICAL", "WARNING", "ACTION", "SUCCESS")


def _table(headers: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().setVisible(False)
    t.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    t.horizontalHeader().setStretchLastSection(True)
    return t


def _fill(table: QTableWidget, rows: list[list[object]]) -> None:
    table.setRowCount(len(rows))
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            item = QTableWidgetItem("" if value is None else str(value))
            table.setItem(r, c, item)


class MainWindow(QMainWindow):
    def __init__(self, client: ApiClient):
        super().__init__()
        self.client = client
        self.setWindowTitle("XAUUSD bot (M36.1 parity)")
        self.resize(1200, 800)

        root = QWidget()
        layout = QVBoxLayout(root)

        self.banner = QLabel("Strategy runs in M36.1 parity mode, known defects included. "
                             "Orders only on DEMO accounts; see the Trading tab.")
        self.banner.setStyleSheet("background:#1d2bd8;color:white;padding:6px;font-weight:600")
        layout.addWidget(self.banner)
        self.alert = QLabel("")
        self.alert.setStyleSheet("background:#b3261e;color:white;padding:6px;font-weight:600")
        self.alert.hide()
        layout.addWidget(self.alert)
        top = QHBoxLayout()
        self.stop_btn = QPushButton("STOP ALL TRADING")
        self.stop_btn.setToolTip("Blocks every new order at once and cancels any pending approval. Survives "
                                 "restarts. Open positions keep their SL/TP. Resume needs a typed confirmation.")
        self.stop_btn.setStyleSheet("background:#b3261e;color:white;font-weight:700;padding:8px 18px")
        self.stop_btn.clicked.connect(self._stop_all)
        self.stop_label = QLabel("")
        self.stop_label.setWordWrap(True)
        self.stop_label.setStyleSheet("color:#b3261e;font-weight:700")
        top.addWidget(self.stop_btn)
        top.addWidget(self.stop_label, 1)
        layout.addLayout(top)

        prices = QHBoxLayout()
        self.price_labels: dict[str, QLabel] = {}
        big = QFont()
        big.setPointSize(16)
        for key in ("Bid", "Ask", "Spread (points)", "Equity", "Account"):
            box = QGroupBox(key)
            lab = QLabel("-")
            lab.setFont(big)
            lab.setAlignment(Qt.AlignmentFlag.AlignCenter)
            QVBoxLayout(box).addWidget(lab)
            prices.addWidget(box)
            self.price_labels[key] = lab
        layout.addLayout(prices)

        tabs = QTabWidget()
        layout.addWidget(tabs, 1)

        overview = QWidget()
        grid = QGridLayout(overview)
        self.header_table = _table(["Item", "Value"])
        self.account_table = _table(["Item", "Value"])
        grid.addWidget(QLabel("Connection and session"), 0, 0)
        grid.addWidget(QLabel("Account"), 0, 1)
        grid.addWidget(self.header_table, 1, 0)
        grid.addWidget(self.account_table, 1, 1)
        tabs.addTab(overview, "Overview")

        trading = QWidget()
        tl = QVBoxLayout(trading)
        self.trading_label = QLabel("")
        self.trading_label.setWordWrap(True)
        tl.addWidget(self.trading_label)
        buttons = QHBoxLayout()
        self.resume_confirm = QLineEdit()
        self.resume_confirm.setPlaceholderText("Type RESUME TRADING to resume")
        self.resume_btn = QPushButton("Resume trading")
        self.resume_btn.setEnabled(False)
        self.resume_btn.clicked.connect(self._resume)
        self.resume_confirm.textChanged.connect(lambda _: self._update_resume_button())
        buttons.addWidget(QLabel("After an emergency stop:"))
        buttons.addWidget(self.resume_confirm)
        buttons.addWidget(self.resume_btn)
        buttons.addStretch(1)
        tl.addLayout(buttons)
        self.proposal_label = QLabel("")
        self.proposal_label.setWordWrap(True)
        tl.addWidget(self.proposal_label)
        approval = QHBoxLayout()
        self.approve_btn = QPushButton("Approve this trade")
        self.reject_btn = QPushButton("Reject")
        self.approve_btn.clicked.connect(self._approve)
        self.reject_btn.clicked.connect(self._reject)
        approval.addWidget(self.approve_btn)
        approval.addWidget(self.reject_btn)
        approval.addStretch(1)
        tl.addLayout(approval)
        self.command_label = QLabel("")
        tl.addWidget(self.command_label)
        tl.addWidget(QLabel("Risk engine (CalculateRiskPreview)"))
        self.risk_table = _table(RISK_COLUMNS)
        tl.addWidget(self.risk_table)
        tl.addWidget(QLabel("Exposure on this symbol and daily guard"))
        self.exposure_table = _table(["Item", "Value"])
        tl.addWidget(self.exposure_table)
        tl.addWidget(QLabel("Orders sent by this bot"))
        self.order_table = _table(ORDER_COLUMNS)
        tl.addWidget(self.order_table)
        tabs.addTab(trading, "Trading")

        chart_tab = QWidget()
        cl = QVBoxLayout(chart_tab)
        chart_bar = QHBoxLayout()
        chart_bar.addWidget(QLabel("Timeframe"))
        self.chart_tf = QComboBox()
        self.chart_tf.addItems(list(CHART_TIMEFRAMES))
        self.chart_tf.setCurrentText("M5")
        self.chart_tf.currentTextChanged.connect(lambda _: self.refresh())
        chart_bar.addWidget(self.chart_tf)
        chart_bar.addWidget(QLabel("Bars"))
        self.chart_bars = QComboBox()
        self.chart_bars.addItems(["60", "120", "200", "300"])
        self.chart_bars.setCurrentText("120")
        self.chart_bars.currentTextChanged.connect(lambda _: self.refresh())
        chart_bar.addWidget(self.chart_bars)
        chart_bar.addStretch(1)
        cl.addLayout(chart_bar)
        self.chart = CandleChart()
        cl.addWidget(self.chart, 1)
        legend = QLabel("Dotted: liquidity levels (red highs, green lows). Yellow: active FVG. Purple triangles: "
                        "sweeps. Dashed: entry / SL / TP of a valid preview and this bot's positions. Server time.")
        legend.setWordWrap(True)
        cl.addWidget(legend)
        tabs.addTab(chart_tab, "Chart")

        perf = QWidget()
        pl = QVBoxLayout(perf)
        pl.addWidget(QLabel("This bot's closed trades (last 30 days, by magic number)"))
        self.perf_table = _table(["Item", "Value"])
        pl.addWidget(self.perf_table)
        pl.addWidget(QLabel("Long/short, timeframe and liquidity source (R = net / risk planned at entry)"))
        self.breakdown_table = _table(BREAKDOWN_COLUMNS)
        pl.addWidget(self.breakdown_table)
        self.trade_table = _table(TRADE_COLUMNS)
        pl.addWidget(self.trade_table, 1)
        tabs.addTab(perf, "Performance")

        alerts = QWidget()
        al = QVBoxLayout(alerts)
        al.addWidget(QLabel("Alerts (also shown as Windows notifications)"))
        self.alert_table = _table(["ID", "UTC", "Severity", "Title", "Message"])
        al.addWidget(self.alert_table)
        tabs.addTab(alerts, "Alerts")
        self._alerts: list[dict] = []
        self._last_alert_id: int | None = None
        self.tray = QSystemTrayIcon(self)
        self.tray.setIcon(self.style().standardIcon(self.style().StandardPixmap.SP_ComputerIcon))
        self.tray.setToolTip("XAUUSD bot")
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()
        self._proposal = None
        self._stopped = False

        setups = QWidget()
        sl = QVBoxLayout(setups)
        self.htf_label = QLabel("")
        sl.addWidget(self.htf_label)
        self.setup_table = _table(SETUP_COLUMNS)
        sl.addWidget(self.setup_table)
        sl.addWidget(QLabel("Multi-timeframe analysis (last closed bar)"))
        self.analysis_table = _table(ANALYSIS_COLUMNS)
        sl.addWidget(self.analysis_table)
        tabs.addTab(setups, "Setups")

        quality = QWidget()
        ql = QVBoxLayout(quality)
        self.selection_label = QLabel("")
        ql.addWidget(self.selection_label)
        self.quality_table = _table(QUALITY_COLUMNS)
        ql.addWidget(self.quality_table)
        ql.addWidget(QLabel("Quality audit (last 6 score changes)"))
        self.audit_table = _table(["Score change"])
        ql.addWidget(self.audit_table)
        tabs.addTab(quality, "Quality")

        self.sweep_table = _table(SWEEP_COLUMNS)
        tabs.addTab(self.sweep_table, "Sweeps")

        self.tf_table = _table(["TF", "Ready", "Bars", "Status", "Last closed bar", "Close", "Gaps", "Validation"])
        tabs.addTab(self.tf_table, "Timeframes")

        self.liq_table = _table(["Name", "Side", "Price", "Source", "Formed (server)"])
        self.liq_label = QLabel("")
        liq = QWidget()
        lv = QVBoxLayout(liq)
        lv.addWidget(self.liq_label)
        lv.addWidget(self.liq_table)
        tabs.addTab(liq, "Liquidity map")

        self.spec_table = _table(["Field", "Value"])
        tabs.addTab(self.spec_table, "Symbol")

        self.param_table = _table(["Parameter", "Value", "M36.1 default"])
        tabs.addTab(self.param_table, "Parameters")

        ev = QWidget()
        evl = QVBoxLayout(ev)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search events")
        evl.addWidget(self.search)
        self.event_table = _table(["ID", "UTC", "Category", "Event", "Message"])
        evl.addWidget(self.event_table)
        tabs.addTab(ev, "Events")

        self.setCentralWidget(root)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(REFRESH_MS)
        self.refresh()

    def _command(self, kind: str, setup_id: str | None = None, **payload) -> None:
        ok, message = self.client.command(kind, setup_id, **payload)
        self.command_label.setText(message)

    def _stop_all(self) -> None:
        ok, message = self.client.stop_all_trading("STOP ALL TRADING button (desktop)")
        self.stop_label.setText(message)
        self.command_label.setText(message)

    def _resume(self) -> None:
        ok, message = self.client.resume_trading(self.resume_confirm.text())
        self.command_label.setText(message)
        if ok:
            self.resume_confirm.clear()

    def _update_resume_button(self) -> None:
        self.resume_btn.setEnabled(self._stopped and self.resume_confirm.text().strip().upper() == "RESUME TRADING")

    def _approve(self) -> None:
        if self._proposal:
            self._command("APPROVE", self._proposal["setup_id"], **approve_payload(self._proposal))

    def _reject(self) -> None:
        if self._proposal:
            self._command("REJECT", self._proposal["setup_id"])

    def _refresh_trading(self, snap: dict, digits: int) -> None:
        t = snap.get("trading") or {}
        state = ("ORDERS CAN BE SENT (demo account)" if t.get("can_send")
                 else "No orders can be sent: " + "; ".join(t.get("blockers") or ["unknown"]))
        self.trading_label.setText(f"Mode {t.get('mode')} | InpEnableAutoTrading "
                                   f"{'ON' if t.get('enable_auto_trading') else 'OFF'} | Emergency stop "
                                   f"{'ON' if t.get('paused') else 'off'}\n{state}")
        self._stopped = bool(t.get("paused"))
        self.stop_label.setText(stop_text(snap) or "")
        self._update_resume_button()
        pr = proposal(snap)
        self._proposal = pr if pr and not pr.get("rejected") else None
        if self._proposal:
            status = " (approved, waiting for checks)" if pr.get("approved") else ""
            self.proposal_label.setText(f"Waiting for approval{status}: {pr['setup_id']}\n{proposal_text(pr, digits)}")
        else:
            self.proposal_label.setText("No trade waiting for approval.")
        can_decide = bool(self._proposal) and not self._proposal.get("approved")
        self.approve_btn.setEnabled(can_decide and bool(t.get("can_send")))
        self.reject_btn.setEnabled(can_decide)
        _fill(self.risk_table, risk_rows(snap))
        _fill(self.exposure_table, [list(r) for r in exposure_rows(snap)])
        _fill(self.order_table, order_rows(snap))

    def _refresh_alerts(self) -> None:
        """Show a notification for each alert newer than the last one seen (none for history at start-up)."""
        if self._last_alert_id is None:
            self._alerts = self.client.alerts(0, 200)[-50:]
            self._last_alert_id = self._alerts[-1]["id"] if self._alerts else 0
        else:
            new = self.client.alerts(self._last_alert_id, 20)
            for a in new:
                if a["severity"] in TRAY_SEVERITIES and self.tray.isVisible():
                    icon = (QSystemTrayIcon.MessageIcon.Critical if a["severity"] == "CRITICAL"
                            else QSystemTrayIcon.MessageIcon.Warning if a["severity"] == "WARNING"
                            else QSystemTrayIcon.MessageIcon.Information)
                    self.tray.showMessage(f"XAUUSD bot: {a['title']}", a["message"][:200], icon, 8000)
            if new:
                self._last_alert_id = new[-1]["id"]
                self._alerts = (self._alerts + new)[-50:]
        _fill(self.alert_table, [[a["id"], a["created_utc"], a["severity"], a["title"], a["message"]]
                                 for a in reversed(self._alerts)])

    def refresh(self) -> None:
        snap, err = self.client.snapshot()
        if snap is None:
            self.alert.setText(err)
            self.alert.show()
            return
        alerts = []
        if snap.get("data_source") == "SYNTHETIC":
            alerts.append("SYNTHETIC DATA: generated prices, not a real market.")
        age = snapshot_age_seconds(snap)
        if age is not None and age > STALE_AFTER_SECONDS:
            alerts.append(f"Snapshot is {age:.0f}s old: the engine may have stopped.")
        tick = snap.get("tick") or {}
        if tick and not tick.get("spread_within_m36_limit", True):
            alerts.append(f"Spread {tick.get('spread_points')} points is above the M36.1 limit "
                          f"of {tick.get('max_spread_points')}.")
        self.alert.setText("  |  ".join(alerts))
        self.alert.setVisible(bool(alerts))

        digits = (snap.get("symbol_spec") or {}).get("digits", 2)
        acct = snap.get("account") or {}
        cur = acct.get("currency", "")
        self.price_labels["Bid"].setText(fmt_price(tick.get("bid"), digits))
        self.price_labels["Ask"].setText(fmt_price(tick.get("ask"), digits))
        self.price_labels["Spread (points)"].setText(str(tick.get("spread_points", "-")))
        self.price_labels["Equity"].setText(fmt_money(acct.get("equity"), cur))
        self.price_labels["Account"].setText(str(acct.get("trade_mode_text", "-")))

        _fill(self.header_table, [list(r) for r in header_rows(snap)])
        _fill(self.account_table, [
            ["Login", acct.get("login")],
            ["Balance", fmt_money(acct.get("balance"), cur)],
            ["Equity", fmt_money(acct.get("equity"), cur)],
            ["Free margin", fmt_money(acct.get("margin_free"), cur)],
            ["Floating P/L", fmt_money(acct.get("profit"), cur)],
            ["Leverage", f"1:{acct.get('leverage', '-')}"],
            ["Trading allowed (account / EA)", f"{acct.get('trade_allowed')} / {acct.get('trade_expert')}"],
        ])
        strat = snap.get("strategy") or {}
        conflict = "SYMBOL CONFLICT: BOTH DIRECTIONS ACTIVE" if strat.get("symbol_conflict") else "no direction conflict"
        self.htf_label.setText(f"{(strat.get('htf_priority') or {}).get('text', 'HTF PRIORITY: -')} "
                               f"(D1/W1 never contribute in M36.1)  |  {conflict}")
        _fill(self.setup_table, setup_rows(snap))
        _fill(self.analysis_table, analysis_rows(snap))
        self._refresh_trading(snap, digits)
        tf = self.chart_tf.currentText()
        self.chart.set_data(self.client.chart(tf, int(self.chart_bars.currentText())), overlays(snap, tf), digits)
        _fill(self.perf_table, [list(r) for r in performance_rows(snap)])
        _fill(self.breakdown_table, breakdown_rows((snap.get("performance") or {}).get("breakdown")))
        _fill(self.trade_table, trade_rows(snap))
        self._refresh_alerts()
        self.selection_label.setText(selection_text(snap))
        _fill(self.quality_table, quality_rows(snap))
        _fill(self.audit_table, [[line] for line in strat.get("quality_audit") or []])
        _fill(self.sweep_table, sweep_rows(snap))
        _fill(self.tf_table, [
            [t["timeframe"], "OK" if t["ready"] else "--", t["bars_available"], t["status"],
             t.get("last_closed_bar_text"), fmt_price(t.get("last_closed_close"), digits),
             (t.get("validation") or {}).get("gap_count", "-"),
             "; ".join(t.get("validation_issues") or []) or "OK"]
            for t in snap.get("timeframes", [])
        ])
        liq = snap.get("liquidity") or {}
        self.liq_label.setText(f"{liq.get('count', 0)} levels, built {liq.get('built_at_text', '-')} server time")
        _fill(self.liq_table, [
            [x["name"], x["side"], fmt_price(x["price"], digits), x["source"], x.get("formed_text")]
            for x in liq.get("levels", [])
        ])
        _fill(self.spec_table, [[k, v] for k, v in (snap.get("symbol_spec") or {}).items()])
        params = snap.get("parameters") or {}
        changed = params.get("changed_from_m36_1") or {}
        _fill(self.param_table, [
            [k, v, changed[k]["m36_1"] if k in changed else "same"]
            for k, v in (params.get("values") or {}).items()
        ])
        events = self.client.events(limit=200, search=self.search.text().strip() or None)
        _fill(self.event_table, [[e["id"], e["created_utc"], e["category"], e["event"], e["message"]] for e in events])


def main() -> int:
    app = QApplication(sys.argv)
    win = MainWindow(ApiClient())
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
