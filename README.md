# XAUUSD Trading System

Python migration of the **M36.1** MQL5 liquidity-sweep Expert Advisor for MetaTrader 5 (Exness, `XAUUSDm`).

> **Current version: 0.5.0, Phase 5 (dashboards).** The bot now runs the full M36.1
> pipeline: liquidity map, sweeps, setup lifecycle, quality score, the broker-based risk preview (daily guard,
> manual and other-EA exposure, stop, target, lot size, margin) and order execution. Both dashboards show a
> price chart with the strategy's levels and trade lines, alerts, and the bot's trade history and performance.
>
> **By default it still sends nothing.** The default mode is `SIGNAL_ONLY` and the M36.1 switch
> `enable_auto_trading` is `false`. Sending an order needs a deliberate change to *both*, and a **DEMO** account:
> this build refuses any live account, whatever the settings say. All order code is in one module,
> `mt5_connector/order_execution.py`; `tests/unit/test_no_order_code.py` fails the build if order functions appear
> anywhere else, or if anything could modify, close or cancel a position or order.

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

### Phase 4 additions (risk engine and execution)

| Area | Module | M36.1 source |
|---|---|---|
| Risk preview: same gate order and reason texts as the EA | `risk/preview.py` | 1706-1935 |
| Daily guard (loss limit from day-start balance, max trades), fails closed without history | `risk/daily_guard.py` | 1514-1564 |
| Manual / other-EA / own exposure by magic number, exposure audit | `risk/exposure.py` | 1439-1491, 1566-1704 |
| Lot step rounding (never rounds up to the minimum lot) | `risk/volume.py` | 1377-1404 |
| ExecuteSelectedCandidate with the three modes | `execution/executor.py` | 1937-2033 |
| The only module that sends orders (market BUY/SELL with SL/TP) | `mt5_connector/order_execution.py` | 1980-1995 |
| In-memory paper broker for `--synthetic --paper` and tests | `execution/paper.py` | - |
| Approve / reject / pause / resume, queued through the API | `api/server.py`, `database/repository.py` | - |
| Dashboards: Trading section/tab, risk table, exposure, daily guard, approvals, orders | `dashboard/` | - |

**Trading modes** (`XLS_TRADING_MODE`):

| Mode | What happens when a setup is READY |
|---|---|
| `SIGNAL_ONLY` (default) | A `READY SIGNAL` event with entry, SL, TP, lots and RR. Nothing is ever sent. |
| `MANUAL_APPROVAL` | The trade appears on both dashboards with Approve and Reject. An approval is valid for 60 s (`XLS_APPROVAL_TIMEOUT_SECONDS`) and only for the exact lots, SL and TP shown; if the preview changes, it must be approved again. Every EA check still runs before sending. |
| `FULL_AUTO` | Sent automatically, as M36.1 does with `InpEnableAutoTrading = true`. |

**Safety layers added on top of M36.1** (they never make the bot trade more than the EA would):

* Live accounts are refused in this build even if `demo_account_only = false`; the order module checks the account
  again immediately before sending.
* At most one order per setup ID. The order is written to the database as `SENDING` before it is sent, so a crash
  or restart can never resend it. M36.1 could re-enter the same setup after its first trade closed, if the setup was
  recreated from the same sweep (defect D4); this guard prevents that. Set `XLS_ALLOW_SETUP_REENTRY=true` for the
  EA's behaviour (each re-entry is a new numbered attempt; an order with an unknown outcome still blocks).
* An emergency **STOP ALL TRADING** control (Phase 12, see below). Nothing ever closes or modifies positions: M36.1 has no trade
  management, and neither has this bot.
* `EXECUTION_BLOCKED` and the risk-preview log line are recorded when they change, not every second.
* If the order call itself fails with an exception, the outcome is unknown; the setup stays locked and the event log
  says to check the terminal.

### Phase 5 additions (dashboards)

| Feature | Web (sidebar view) | Desktop (tab) | Source |
|---|---|---|---|
| Price chart M1-H4: candles, liquidity levels, active FVG zone, sweep markers, entry / SL / TP of a valid preview, this bot's positions with SL/TP | Chart | Chart | `dashboard/chart_data.py`, `web_charts.py`, `desktop_chart.py`; `GET /api/chart` |
| Alerts: READY setup, approval needed / expired, order accepted / rejected / unknown, execution blocked, exposure change, daily guard, disconnects, engine errors, pause | toasts + Overview list | Windows notification + Alerts tab | `audit/alerts.py`; `GET /api/alerts` |
| Closed trades (30 days, by magic number and position ID), win rate, profit factor, average win/loss, max drawdown, today, equity curve | Performance | Performance | `audit/performance.py` |
| Views: Overview, Chart, Setups, Performance, Market data, Events | sidebar | tabs | `dashboard/web_app.py`, `desktop_app.py` |

New events: `RISK DAILY_GUARD_BLOCKED` / `DAILY_GUARD_CLEARED` when the daily guard changes state. The engine re-reads
30 days of deal history once a minute and right after each of its own orders.

### Phase 6 additions (backtesting)

The backtester replays history minute by minute through the **same engine** that trades live (strategy, quality
engine, risk engine and executor in FULL_AUTO), with a simulated broker in place of MT5. Nothing in the strategy is
re-implemented for the backtest.

| Part | Source |
|---|---|
| History: download from the MT5 terminal, or load CSV files (this project's format or MT5 *Export Bars*); missing timeframes are built from M1 | `backtesting/historical_data.py` |
| Replay: one engine cycle per M1 bar, forming candles built only from prices already seen | `backtesting/replay.py` |
| Simulated broker: fills at bid/ask plus slippage, SL/TP on M1 high/low, gaps, commission, margin | `backtesting/simulator.py` |
| Runner, report (`report.md`, `summary.json`, `trades.csv`, `equity.csv`, `setups.csv`), walk-forward | `backtesting/runner.py`, `report.py`, `walk_forward.py` |

Every confirmed setup is listed in `setups.csv` with the reason it was or was not traded, so blocks such as
`SPREAD LIMIT EXCEEDED` (defect D11: XAUUSDm spreads of about 160 points are above M36.1's 100-point limit) and the
M1-only setups caused by cross-timeframe sweep suppression (defect D2) show up in the numbers instead of hiding.

Walk-forward splits the period into consecutive windows and runs each one with the **same fixed parameters**. It
measures consistency across time. It does not optimise anything; a parameter search would need your approval.

Known differences from live trading (also printed in every report): one cycle per minute instead of per second;
prices inside a minute are unknown, so when SL and TP are both inside one M1 bar the SL is assumed and the trade is
flagged; spread is fixed or per M1 bar; no swap; profit and margin use the saved contract size and the leverage you
give. `enable_auto_trading` is switched on inside the simulation only.

### Phase 7 additions (Windows VPS service)

| Part | Source |
|---|---|
| `xls.env` settings file (environment variables still win), template `xls.env.example` | `service/envfile.py` |
| `xauusd-bot service`: engine supervisor with restart and growing pause, hung-engine watchdog, clean stop, backups, status file | `service/supervisor.py` |
| One engine per database (OS file lock), so two copies can never trade the same setup | `service/instance_lock.py` |
| `xauusd-bot health` (exit 0 / 1 / 2), `xauusd-bot backup`, `xauusd-bot stop` | `service/health.py`, `backup.py` |
| Optional Telegram alerts using the dashboard alert rules | `service/notify.py` |
| PowerShell install, Task Scheduler registration, start, stop, status, uninstall | `deploy/windows/*.ps1` |

Step-by-step VPS guide: [`docs/VPS_SETUP.md`](docs/VPS_SETUP.md).

### Phase 8 additions (signal parity with M36.1)

`xauusd-bot parity` compares M36.1's own Strategy Tester log with the Python replay of the same bars, event by
event (sweeps, setup steps, lifecycle, orders), and reports the first difference with a hint where to look.
Sources: `parity/ea_logs.py`, `parity/compare.py`, `parity/report.py`. Step-by-step:
[`docs/PARITY.md`](docs/PARITY.md).

### Phase 9 additions (M36.1 defect switches)

Switches for defects D2, D3, D4, D5 and D6 (added in 0.11.0), **all off by default** (off = exact M36.1). Set them in a
`[defect_fixes]` section of your profile. The engine logs `DEFECT_FIXES_ON` when any is on, and backtest and
parity reports list them. Source: `config/defect_fixes.py`. What each one changes, and how they interact:
[`docs/DEFECT_SWITCHES.md`](docs/DEFECT_SWITCHES.md).

### Phase 16 additions (phone and web app on Netlify)

A real phone / web app in `webapp/` (not Streamlit), hosted free on Netlify and installable on a phone. Tap
**Scan** for high-confidence setups only, see them on a chart with indicators and trade markers, and choose
Signals only, Manual (tap Trade) or Auto. Netlify hosts only the pages: the bot stays on your Windows PC next to
MT5 and the app reaches it through a password-protected app server and an HTTPS tunnel. Still demo-only.
Try it without MT5: `xauusd-bot app-demo`. Step by step: [`docs/WEB_APP.md`](docs/WEB_APP.md).

### Phase 15 additions (no VPS yet: free online preview)

* **Free online preview:** `streamlit_app.py` plus `requirements.txt` let Streamlit Community Cloud host the web
  dashboard for free. It runs the engine inside the page on generated prices, with no MT5, no account and no
  trading. Every trading command is refused, the STOP button is hidden, and a red banner says it is a preview.
  Locally: `XLS_PREVIEW=1 streamlit run streamlit_app.py`. Source: `dashboard/preview.py`.
* **The real bot on your own Windows PC** (demo account), no VPS needed: step by step in
  [`docs/NO_VPS.md`](docs/NO_VPS.md), together with the deploy clicks for the preview.

### Phase 14 additions (live demo run against a replay)

`xauusd-bot live-vs-replay --data <history> --from <date> --to <date>` compares the strategy log the live
engine recorded during your demo run with a replay of the same period. Download the period's history from the
same terminal afterwards with `xauusd-bot download`. Any difference points to data (bars corrected or arriving
late) or downtime (the engine was not running or not connected), and the report shows the first one with where
to look. It uses the same report as `parity`, labelled Live and Replay. How to run and read it is in
[`docs/PARITY.md`](docs/PARITY.md). Source: `parity/live.py`.

### Phase 13 additions (demo validation report)

`xauusd-bot demo-report [--since YYYY-MM-DD] [--output reports/demo]` writes `demo_report.md`,
`demo_report.json` and `orders.csv` from the bot's own database: account type and data source, every order
(status, broker return codes, unknown outcomes, re-entries), **execution quality** (slippage against the
planned entry, send time in ms, spread at send), stability (engine starts and errors, MT5 disconnections,
service restarts, emergency stops, daily-guard blocks, approvals), why ready setups were not sent, and the
closed-trade statistics with the long/short, timeframe and liquidity-source breakdown. It warns when the
records come from generated data or a non-DEMO account, and lists the checks only you can confirm (I1-I5,
E1-E8, V1-V7, parity).

It is evidence for the brief's "no live trading without successful demo validation". It sets **no pass marks**
and does not declare anything ready; this build refuses live accounts whatever it shows. From 0.13.0 the
executor stores the planned entry, spread, point size and send time with each order (bookkeeping only: the
request sent to the broker is unchanged). Source: `audit/demo_validation.py`.

### Phase 12 additions (emergency STOP ALL TRADING)

One stop latch, kept in the database, that blocks **every new order**:

| From | How | Needs the engine? |
|---|---|---|
| Web dashboard | red **STOP ALL TRADING** button in the sidebar, on every view | no (the API sets the stop itself) |
| Desktop dashboard | red **STOP ALL TRADING** button above the tabs | no (same) |
| VPS command line | `xauusd-bot stop-trading --reason "..."` or `deploy\windows\stop_trading.ps1` | no, nor the API |

While it is on: no order is sent in any mode, an approval waiting in MANUAL_APPROVAL is cancelled, both
dashboards show a red "ALL TRADING STOPPED" banner (when, from where, why), a CRITICAL alert is raised (also by
Telegram if set up), and `xauusd-bot health` warns. It survives engine restarts and reboots. It does **not**
close open positions: their stop loss and take profit stay at the broker. To resume, type `RESUME TRADING` in
a dashboard, or run `xauusd-bot resume-trading --confirm` / `resume_trading.ps1`. Every other safeguard
(auto-trading switch, demo-only, daily guard, exposure checks) still applies after a resume.
Source: `execution/stop_control.py`.

### Phase 10 additions (performance breakdowns)

The Performance view of both dashboards, and every backtest report, now break the bot's closed trades down
by **side (long/short)**, **entry timeframe** and **liquidity source** (previous day, Asian session, H1 swing,
M15 swing). Each row shows trades, win rate, net, profit factor, **average R** (net result / risk planned at
entry) and **average planned reward/risk**. The executor now stores the planned risk and reward/risk with
each order so these are exact, never estimated; trades with no stored plan (e.g. opened by an older version)
show `-` for R and are counted as "Unknown" source. Source: `audit/performance.py` (`breakdown`).

## Requirements

* Windows 10/11 or Windows Server (the `MetaTrader5` Python package is Windows-only)
* Python 3.11, 3.12 or 3.13 (64-bit)
* MetaTrader 5 terminal from Exness, installed and logged in to a **demo** account
* In MT5: *Algo Trading* must be switched on only when you want demo orders (Phase 4 acceptance); it is not needed
  for signal-only use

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

On the VPS, put these settings in `xls.env` in the project folder instead (see `xls.env.example`): scheduled tasks
do not see PowerShell variables. Variables set in Windows still win over the file.

Never commit passwords. `xls.env` and `.env` files are git-ignored.

## Run

Use three PowerShell windows (each with the virtual environment activated):

```powershell
xauusd-bot engine        # 1. engine + local API on http://127.0.0.1:8765
xauusd-bot web           # 2. web dashboard (opens http://localhost:8501)
xauusd-bot desktop       # 3. desktop dashboard
```

No MT5 available yet? `xauusd-bot engine --synthetic` runs on generated prices so you can try the dashboards.
Both dashboards then show a red **SYNTHETIC DATA** banner. Add `--paper` to let the trading pipeline fill orders in
memory (synthetic prices do not move, so setups are rare there; the unit tests drive the full trade path).

### Backtesting

```powershell
# 1. copy history from the running MT5 terminal (server time). M1 depth is limited by
#    Tools > Options > Charts > Max bars in chart: raise it (e.g. Unlimited) before downloading.
xauusd-bot download --from 2026-06-01 --to 2026-11-27 --output data\history

# 2. replay it (default spread: each M1 bar's recorded spread, as stored by MT5)
xauusd-bot backtest --data data\history --from 2026-07-01 --to 2026-11-27 --output reports\m36_parity

# options: --spread-points 160  --commission-per-lot 3.5  --slippage-points 20  --balance 10000
#          --leverage 200  --windows 4 (walk-forward)  --parameters my_profile.json
```

Keep about two weeks of history before `--from` for warm-up (the strategy reads 500 bars per timeframe; on H4 that
is about four months, and missing older bars only make the higher-timeframe levels less complete). Speed is about
5 seconds per trading day of M1 data on one core. Open `report.md` first; `setups.csv` explains every setup that
did not trade.

### Enabling demo orders (only for the Phase 4 acceptance tests)

1. Copy `xauusd_bot/config/profiles/m36_1_parity.toml` to, for example, `profiles/demo_trading.toml` and set
   `enable_auto_trading = true` in the copy. Every other value stays M36.1; the dashboards list any difference.
2. In PowerShell: `$env:XLS_PARAMETERS_FILE = "profiles\demo_trading.toml"` and
   `$env:XLS_TRADING_MODE = "MANUAL_APPROVAL"` (start with manual approval, not `FULL_AUTO`).
3. Optional: `$env:XLS_API_TOKEN = "<a long random string>"` in the engine *and* dashboard windows, so only your
   dashboards can approve.
4. In MT5 switch on *Algo Trading*. Start the engine and both dashboards. The header row **Can send orders** must say
   `YES (demo account)`; otherwise it lists exactly what is blocking.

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

## Phase 4 acceptance procedure (Exness DEMO account only)

| ID | How to run | Pass condition |
|---|---|---|
| E1 | Default settings, run the engine for a session | No order sent (I4 counts unchanged); READY setups appear as `READY SIGNAL` events |
| E2 | Run the M36.1 EA (validation build, auto trading off) on the same demo chart | When both show the same READY setup, entry, SL, TP, lots and RR match the EA dashboard, or every difference is explained |
| E3 | Place a manual BUY on XAUUSDm by hand, wait for a SELL setup | Risk engine shows `MANUAL BUY EXPOSURE CONFLICTS WITH EA SELL - BLOCKED`; nothing sent |
| E4 | Demo trading enabled, `MANUAL_APPROVAL`: approve one READY trade | One position in MT5 with magic 9261109, comment `XLS M36 <TF>`, SL/TP as shown; `ORDER_ACCEPTED` in the lifecycle log and CSV |
| E5 | Press **Reject** on the next proposal; then **STOP ALL TRADING** and wait for another | Rejected setup never sent; while stopped, `EXECUTION_BLOCKED EMERGENCY STOP is on: all new orders are blocked` and nothing sent; a red banner on both dashboards; resume only after typing `RESUME TRADING` |
| E5b | With the engine **stopped**, run `deploy\windows\stop_trading.ps1`, then start the engine | The dashboards show ALL TRADING STOPPED from the command line; nothing is sent until `resume_trading.ps1` |
| E6 | While our position is open, wait for another READY setup | `EXECUTION_BLOCKED This EA already has an open position...` |
| E7 | Log in to a real account with demo trading enabled | `Can send orders: NO`, nothing sent |
| E8 | During E4-E6, keep both dashboards open | Chart shows the setup's FVG and the entry / SL / TP lines, then the position; alerts appear for approval and order; after the trade closes it appears under Performance with the right net result |

Only after these pass on demo will we discuss `FULL_AUTO`, and only after a demo validation period agreed with you
will live trading be considered.

## Project status and history

See [`CHANGELOG.md`](CHANGELOG.md).
