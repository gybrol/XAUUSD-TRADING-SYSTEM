"""Chart overlays computed from one snapshot, shared by both dashboards.

Everything drawn on the price chart comes from the engine's snapshot, so the web and
desktop charts always show the same levels, zones and trade lines:
  * liquidity levels (the M36.1 map: PDH/PDL, Asian, H1 and M15 swings)
  * the active setup's FVG zone on the chart timeframe
  * sweep markers registered on the chart timeframe
  * entry / stop loss / take profit of a valid risk preview on the chart timeframe
  * this bot's open positions with their SL and TP
"""

from __future__ import annotations

from typing import Any

CHART_TIMEFRAMES = ("M1", "M5", "M15", "M30", "H1", "H4")

LEVEL_COLOURS = {"HIGH": "#c62828", "LOW": "#2e7d32"}
LINE_COLOURS = {"ENTRY": "#1565c0", "SL": "#c62828", "TP": "#2e7d32", "POSITION": "#6a1b9a"}


def overlays(snap: dict[str, Any], tf: str) -> dict[str, Any]:
    strat = snap.get("strategy") or {}
    levels = [{"name": lv["name"], "price": lv["price"], "side": lv["side"]}
              for lv in (snap.get("liquidity") or {}).get("levels", [])]
    fvg = None
    lines = []
    for c in strat.get("candidates", []):
        if c.get("timeframe") != tf or not c.get("active"):
            continue
        if c.get("fvg_time"):
            fvg = {"upper": c["fvg_upper"], "lower": c["fvg_lower"], "from_time": c["fvg_time"],
                   "label": f"{c['direction']} FVG ({c['phase']})"}
        rp = c.get("risk") or {}
        if rp.get("valid"):
            lines += [{"kind": "ENTRY", "label": "Entry", "price": rp["entry"]},
                      {"kind": "SL", "label": "Stop loss", "price": rp["stop_loss"]},
                      {"kind": "TP", "label": "Take profit", "price": rp["take_profit"]}]
    sweeps = [{"time": s["candle_time"], "price": s["candle_high"] if s["direction"] == "BEARISH" else s["candle_low"],
               "direction": s["direction"], "level": s["level_name"], "active": s["active"]}
              for s in strat.get("sweeps", []) if s.get("timeframe") == tf]
    magic = ((snap.get("parameters") or {}).get("values") or {}).get("magic_number")
    positions = []
    for p in (snap.get("exposure") or {}).get("positions", []):
        if p.get("magic") != magic:
            continue
        side = "BUY" if p["is_buy"] else "SELL"
        positions.append({"kind": "POSITION", "label": f"{side} {p['volume']:.2f} #{p['ticket']}",
                          "price": p["price_open"]})
        if p.get("sl"):
            positions.append({"kind": "SL", "label": f"#{p['ticket']} SL", "price": p["sl"]})
        if p.get("tp"):
            positions.append({"kind": "TP", "label": f"#{p['ticket']} TP", "price": p["tp"]})
    return {"levels": levels, "fvg": fvg, "sweeps": sweeps, "lines": lines + positions}


def visible_range(candles: list[list[float]], ov: dict[str, Any], margin: float = 0.05) -> tuple[float, float]:
    """Price range of the candles, widened to include trade lines (levels outside stay off-chart)."""
    lows = [c[3] for c in candles]
    highs = [c[2] for c in candles]
    lo, hi = (min(lows), max(highs)) if candles else (0.0, 1.0)
    for line in ov["lines"]:
        lo, hi = min(lo, line["price"]), max(hi, line["price"])
    if ov["fvg"]:
        lo, hi = min(lo, ov["fvg"]["lower"]), max(hi, ov["fvg"]["upper"])
    pad = (hi - lo) * margin or 1.0
    return lo - pad, hi + pad
