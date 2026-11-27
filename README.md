# XAUUSD Trading System

Python migration of the **M36.1** MQL5 liquidity-sweep Expert Advisor for MetaTrader 5 (Exness, `XAUUSDm`).

> **Current version: 0.3.0, Phase 3 (entry and quality engine).** This build only *monitors*: it connects to MT5,
> reads all nine timeframes, builds the M36.1 liquidity map, detects sweeps, runs the M36.1 setup lifecycle
> (displacement, structure, FVG, retracement, rejection), scores every candidate out of 100, ranks the timeframes
> and explains what each setup is waiting for, in **parity mode**, defects included, and shows all of it on a web
> and a desktop dashboard. **It contains no order code and cannot trade.** A unit test (`tests/unit/test_no_order_code.py`)
> fails the build if order functions appear in the package.

The source analysis that this work follows is in [`docs/M36_1_analysis.html`](docs/M36_1_analysis.html).

## What Phase 1 contains

| Area | Module | Notes |
|---|---|---|
| Parameters | `xauusd_bot/config/trading_parameters.py`, `config/profiles/m36_1_parity.toml` | All 42 M36.1 inputs, same defaults, same `OnInit` validation. Any change from M36.1 is logged at start-up and shown on the dashboards. |
| App settings | `xauusd_bot/config/settings.py` | MT5 login, symbol, database, API port, from environment variables. No credentials in the repository. |
| MT5 connection | `xauusd_bot/mt5_connector/` | Connect, reconnect with backoff, symbol select, symbol spec, tick, account, terminal. Read-only. |
| Market data | `xauusd_bot/market/scanner.py`, `candle_validation.py` | M1, M5, M15, M30, H1, H4, D1, W1, MN1 scanned every second like `ScanAllTimeframes`. Candle checks report problems; they never change data. |
| Liquidity map | `xauusd_bot/strategy/liquidity.py` | Line-by-line port of M36.1 lines 429-594: PDH/PDL, Asian high/low, H1 and M15 swings, same order and de-duplication. |
| Server time | `xauusd_bot/core/clock.py` | Strategy works in broker server time like the EA. The server UTC offset is measured from live ticks and displayed. |
| Engine | `xauusd_bot/engine/runner.py` | One process owns MT5 and writes one snapshot per cycle to SQLite. |
| API | `xauusd_bot/api/server.py` | Local read-only HTTP API (127.0.0.1:8765). Both dashboards read it, so they always agree. |
| Dashboards | `xauusd_bot/dashboard/web_app.py` (Streamlit), `desktop_app.py` (PySide6) | Connection, account, prices and spread, nine-TF status, liquidity map, symbol spec, parameters, searchable event log. |
| Parity helper | `tools/mql5/M36_LevelDump.mq5`, `tools/compare_levels.py` | Dumps the EA's own liquidity map and compares it with Python's. |

### Phase 2 additions (M36.1 strategy core, parity mode)

| Area | Module | M36.1 source |
|---|---|---|
| One consistent fetch per cycle, `CopyRates`/`iBarShift` equivalents | `strategy/market_view.py` | - |
| ATR, last-bar displacement/structure, informational FVG and OTE, pivot break (CHoCH text), HTF priority | `strategy/analysis.py` | 723-990, 1406-1434 |
| Sweep detection, cross-timeframe duplicate suppression, 16-event ring, expiry | `strategy/sweeps.py` | 596-720 |
| Setup lifecycle: post-sweep displacement, post-displacement structure, post-structure FVG, retracement, rejection, expiry, invalidation, supersede | `strategy/lifecycle.py` | 992-1375 |
| LogEvent / RecordLifecycle wording, setup and lifecycle history, lifecycle CSV | `strategy/logbook.py` | 228-269 |
| Strategy step in the EA's order | `strategy/engine.py` | 368-385 |

The lifecycle CSV is written to `data/XLS_M36_<symbol>_lifecycle.csv` with M36.1's columns, so it can be compared
with the EA's file in MT5's Common Files folder.

**Parity mode reproduces M36.1's known defects on purpose** (see `docs/M36_1_analysis.html`, section 5), for
example D1/W1 never voting in HTF priority, fast sweeps captured by M1, no FVG checks after rejection, and
invalidated setups being recreated while their sweep is still active. `tests/unit/test_m36_defects_pinned.py`
pins each one. Fixes will come as separate switches, each approved by you, off by default.

### Phase 3 additions (entry and quality engine, parity mode)

| Area | Module | M36.1 source |
|---|---|---|
| Quality score out of 100: HTF 10, liquidity 15, sweep 15, displacement 15, structure 15, FVG 10, retest 10, rejection 5, reward/risk 5 | `strategy/quality.py` | 2196-2404 |
| M1 needs a same-direction M5/M15 parent with structure; an opposite active setup forces 0 | `strategy/quality.py` | 1493-1512, 2221-2235 |
| Timeframe ranking (M5 35 > M15 32 > M30 25 > M1 10 on ties), best developing and READY candidate, 70 minimum | `strategy/quality.py` | 2452-2507 |
| Quality audit (last 6 score changes) | `strategy/quality.py` | 194-211 |
| Score breakdown, NEXT step and DETAIL diagnostics | `strategy/diagnostics.py` | 2406-2450, 2509-2602 |
| Dashboards: score column, Quality section/tab, selector line, audit, `QUALITY` event category | `dashboard/` | - |

**No setup can become READY in this build.** In M36.1 a READY setup needs a valid risk preview (stop, target,
volume, reward/risk, daily guard), which is the Phase 4 risk engine. Until then every risk preview is invalid, the
reward/risk category scores 0, and a fully confirmed setup shows
`RISK ENGINE NOT YET MIGRATED (PHASE 4) - NO TRADE POSSIBLE`. Scores are for validation against the EA only.

Not yet included (later phases): risk engine, exposure checks, manual approval, orders.

## Requirements

* Windows 10/11 or Windows Server (the `MetaTrader5` Python package is Windows-only)
* Python 3.11, 3.12 or 3.13 (64-bit)
* MetaTrader 5 terminal from Exness, installed and logged in to a **demo** account
* In MT5: *Tools > Options > Expert Advisors > Allow algorithmic trading* is **not** needed for Phase 1

## Install (Windows, PowerShell)

```powershell
git clone https://github.com/gybrol/XAUUSD-TRADING-SYSTEM.git
cd XAUUSD-TRADING-SYSTEM
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[web,desktop,dev]"
```

## Configure

The MT5 terminal must be running. By default the bot attaches to the account already logged in to the terminal.
Optional environment variables (set them in PowerShell before starting, or as system environment variables on the VPS):

```powershell
$env:XLS_SYMBOL = "XAUUSDm"                       # broker symbol
$env:XLS_MT5_PATH = "C:\Program Files\MetaTrader 5 EXNESS\terminal64.exe"   # if you have several terminals
# Only if you want the bot to log in itself (otherwise leave unset):
# $env:XLS_MT5_LOGIN = "12345678"; $env:XLS_MT5_PASSWORD = "..."; $env:XLS_MT5_SERVER = "Exness-MT5Trial"
```

Never commit passwords. `.env` files are git-ignored.

## Run

Use three PowerShell windows (each with the virtual environment activated):

```powershell
xauusd-bot engine        # 1. engine + local API on http://127.0.0.1:8765
xauusd-bot web           # 2. web dashboard (opens http://localhost:8501)
xauusd-bot desktop       # 3. desktop dashboard
```

No MT5 available yet? `xauusd-bot engine --synthetic` runs on generated prices so you can try the dashboards.
Both dashboards then show a red **SYNTHETIC DATA** banner.

Logs: `logs/xauusd_bot.log` (rotating). Events: SQLite `data/xauusd_bot.sqlite3`, searchable on both dashboards and
via `http://127.0.0.1:8765/api/events?search=PDH`.

## Tests

```powershell
pytest                    # unit tests: run on any OS, no MT5 needed
```

## Phase 1 acceptance procedure (on your Windows PC or VPS)

Unit tests U1-U6 and S1 run anywhere (`pytest`). The following need your Exness demo terminal:

| ID | How to run | Pass condition |
|---|---|---|
| I1 | `xauusd-bot check --output check_before.json` | `I1_connect`, `I1_demo_account`, `I1_symbol`, `I1_tick` all `"pass": true` |
| I2 | same report | `I2_nine_timeframes` pass; every timeframe `ready` with bars ≥ required |
| I3 | Run `tools/mql5/M36_LevelDump.mq5` as a Script on the XAUUSDm chart, then within the same minute `xauusd-bot check --output check.json` and `python tools/compare_levels.py "<Common Files>\XLS_M36_XAUUSDm_levels.csv" check.json` | `RESULT: IDENTICAL` |
| I4 | Note `I4_baseline_activity` in `check_before.json`, run `xauusd-bot engine` for 60 minutes, then `xauusd-bot check --output check_after.json` | Every count in `I4_baseline_activity` unchanged (assuming you placed no manual trades meanwhile) |
| I5 | Open both dashboards at once | Same snapshot number, prices and levels |

To install the MQL5 helper: in MT5 open *File > Open Data Folder*, copy `M36_LevelDump.mq5` into `MQL5\Scripts`,
compile it in MetaEditor (F7), then drag it from the Navigator onto the XAUUSDm chart. It only reads prices and
writes one CSV file. It has not been compiled by the developer, because MetaEditor is not available in the build
environment; please report any compile error text.

Please send the `check*.json` files and the `compare_levels.py` output back; Phase 1 is only accepted once these pass.

## Project status and history

See [`CHANGELOG.md`](CHANGELOG.md).
