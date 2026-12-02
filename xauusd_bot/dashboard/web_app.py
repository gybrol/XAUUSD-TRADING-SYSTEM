"""Streamlit web dashboard.

Run with:  xauusd-bot web      (or: streamlit run xauusd_bot/dashboard/web_app.py)
It reads the engine's local API; it never talks to MT5 itself. Views (sidebar):
Overview, Chart, Setups, Performance, Market data, Events. New alerts appear as toasts
on every view and in the sidebar.
"""

from __future__ import annotations

import os

import pandas as pd
import streamlit as st

from xauusd_bot.dashboard.client import (
    ANALYSIS_COLUMNS,
    ORDER_COLUMNS,
    TRADE_COLUMNS,
    QUALITY_COLUMNS,
    RISK_COLUMNS,
    SETUP_COLUMNS,
    STALE_AFTER_SECONDS,
    SWEEP_COLUMNS,
    BREAKDOWN_COLUMNS,
    alert_text,
    breakdown_rows,
    analysis_rows,
    approve_payload,
    exposure_rows,
    order_rows,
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
from xauusd_bot.dashboard.web_charts import equity_chart, price_chart

st.set_page_config(page_title="XAUUSD bot", layout="wide")
PREVIEW = os.environ.get("XLS_PREVIEW") == "1"


@st.cache_resource
def _preview_client():
    from xauusd_bot.dashboard.preview import PreviewClient

    return PreviewClient()


client = _preview_client() if PREVIEW else ApiClient()

VIEWS = ["Overview", "Chart", "Setups", "Performance", "Market data", "Events"]
SEVERITY_ICON = {"CRITICAL": "🛑", "WARNING": "⚠️", "ACTION": "👉", "SUCCESS": "✅", "INFO": "ℹ️"}

def _send(kind: str, setup_id: str | None = None, **payload) -> None:
    ok, message = client.command(kind, setup_id, **payload)
    (st.success if ok else st.error)(message)


def render_trading(snap: dict, digits: int) -> None:
    trading = snap.get("trading") or {}
    st.subheader("Trading")
    c1, c2, c3 = st.columns([2, 1, 1])
    c1.write(f"**Mode:** {trading.get('mode')} | **InpEnableAutoTrading:** "
             f"{'ON' if trading.get('enable_auto_trading') else 'OFF'} | **Emergency stop:** "
             f"{'ON' if trading.get('paused') else 'off'}")
    c2.caption("STOP ALL TRADING is in the sidebar, on every view.")
    if trading.get("paused"):
        typed = c3.text_input("Type RESUME TRADING to resume", key="resume_confirm")
        if c3.button("Resume trading", disabled=typed.strip().upper() != "RESUME TRADING"):
            ok, message = client.resume_trading(typed)
            (st.success if ok else st.error)(message)

    pr = proposal(snap)
    if pr and not pr.get("rejected"):
        st.warning(f"**Waiting for approval:** {pr['setup_id']}  \n{proposal_text(pr, digits)}")
        if pr.get("approved"):
            st.write("Approved; the engine sends it when every check passes "
                     f"(approval valid {trading.get('approval_timeout_seconds')} s).")
        else:
            a1, a2 = st.columns(2)
            if a1.button("Approve this trade", type="primary", disabled=not trading.get("can_send")):
                _send("APPROVE", pr["setup_id"], **approve_payload(pr))
            if a2.button("Reject"):
                _send("REJECT", pr["setup_id"])

    st.dataframe(pd.DataFrame(risk_rows(snap), columns=RISK_COLUMNS), hide_index=True, width="stretch")
    e1, e2 = st.columns(2)
    with e1:
        st.write("**Exposure on this symbol and daily guard**")
        st.table(pd.DataFrame(exposure_rows(snap), columns=["Item", "Value"]).astype(str).set_index("Item"))
    with e2:
        st.write("**Orders sent by this bot**")
        orows = order_rows(snap)
        if orows:
            st.dataframe(pd.DataFrame(orows, columns=ORDER_COLUMNS), hide_index=True, width="stretch")
        else:
            st.write("No orders yet.")


def show_alerts() -> None:
    """Toast every alert newer than the last one this browser session has seen."""
    if "last_alert_id" not in st.session_state:
        existing = client.alerts(0, 200)
        st.session_state.last_alert_id = existing[-1]["id"] if existing else 0
        st.session_state.recent_alerts = existing[-10:]
        return
    new = client.alerts(st.session_state.last_alert_id, 20)
    for a in new:
        st.toast(alert_text(a), icon=SEVERITY_ICON.get(a["severity"]))
    if new:
        st.session_state.last_alert_id = new[-1]["id"]
        st.session_state.recent_alerts = (st.session_state.recent_alerts + new)[-10:]


def view_overview(snap: dict, digits: int) -> None:
    acct = snap.get("account") or {}
    left, right = st.columns([1, 1])
    with left:
        st.subheader("Connection and session")
        st.table(pd.DataFrame(header_rows(snap), columns=["Item", "Value"]).set_index("Item"))
    with right:
        st.subheader("Account")
        rows = [
            ("Login", acct.get("login")),
            ("Balance", fmt_money(acct.get("balance"), acct.get("currency", ""))),
            ("Equity", fmt_money(acct.get("equity"), acct.get("currency", ""))),
            ("Free margin", fmt_money(acct.get("margin_free"), acct.get("currency", ""))),
            ("Floating P/L", fmt_money(acct.get("profit"), acct.get("currency", ""))),
            ("Leverage", f"1:{acct.get('leverage', '-')}"),
            ("Trading allowed (account / EA)", f"{acct.get('trade_allowed')} / {acct.get('trade_expert')}"),
        ]
        st.table(pd.DataFrame(rows, columns=["Item", "Value"]).astype(str).set_index("Item"))

    render_trading(snap, digits)
    st.subheader("Recent alerts")
    recent = st.session_state.get("recent_alerts") or []
    if recent:
        st.dataframe(pd.DataFrame(reversed(recent))[["id", "created_utc", "severity", "title", "message"]],
                     hide_index=True, width="stretch")
    else:
        st.write("No alerts yet.")


def view_chart(snap: dict, digits: int) -> None:
    c1, c2 = st.columns([1, 3])
    tf = c1.selectbox("Timeframe", CHART_TIMEFRAMES, index=1, key="chart_tf")
    bars = c2.slider("Bars", 40, 300, 120, step=20, key="chart_bars")
    ov = overlays(snap, tf)
    chart = price_chart(client.chart(tf, bars), ov)
    if chart is None:
        st.write("No chart data yet.")
        return
    st.altair_chart(chart, width="stretch")
    st.caption("Dotted: liquidity levels (red highs, green lows). Yellow zone: the active setup's FVG. "
               "Purple triangles: sweeps on this timeframe. Dashed: entry, stop loss and take profit of a valid "
               "risk preview, and this bot's open positions. Times are broker server time.")


def view_setups(snap: dict, digits: int) -> None:
    strat = snap.get("strategy") or {}
    st.subheader("Setup lifecycle (M36.1 entry timeframes)")
    h1, h2 = st.columns(2)
    h1.write(f"**{(strat.get('htf_priority') or {}).get('text', 'HTF PRIORITY: -')}** "
             "(D1/W1 never contribute in M36.1)")
    h2.write("**SYMBOL CONFLICT: BOTH DIRECTIONS ACTIVE**" if strat.get("symbol_conflict")
             else "Symbol direction: no active conflict")
    st.dataframe(pd.DataFrame(setup_rows(snap), columns=SETUP_COLUMNS), hide_index=True, width="stretch")

    st.subheader("Quality score and timeframe selection")
    st.write(f"**{selection_text(snap)}**")
    qr = quality_rows(snap)
    if qr:
        st.dataframe(pd.DataFrame(qr, columns=QUALITY_COLUMNS), hide_index=True, width="stretch")
    else:
        st.write("No active candidate to score.")
    audit = strat.get("quality_audit") or []
    if audit:
        with st.expander("Quality audit (last 6 score changes)"):
            for line in audit:
                st.text(line)

    st.subheader("Multi-timeframe analysis (last closed bar)")
    st.dataframe(pd.DataFrame(analysis_rows(snap), columns=ANALYSIS_COLUMNS), hide_index=True, width="stretch")

    st.subheader("Liquidity sweeps (last 16 events)")
    sw = sweep_rows(snap)
    if sw:
        st.dataframe(pd.DataFrame(sw, columns=SWEEP_COLUMNS), hide_index=True, width="stretch")
    else:
        st.write("No sweeps detected since start.")

    with st.expander("Recent lifecycle and setup events"):
        for line in strat.get("lifecycle_history", []) + strat.get("setup_history", []):
            st.text(line)



def view_performance(snap: dict, digits: int) -> None:
    perf = snap.get("performance") or {}
    st.subheader(f"This bot's closed trades (last {perf.get('days', 30)} days, magic number)")
    c1, c2 = st.columns([1, 2])
    with c1:
        st.table(pd.DataFrame(performance_rows(snap), columns=["Item", "Value"]).set_index("Item"))
    with c2:
        chart = equity_chart((perf.get("summary") or {}).get("equity_curve") or [])
        if chart is None:
            st.write("No closed trades yet.")
        else:
            st.altair_chart(chart, width="stretch")
    brows = breakdown_rows(perf.get("breakdown"))
    if brows:
        st.subheader("Long/short, timeframe and liquidity source")
        st.caption("R = net result / risk planned at entry. Planned RR = reward/risk at entry. "
                   "'-' = not known (e.g. trades opened before this version).")
        st.dataframe(pd.DataFrame(brows, columns=BREAKDOWN_COLUMNS), hide_index=True, width="stretch")
    rows = trade_rows(snap)
    if rows:
        st.dataframe(pd.DataFrame(rows, columns=TRADE_COLUMNS), hide_index=True, width="stretch")
    st.subheader("Orders sent by this bot")
    orows = order_rows(snap)
    if orows:
        st.dataframe(pd.DataFrame(orows, columns=ORDER_COLUMNS), hide_index=True, width="stretch")
    else:
        st.write("No orders yet.")


def view_market_data(snap: dict, digits: int) -> None:
    st.subheader("Timeframe scanner (all nine, independent of any chart)")
    tf_rows = []
    for t in snap.get("timeframes", []):
        v = t.get("validation") or {}
        tf_rows.append({
            "TF": t["timeframe"],
            "Ready": "OK" if t["ready"] else "--",
            "Bars": t["bars_available"],
            "Status": t["status"],
            "Last closed bar": t.get("last_closed_bar_text"),
            "Close": fmt_price(t.get("last_closed_close"), digits),
            "Gaps (non-weekend)": v.get("gap_count", "-"),
            "Validation": "; ".join(t.get("validation_issues") or []) or "OK",
        })
    st.dataframe(pd.DataFrame(tf_rows), hide_index=True, width="stretch")

    liq = snap.get("liquidity") or {}
    st.subheader(f"Liquidity map ({liq.get('count', 0)} levels, built {liq.get('built_at_text', '-')} server time)")
    lv = pd.DataFrame([
        {
            "Name": x["name"],
            "Side": x["side"],
            "Price": fmt_price(x["price"], digits),
            "Source": x["source"],
            "Formed (server)": x.get("formed_text"),
        }
        for x in liq.get("levels", [])
    ])
    if lv.empty:
        st.write("No liquidity levels yet.")
    else:
        st.dataframe(lv, hide_index=True, width="stretch")

    with st.expander("Symbol specification"):
        st.json(snap.get("symbol_spec") or {})
    with st.expander("Strategy parameters (M36.1 parity check)"):
        changed = (snap.get("parameters") or {}).get("changed_from_m36_1") or {}
        if changed:
            st.warning(f"{len(changed)} parameter(s) differ from M36.1 defaults")
            st.json(changed)
        else:
            st.success("All 42 parameters equal the M36.1 defaults.")
        st.json((snap.get("parameters") or {}).get("values") or {})



def view_events(snap: dict, digits: int) -> None:
    st.subheader("Event log")
    f1, f2 = st.columns([1, 2])
    category = f1.selectbox("Category", ["", "SYSTEM", "CONFIG", "CONNECTION", "DATA", "LIQUIDITY", "SWEEP", "SETUP", "LIFECYCLE",
                                         "QUALITY", "EXECUTION", "OBSERVATION"])
    search = f2.text_input("Search")
    ev = client.events(limit=200, category=category or None, search=search or None)
    if ev:
        st.dataframe(
            pd.DataFrame(ev)[["id", "created_utc", "category", "event", "message"]],
            hide_index=True,
            width="stretch",
        )
    else:
        st.write("No events.")



def render() -> None:
    snap, err = client.snapshot()
    if snap is None:
        st.error(err)
        return
    if PREVIEW:
        st.error(PREVIEW_BANNER)
    show_alerts()
    age = snapshot_age_seconds(snap)
    if snap.get("data_source") == "SYNTHETIC":
        st.warning("SYNTHETIC DATA: generated prices for testing the dashboard. Not a real market.")
    if age is not None and age > STALE_AFTER_SECONDS:
        st.error(f"Snapshot is {age:.0f}s old. The engine may have stopped.")
    trading = snap.get("trading") or {}
    stopped = stop_text(snap)
    if stopped:
        st.error(stopped)
    if trading.get("can_send"):
        st.error(f"ORDERS CAN BE SENT: mode {trading.get('mode')} on a DEMO account. "
                 "Use STOP ALL TRADING in the sidebar to block every new order.")
    else:
        st.info("No orders can be sent right now: " + "; ".join(trading.get("blockers") or ["unknown"]) +
                ". Strategy runs in M36.1 parity mode, known defects included.")

    digits = (snap.get("symbol_spec") or {}).get("digits", 2)
    acct = snap.get("account") or {}
    tick = snap.get("tick") or {}

    st.title(f"XAUUSD liquidity-sweep bot - {snap.get('symbol')}")
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Bid", fmt_price(tick.get("bid"), digits))
    c2.metric("Ask", fmt_price(tick.get("ask"), digits))
    spread = tick.get("spread_points")
    c3.metric(
        "Spread (points)",
        "-" if spread is None else str(spread),
        help=f"M36.1 limit {tick.get('max_spread_points')} points; price spread {tick.get('spread_price')}",
    )
    c4.metric("Equity", fmt_money(acct.get("equity"), acct.get("currency", "")))
    c5.metric("Account", acct.get("trade_mode_text", "-"))
    if tick and not tick.get("spread_within_m36_limit", True):
        st.warning(f"Current spread {spread} points is above the M36.1 limit of {tick.get('max_spread_points')}.")

    view = st.session_state.get("view", "Overview")
    {"Overview": view_overview, "Chart": view_chart, "Setups": view_setups, "Performance": view_performance,
     "Market data": view_market_data, "Events": view_events}[view](snap, digits)


PREVIEW_BANNER = ("ONLINE PREVIEW: generated prices, no MT5 connection, no account, no trading. This shows what "
                  "the dashboard looks like and how the M36.1 strategy reads a market. The real bot runs on Windows "
                  "with MT5 and an Exness demo account.")

with st.sidebar:
    if PREVIEW:
        st.warning("Online preview: read-only, generated prices, cannot trade.")
    # Outside render(): it works even when there is no snapshot (engine restarting or stopped).
    if not PREVIEW and st.button("STOP ALL TRADING", type="primary", width="stretch",
                 help="Blocks every new order at once and cancels any pending approval. Survives restarts. "
                      "Open positions keep their SL/TP. Resume needs a typed confirmation."):
        ok, message = client.stop_all_trading("STOP ALL TRADING button (web)")
        (st.success if ok else st.error)(message)
    st.radio("View", VIEWS, key="view")
    st.caption("Refreshes every 2 seconds. Times are broker server time unless marked UTC.")

if hasattr(st, "fragment"):
    st.fragment(run_every=2)(render)()
else:  # older Streamlit: manual refresh
    render()
    st.button("Refresh")
