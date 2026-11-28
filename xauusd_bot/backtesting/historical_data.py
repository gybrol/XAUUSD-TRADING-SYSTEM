"""Historical bars for backtests: download from MT5, save and load CSV.

Two CSV layouts are read:
  * this project's layout: ``time,open,high,low,close,tick_volume,spread,real_volume`` with ``time``
    as broker server time in epoch seconds (what ``xauusd-bot download`` writes);
  * MetaTrader 5's own *Export Bars* layout (tab separated: ``<DATE> <TIME> <OPEN> <HIGH> <LOW>
    <CLOSE> <TICKVOL> <VOL> <SPREAD>``), so bars exported by hand from the terminal also work.

Files are named ``<SYMBOL>_<TF>.csv`` (for example ``XAUUSDm_M5.csv``). Only M1 is required:
missing timeframes are built from M1. Prefer downloading every timeframe from MT5, because
D1/W1/MN1 need long histories that M1 alone does not cover.
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..core.models import ALL_TIMEFRAMES, Candle, Timeframe
from ..market.synthetic import aggregate

FIELDS = ["time", "open", "high", "low", "close", "tick_volume", "spread", "real_volume"]
WARMUP_BARS = 600  # strategy loads 500 bars per timeframe; a little more for safety


def csv_path(directory: Path, symbol: str, tf: Timeframe) -> Path:
    return Path(directory) / f"{symbol}_{tf.value}.csv"


def save_csv(path: Path, bars: list[Candle]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(FIELDS)
        for c in bars:
            w.writerow([c.time, repr(c.open), repr(c.high), repr(c.low), repr(c.close), c.tick_volume, c.spread,
                        c.real_volume])


def _mt5_time(date: str, time_: str) -> int:
    fmt = "%Y.%m.%d %H:%M:%S" if time_.count(":") == 2 else "%Y.%m.%d %H:%M"
    return int(datetime.strptime(f"{date} {time_}", fmt).replace(tzinfo=timezone.utc).timestamp())


def load_csv(path: Path) -> list[Candle]:
    text = Path(path).read_text(encoding="utf-8-sig")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return []
    bars: list[Candle] = []
    if lines[0].startswith("<DATE>"):  # MT5 Export Bars
        head = lines[0].split("\t")
        col = {name.strip("<>").upper(): i for i, name in enumerate(head)}
        def num(f: list[str], name: str) -> int:
            return int(float(f[col[name]])) if name in col else 0

        for ln in lines[1:]:
            f = ln.split("\t")
            t = _mt5_time(f[col["DATE"]], f[col["TIME"]] if "TIME" in col else "00:00")
            bars.append(Candle(t, float(f[col["OPEN"]]), float(f[col["HIGH"]]), float(f[col["LOW"]]),
                               float(f[col["CLOSE"]]), num(f, "TICKVOL"), num(f, "SPREAD"), num(f, "VOL")))
    else:
        for row in csv.DictReader(lines):
            bars.append(Candle(int(row["time"]), float(row["open"]), float(row["high"]), float(row["low"]),
                               float(row["close"]), int(row.get("tick_volume") or 0), int(row.get("spread") or 0),
                               int(row.get("real_volume") or 0)))
    bars.sort(key=lambda c: c.time)
    out: list[Candle] = []
    for c in bars:  # drop exact duplicates, keep the first
        if not out or c.time != out[-1].time:
            out.append(c)
    return out


def load_history(directory: Path, symbol: str) -> tuple[dict[Timeframe, list[Candle]], list[str]]:
    """Load every ``<symbol>_<TF>.csv`` present; build missing timeframes from M1.

    Returns the bars and the list of timeframes that had to be built from M1 (shown in the report).
    """
    data: dict[Timeframe, list[Candle]] = {}
    for tf in ALL_TIMEFRAMES:
        p = csv_path(directory, symbol, tf)
        if p.exists():
            data[tf] = load_csv(p)
    if not data.get(Timeframe.M1):
        raise FileNotFoundError(f"{csv_path(directory, symbol, Timeframe.M1)} is required (M1 drives the replay)")
    return complete_from_m1(data)


def complete_from_m1(data: dict[Timeframe, list[Candle]]) -> tuple[dict[Timeframe, list[Candle]], list[str]]:
    out = dict(data)
    built = []
    for tf in ALL_TIMEFRAMES:
        if not out.get(tf):
            src = out[Timeframe.D1] if tf in (Timeframe.W1, Timeframe.MN1) and out.get(Timeframe.D1) else out[Timeframe.M1]
            out[tf] = aggregate(src, tf)
            built.append(tf.value)
    return out, built


def download_from_mt5(mt5: Any, symbol: str, date_from: int, date_to: int) -> dict[Timeframe, list[Candle]]:
    """Copy every timeframe from the terminal: the requested range plus WARMUP_BARS before it.

    Times are server time, passed and returned the same way the live provider reads bars.
    M1 history is limited by the terminal's *Max bars in chart* setting.
    """
    from ..mt5_connector.provider import _tf_constant, rates_to_series

    out: dict[Timeframe, list[Candle]] = {}
    end = datetime.fromtimestamp(date_to, tz=timezone.utc)
    for tf in ALL_TIMEFRAMES:
        count = (date_to - date_from) // tf.seconds + WARMUP_BARS
        raw = mt5.copy_rates_from(symbol, _tf_constant(mt5, tf), end, int(count))
        out[tf] = list(rates_to_series(raw).oldest_first())
    return out


SPEC_FIELDS = ("digits", "point", "volume_min", "volume_max", "volume_step", "trade_stops_level",
               "trade_contract_size")


def spec_path(directory: Path, symbol: str) -> Path:
    return Path(directory) / f"{symbol}_spec.json"


def save_spec(directory: Path, spec: Any) -> Path:
    """Keep the broker's symbol properties next to the CSVs so the backtest uses them."""
    import json

    path = spec_path(directory, spec.name)
    path.write_text(json.dumps({f: getattr(spec, f) for f in SPEC_FIELDS} | {"name": spec.name}, indent=2),
                    encoding="utf-8")
    return path


def load_spec(directory: Path, symbol: str) -> dict[str, Any] | None:
    import json

    path = spec_path(directory, symbol)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
