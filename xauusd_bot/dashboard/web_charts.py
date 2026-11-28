"""Altair charts for the web dashboard (Altair ships with Streamlit: no extra dependency)."""

from __future__ import annotations

from typing import Any

import altair as alt
import pandas as pd

from .chart_data import LEVEL_COLOURS, LINE_COLOURS, visible_range


def price_chart(candles: list[list[float]], ov: dict[str, Any], height: int = 460) -> alt.LayerChart | None:
    if not candles:
        return None
    lo, hi = visible_range(candles, ov)
    df = pd.DataFrame(candles, columns=["t", "open", "high", "low", "close"])
    df["time"] = pd.to_datetime(df["t"], unit="s")
    df["direction"] = ["up" if c >= o else "down" for o, c in zip(df["open"], df["close"])]
    y_scale = alt.Scale(domain=[lo, hi], zero=False, nice=False)
    x = alt.X("time:T", title="server time")
    colour = alt.Color("direction:N", scale=alt.Scale(domain=["up", "down"], range=["#2e7d32", "#c62828"]),
                       legend=None)
    tip = ["time:T", "open:Q", "high:Q", "low:Q", "close:Q"]
    base = alt.Chart(df)
    layers = [
        base.mark_rule().encode(x=x, y=alt.Y("low:Q", scale=y_scale, title="price"), y2="high:Q", color=colour),
        base.mark_bar(size=max(2, min(9, 700 // max(1, len(df)) - 1))).encode(
            x=x, y=alt.Y("open:Q", scale=y_scale), y2="close:Q", color=colour, tooltip=tip),
    ]
    first, last = df["time"].iloc[0], df["time"].iloc[-1]

    levels = pd.DataFrame([lv for lv in ov["levels"] if lo <= lv["price"] <= hi])
    if not levels.empty:
        levels["colour"] = levels["side"].map(LEVEL_COLOURS)
        layers.append(alt.Chart(levels).mark_rule(strokeDash=[2, 3], opacity=0.8).encode(
            y=alt.Y("price:Q", scale=y_scale), color=alt.Color("colour:N", scale=None), tooltip=["name", "price"]))
        levels["time"] = last
        layers.append(alt.Chart(levels).mark_text(align="right", dy=-6, fontSize=10).encode(
            x="time:T", y=alt.Y("price:Q", scale=y_scale), text="name:N", color=alt.Color("colour:N", scale=None)))

    if ov["fvg"]:
        f = ov["fvg"]
        zone = pd.DataFrame([{"start": max(pd.to_datetime(f["from_time"], unit="s"), first), "end": last,
                              "lower": f["lower"], "upper": f["upper"], "label": f["label"]}])
        layers.append(alt.Chart(zone).mark_rect(opacity=0.18, color="#f9a825").encode(
            x="start:T", x2="end:T", y=alt.Y("lower:Q", scale=y_scale), y2="upper:Q", tooltip=["label", "lower", "upper"]))

    sweeps = pd.DataFrame(ov["sweeps"])
    if not sweeps.empty:
        sweeps["time"] = pd.to_datetime(sweeps["time"], unit="s")
        sweeps = sweeps[(sweeps["time"] >= first) & (sweeps["price"].between(lo, hi))]
        if not sweeps.empty:
            sweeps["shape"] = sweeps["direction"].map({"BEARISH": "triangle-down", "BULLISH": "triangle-up"})
            layers.append(alt.Chart(sweeps).mark_point(size=90, filled=True, color="#6a1b9a").encode(
                x="time:T", y=alt.Y("price:Q", scale=y_scale), shape=alt.Shape("shape:N", scale=None),
                tooltip=["level", "direction", "price", "active"]))

    lines = pd.DataFrame(ov["lines"])
    if not lines.empty:
        lines["colour"] = lines["kind"].map(LINE_COLOURS)
        middle = df["time"].iloc[len(df) // 3]
        lines["time"] = [middle if str(lb).startswith(("#", "SELL ", "BUY ")) else first for lb in lines["label"]]
        lines["text"] = [f"{lb} {pr}" for lb, pr in zip(lines["label"], lines["price"])]
        layers.append(alt.Chart(lines).mark_rule(strokeWidth=2, strokeDash=[6, 3]).encode(
            y=alt.Y("price:Q", scale=y_scale), color=alt.Color("colour:N", scale=None), tooltip=["label", "price"]))
        layers.append(alt.Chart(lines).mark_text(align="left", dy=-6, fontSize=11, fontWeight="bold").encode(
            x="time:T", y=alt.Y("price:Q", scale=y_scale), text="text:N", color=alt.Color("colour:N", scale=None)))
    return alt.layer(*layers).properties(height=height)


def equity_chart(curve: list[list[float]] | list[tuple[int, float]], height: int = 220) -> alt.Chart | None:
    if not curve:
        return None
    df = pd.DataFrame(curve, columns=["t", "equity"])
    df["time"] = pd.to_datetime(df["t"], unit="s")
    return alt.Chart(df).mark_line(point=True).encode(
        x=alt.X("time:T", title="close time (server)"), y=alt.Y("equity:Q", title="cumulative net"),
        tooltip=["time:T", "equity:Q"]).properties(height=height)
