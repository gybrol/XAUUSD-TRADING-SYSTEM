# Changelog

## 0.16.0 - Phase 16: phone and web app (Netlify)

Added
* `webapp/`: a phone and web app (React, TypeScript, TradingView Lightweight Charts) for Netlify, installable on a
  phone's home screen (PWA). Tabs: Home (account, mode, STOP ALL TRADING, positions), Scan (high-confidence setups
  with entry / SL / TP / lots / RR and the score breakdown; Trade and Skip in Manual mode), Chart (M1-H4 with the
  bot's liquidity levels, FVG, sweeps, trade lines and trade markers, plus EMA 20/50/200, Bollinger, RSI, MACD),
  Trades (results, closed trades, orders, activity), Settings (confidence level, sign out).
* `api/app_api.py`: the app server on 127.0.0.1:`XLS_APP_PORT` (8766), started by `engine` and `service` when
  `XLS_APP_PASSWORD` is set. Password sign-in exchanged for a signed 7-day token, login lockout, CORS limited to
  `XLS_APP_ORIGINS`. Routes: login, overview, scan, chart, events, mode, confidence, trade, skip, stop, resume.
  The dashboards' `/api/commands` route is not exposed there; the local API on 8765 is unchanged.
* `execution/app_control.py`: trading mode and confidence level kept in the database, so the app can change them
  while the engine runs. Auto needs `START AUTO TRADING`. The confidence level only raises M36.1's 70 (default
  80) and applies to Manual and Auto. Engines started without app controls (tests, backtests) are unchanged.
* `xauusd-bot app-demo`: try the app on a simulation (generated prices with a textbook setup every other day,
  simulated broker, separate database). In Manual mode it pauses up to 90 s for your tap.
* `netlify.toml`, `docs/WEB_APP.md` (Netlify, ngrok / Cloudflare tunnel, phone install, troubleshooting).
* 16 Python tests and 6 indicator tests (vitest).

Unchanged
* Demo-only: live accounts are still refused. Orders still need `enable_auto_trading = true` in the profile on
  the PC. No code can close or modify positions. Order code stays in `mt5_connector/order_execution.py`.

## 0.15.0 - Phase 15: free online preview (no VPS)

Added
* `dashboard/preview.py`: `PreviewClient` has the same methods as `ApiClient`, served by an engine running inside
  the web app on generated prices (`SyntheticProvider`, trading permission reported off, SIGNAL_ONLY, auto trading
  off). Every command (approve, reject, stop, resume) is refused and nothing is queued.
* `streamlit_app.py` (the Streamlit Community Cloud entry point) starts the web dashboard with `XLS_PREVIEW=1`.
  In preview, the web dashboard hides STOP ALL TRADING and shows a red "ONLINE PREVIEW" banner.
* `requirements.txt` for the preview only: no MetaTrader5, no PySide6. The Windows install still uses
  `pyproject.toml`.
* `docs/NO_VPS.md`: the clicks to deploy the preview for free, and how to run the real bot on your own Windows
  PC with the Exness demo account.
* 3 new unit tests (335 in total).

Checked here
* A fresh Python environment with only `requirements.txt`, running `streamlit run streamlit_app.py` as Streamlit
  Cloud does. The first page took 2.8 s, memory was about 245 MB, there was no STOP button and the preview
  banner was shown.
* The actual Streamlit Cloud deploy is not done here, because it needs your Streamlit and GitHub sign-in.

## 0.14.0 - Phase 14: live demo run against a replay

Added
* `xauusd-bot live-vs-replay --data --from --to [--tolerance] [--include] [--parameters] [--output]`. It compares the
  live engine's strategy log in the database (server time) with a replay of the same period on history
  downloaded from the same terminal. Lifecycle and order lines are not compared by default, because they depend
  on the live account and fills.
* `parity/live.py`: `live_log`, `engine_starts`, `LIVE_IGNORED`, and the likely causes for a live run.
* The parity report takes side labels. The live report says "Live" and "Replay" in the Markdown, the statuses
  and the CSV columns. Lines missing from the live log point to downtime first.
* `parity` and `live-vs-replay` share one history and settings setup (`_replay_setup`).
* 4 new unit tests (332 in total). With the same bars the result is identical. With an hour removed from the
  live log, the first difference is "Replay only" in that hour, with the downtime hint.

Not checked
* No real demo log exists here. The live side in the tests is the log a run writes, stored the way the live
  engine stores it.
* Database growth was measured first: 17 events in 90 s of a synthetic engine run. The database needs no
  clean-up job.

## 0.13.0 - Phase 13: demo validation report

Added
* `xauusd-bot demo-report [--since] [--output]`: `demo_report.md`, `demo_report.json` and `orders.csv` built
  from the database. It covers account type and data source; orders by status and mode, rejection return
  codes, unknown outcomes and re-entries; execution quality (slippage in points, positive = worse than
  planned; send time in ms; spread at send); stability counts; why ready setups were not sent; the closed-trade
  statistics and breakdown from the latest snapshot; and the manual checks only you can confirm.
* It warns when the records come from SYNTHETIC/BACKTEST data or a non-DEMO account.
* Evidence only: no pass marks, no readiness verdict. Live accounts stay refused by this build.
* The executor stores `planned_entry`, `spread_points_at_send`, `point` and `send_ms` with each order
  (`Repository.add_order_detail`, `Repository.all_orders`). The request sent to the broker is unchanged.
* 6 new unit tests (328 in total).

Checked here
* Unit tests, and the command on the database of a live synthetic engine run (engine start and an emergency
  stop counted; the SYNTHETIC warning shown). No real demo data exists here, so the slippage and send-time
  figures have only been seen from the paper broker (0 points, under 1 ms).

## 0.12.0 - Phase 12: emergency STOP ALL TRADING

Added
* `execution/stop_control.py`: one stop latch in the database (`stop_all_trading`, `resume_trading`,
  `is_stopped`, `stop_info`). It keeps the Phase 4 flag name, so a pause set by an earlier version still holds.
  It records when, from where and why, and logs `EMERGENCY_STOP` / `TRADING_RESUMED` (alerts: CRITICAL /
  WARNING, so Telegram sends them too).
* Stop from anywhere, without the engine: the API sets the latch itself when a dashboard sends STOP, and
  `xauusd-bot stop-trading [--reason]` writes it straight to the database. Windows: `stop_trading.ps1`.
* Resume only on purpose: RESUME must carry `confirm: "RESUME TRADING"` (dashboards ask you to type it);
  `xauusd-bot resume-trading --confirm`; `resume_trading.ps1` asks for the text. Anything else is refused.
* Dashboards: a red STOP ALL TRADING button that is always visible (web sidebar; desktop, above the tabs),
  works even with no snapshot, and a red banner while stopped.
* 7 new unit tests (322 in total).

Changed
* PAUSE / "Pause new orders" is now STOP ALL TRADING. While it is on, an approval waiting in MANUAL_APPROVAL
  is cancelled and a new approval is needed after resuming. The block reason is now
  `EMERGENCY STOP is on: all new orders are blocked`. Health reports when and from where the stop was set.
* A RESUME command without the confirmation is refused (it used to resume at once).

Not changed
* Open positions are not closed or modified: their stop loss and take profit stay at the broker.

Checked here
* Unit tests, plus a live run on synthetic data with a paper broker: stop from the command line while the
  engine ran, an unconfirmed resume refused, a confirmed resume through the API, and the three alerts raised.
  The desktop dashboard (offscreen) and the web dashboard (Streamlit AppTest) showed the button, the banner and
  the typed resume. The PowerShell scripts are not run here (no Windows): check them in E5b on your VPS.

## 0.11.0 - D6 switch: an opposite M1 candidate no longer blocks trades (off by default)

Added
* `d6_m1_does_not_block_entry_timeframes` in `[defect_fixes]`, from your decision "Stop M1 blocking trades".
  When on, an active opposite-direction M1 candidate is not a symbol-wide direction conflict for M5/M15/M30:
  it no longer zeroes their quality score or fails their risk preview, and the snapshot's `symbol_conflict`
  flag ignores M1. M1 still never trades. Off = exact M36.1 behaviour; the parity profile lists it as false.
* 4 new unit tests (315 in total): the switch off reproduces M36.1 (an opposite M1 candidate blocks a ready M5
  sell); on, the same M5 sell is sent while M1 stays active and display-only; real conflicts among M5/M15/M30
  still block.

Checked here
* On the crafted test history the backtest result is the same with the switch on or off (one trade); that
  history has no opposite M1 candidate. Its effect on real XAUUSDm history is not measured yet.

## 0.10.0 - Phase 10: performance by side, timeframe and liquidity source

Added
* `audit/performance.py`: `source_group`, `trade_context` and `breakdown`. Closed trades are grouped overall,
  by side, by entry timeframe and by liquidity source, each with trades, wins, win rate, net, profit factor,
  average R and average planned reward/risk (brief part 16).
* The executor stores `planned_risk_money` and `planned_reward_risk` in the order record it keeps (the request
  sent to the broker is unchanged). `Repository.accepted_orders()` reads them back.
* The engine snapshot's performance part has a `breakdown`, and each recent trade carries its `setup_id` and
  `source`. Both dashboards show a breakdown table and a Source column in the trade list.
* Backtest `summary.json` has `breakdown`; `report.md` has a "Long/short, timeframe and liquidity source" table.
* 8 new unit tests and one extended (311 in total).

Not estimated
* R needs the planned risk. A trade without it (no matching order of this bot, or an order stored before
  0.10.0) shows `-` for R and planned RR and is grouped under source "Unknown". The number of trades with a
  known R is shown next to the average.

No strategy change. Trading defaults unchanged (auto trading off, demo only).

## 0.9.0 - Phase 9: M36.1 defect switches (all off by default)

Added
* `config/defect_fixes.py`: `DefectFixes` with four switches, read from a `[defect_fixes]` section of the profile
  (the parity profile lists them, all false). Kept apart from `M36Parameters`, which still holds exactly
  M36.1's 42 inputs.
  * `d2_m1_does_not_suppress_entry_timeframes`: an M1 sweep no longer suppresses the same excursion on
    M5/M15/M30/H1.
  * `d3_fvg_checks_after_rejection`: FVG expiry and far-edge close still checked after rejection.
  * `d4_no_recreate_after_invalidation`: an ended candidate is not recreated from the same sweep.
  * `d5_strongest_sweep_source`: strongest swept level wins within one candle; colliding sweep IDs get
    `@price`.
* The engine logs `DEFECT_FIXES_ON` (warning) and shows the switches in the snapshot. Backtest reports and
  parity inputs list them. `engine`, `backtest` and `parity` read them from the same profile.
* `docs/DEFECT_SWITCHES.md`: what each switch changes, how they interact, and what is not switched (D1, D6:
  design decisions needed; D11 is a parameter).
* 15 new unit tests (303 in total). Every pinned-defect test still passes with the switches off.

Changed (no behaviour change)
* FVG expiry and invalidation moved into one helper used before and, with D3 on, after rejection.
* The liquidity source points (PDH/PDL 15, Asian 13, H1 11, M15 8) are one shared function, used by the
  quality engine and the D5 switch.

Finding
* D2 on its own can cost trades: M5 then registers the sweeps M1 used to take, and a newer M5 sweep supersedes
  the current candidate (D15, unchanged). On the crafted test history, M36.1 behaviour trades and D2 (with or
  without D5) does not. A rule for superseding is a strategy decision and is left open.

## 0.8.0 - Phase 8: signal parity with M36.1

Added
* `xauusd-bot parity --ea-journal <tester log> [--ea-lifecycle <csv>] --data --from --to [--tolerance]
  [--include risk_preview|new_bar] [--trading] [--balance] [--spread-points] [--parameters] --output`.
* Readers for the Strategy Tester journal (UTF-16 or UTF-8, `[XLS M36]` lines with the simulated time) and the
  lifecycle CSV.
* Comparer: classifies each line into 18 kinds; matches identical text within a time tolerance (the seconds
  inside lifecycle lines are ignored); pairs same-kind, same-ID lines as "text differs"; the rest are "M36.1 only"
  or "Python only". Report: `parity_report.md` (table, first difference with a hint), `parity.json`,
  `differences.csv` (with the tester log line number).
* Backtest replays can run without orders (`trading=False`, SIGNAL_ONLY, the profile's own
  `enable_auto_trading`) and return the full strategy log.
* `Repository.all_events()` (no row limit). `docs/PARITY.md`.
* 34 new unit tests (288 in total).

Fixed
* Backtest reports counted lifecycle events from at most the last 1,000 events (`Repository.events` caps its
  limit). They now count all of them.
* Backtests no longer switch off `print_events` in the replayed parameters, so the engine's
  "parameters changed from M36.1" check only ever sees `enable_auto_trading` (trading replays only).

Not verified here: a real M36.1 Strategy Tester log. The comparer was tested on journals built from the Python
log (UTF-16, stamped one second later) with values changed and events removed.

## 0.7.0 - Phase 7: Windows VPS service

Added
* `xls.env` settings file, read at start-up by every command (environment variables win); `xls.env.example`
  with the safe defaults. New settings: `XLS_ENV_FILE`, `XLS_BACKUP_DIR`, `XLS_BACKUP_KEEP_DAYS`,
  `XLS_BACKUP_EVERY_HOURS`, `XLS_WATCHDOG_SECONDS`, `XLS_TELEGRAM_BOT_TOKEN`, `XLS_TELEGRAM_CHAT_ID`,
  `XLS_TELEGRAM_SEVERITIES`.
* `xauusd-bot service`: runs the engine as a child process; restarts it after 5 s doubling to 5 min (reset after
  10 min of running); restarts an engine whose snapshot is older than the watchdog limit; stops it cleanly through
  `engine.stop`; backs up the database on schedule; writes `data/service_status.json`; logs `SERVICE` events.
* Engine and service each take an OS file lock: a second engine on the same database exits with code 3.
* `xauusd-bot stop [--wait N]`, `xauusd-bot health [--json]` (exit 0 OK, 1 warning, 2 critical),
  `xauusd-bot backup` (SQLite online backup, pruning that always keeps the newest copy).
* Optional Telegram alerts (off unless token and chat ID are set), rate-limited, no history replay, retried on
  failure, token kept out of logs.
* New alerts: engine restarted by the watchdog, engine process ended, backup failed, service start / stop.
* `deploy/windows/`: `install.ps1`, `register_tasks.ps1` (Task Scheduler at logon, restart on failure),
  `start.ps1`, `stop.ps1`, `status.ps1`, `uninstall.ps1`. `docs/VPS_SETUP.md`.
* 30 new unit tests (254 in total).

Not tested here: the PowerShell scripts and the Windows file lock (no Windows or PowerShell in this
environment). The supervisor itself was run here on synthetic data: an engine killed with SIGKILL was
restarted after 5 s, a second service and a second engine refused to start, and `xauusd-bot stop` stopped both
cleanly.

## 0.6.0 - Phase 6: backtesting

Added
* `xauusd-bot download --from --to --output`: copies all nine timeframes plus 600 warm-up bars from the MT5
  terminal to `<SYMBOL>_<TF>.csv`, and the symbol's digits, point, volume limits and contract size to
  `<SYMBOL>_spec.json`.
* `xauusd-bot backtest --data --from --to [--spread-points] [--commission-per-lot] [--slippage-points] [--balance]
  [--leverage] [--windows N] [--parameters] --output`: replays M1 history through the live engine (FULL_AUTO, in
  memory) on a simulated broker and writes `report.md`, `summary.json`, `trades.csv`, `equity.csv`, `setups.csv`.
* CSV loader for this project's files and MT5 *Export Bars* files; missing timeframes are aggregated from M1.
* Simulated broker: bid/ask fills with slippage, invalid-stop and margin rejections, SL/TP on M1 high/low (sell
  side on ask), gap fills at the open, SL assumed when SL and TP share one bar (counted as ambiguous), commission
  per side, open positions closed at the end (counted).
* Report: return, max equity drawdown, win rate, profit factor, expectancy, average R, exit reasons, trades by
  timeframe, every fully confirmed setup with the reason it was not traded, parameters changed from M36.1,
  known differences from live trading.
* Walk-forward over N consecutive windows with fixed parameters (no optimisation).
* `Engine(light=True)`: same trading pipeline without snapshot, chart, performance or candle-validation work.
* 24 new unit tests (224 in total), including a full trade through the real engine on crafted M1 history and the
  D11 spread block.

Notes
* The first crafted history could not trade: an M1 bar showed the PDH sweep first, so the M5 sweep was suppressed
  and only an M1 setup (never executable) existed. This is M36.1 behaviour (defect D2) and was not changed; the
  test history splits the sweep so that no single M1 bar sweeps the level.
* On random-walk synthetic data the strategy produced confirmed setups but no trades (most failed the
  reward/risk minimum). Real XAUUSDm history is needed for meaningful results.

## 0.5.0 - Phase 5: dashboards (chart, alerts, performance)

Added
* Re-entry switch `XLS_ALLOW_SETUP_REENTRY` (default false = one order per setup ID). When true, the EA's re-entry
  after a closed trade is allowed as a new numbered attempt. Orders table schema 3 (`attempt` column), migrated
  automatically from schema 2. An order with an unknown outcome still blocks every further attempt.
* Price chart on both dashboards (M1, M5, M15, M30, H1, H4) with liquidity levels, active FVG, sweeps, preview
  entry/SL/TP and this bot's positions. `GET /api/chart?tf=M5&bars=120`; the engine stores 300 bars per timeframe.
* Alerts: `audit/alerts.py` classifies events; `GET /api/alerts?after_id=N`. Web toasts and desktop Windows
  notifications for new alerts only (history is not replayed at start-up).
* Performance: closed trades from the deal history by position ID (so SL/TP exits are included), win rate, profit
  factor, averages, largest win/loss, max drawdown, today's result, equity curve.
* Daily guard state changes are logged as `RISK` events (and alerts).
* Web dashboard reorganised into sidebar views; desktop gains Chart, Performance and Alerts tabs.
* Deal records carry `position_id` and `reason` (SL, TP, client, expert...).
* 11 new unit tests (200 in total).


## 0.4.0 - Phase 4: risk engine and demo-only execution (signal-only by default)

Added
* `risk/preview.py`: CalculateRiskPreview with the EA's gate order and reason texts, using the broker's own
  profit and margin calculations (fails closed if either is unavailable).
* `risk/daily_guard.py`, `risk/exposure.py`, `risk/volume.py`: GetDailyGuardStatus, GetExternalSymbolExposure,
  AuditExposureChanges, ManualExposureAllowsDirection, GetManualExposureBreakdown, HasOtherEAExposure,
  HasOurOpenExposure, NormalizeVolumeToStep.
* `execution/executor.py`: ExecuteSelectedCandidate in three modes (SIGNAL_ONLY default, MANUAL_APPROVAL,
  FULL_AUTO), with approve / reject / pause / resume commands and an orders table.
* `mt5_connector/order_execution.py`: the only module that sends orders (market deal with SL/TP). It re-checks
  that the account is DEMO immediately before sending.
* `execution/paper.py` and `engine --synthetic --paper`: in-memory fills for trying the pipeline without MT5.
* MT5 provider: positions, pending orders, deals, order_calc_profit, order_calc_margin.
* API: `POST /api/commands` and `GET /api/commands/{id}`, optional `XLS_API_TOKEN`.
* Dashboards: Trading section (web) and tab (desktop) with mode, blockers, pause/resume, approval card, risk table,
  exposure and daily guard, orders; header row "Can send orders".
* `core/mqlmath.py`: MathRound / NormalizeDouble rounding (halves away from zero). The spread in points now uses it.
* 70 new unit tests (189 in total), including the order-containment tests in `test_no_order_code.py`.

Safety layers beyond M36.1 (documented in the README)
* Non-DEMO accounts are refused in this build, regardless of `demo_account_only`.
* At most one order per setup ID (orders table written before sending).
* Pause switch; EXECUTION_BLOCKED and the risk-preview log line are recorded on change, not every second.

Known differences from the EA (not strategy changes)
* MT5's Python API has no equivalent of `MQL_TRADE_ALLOWED` (the EA's own "Allow Algo Trading" box); the account's
  expert-trading permission (`trade_expert`) is checked in its place, with the terminal and account permissions.
* When the symbol allows neither FOK nor IOC filling, the MQL5 trade class keeps its default; this port uses RETURN.
* The daily-guard history query extends one day past the last tick time so no just-filled deal is missed; this can
  only make the guard stricter.
* The Phase 3 text `RISK ENGINE NOT YET MIGRATED` is replaced by the real risk engine. If broker state cannot be read
  in a cycle, a confirmed setup shows `BROKER STATE UNAVAILABLE - BLOCKED`.


## 0.3.0 - Phase 3: entry and quality engine (parity mode, no trading)

Added
* `strategy/quality.py`: the nine scoring categories, CalculateSetupQuality with the M1-parent and
  opposing-setup rules, TimeframePreferenceScore, SelectBestQualityTimeframe and RecordQualityAudit.
  Each score is kept with its breakdown and the reason when it was forced to 0.
* `strategy/diagnostics.py`: QualityBreakdown (EA layout plus NEXT step) and SetupDiagnostic (DETAIL line).
* `strategy/lifecycle.py`: the first lines of CalculateRiskPreview, run every cycle as UpdateRiskPreviews does.
  The rest of the function (stop, target, volume, daily guard) is Phase 4.
* Snapshot: per-candidate score breakdown, explanation and diagnostic, selector result and quality audit.
  New score changes are also written to the event log under `QUALITY` (the EA only shows them on the chart).
* Dashboards: score column and detail in the setup table, a quality breakdown table, selector line, audit list,
  and a note that READY is impossible before the Phase 4 risk engine.
* 19 new unit tests.

Changed
* A setup's risk reason now shows `SETUP NOT READY` after it expires, not `SETUP EXPIRED`. This matches the EA:
  UpdateRiskPreviews runs later in the same cycle and resets the reason (lines 1708-1709). The Phase 2 test was
  updated to match.


## 0.2.0 - Phase 2: strategy migration (parity mode, no trading)

Added
* `strategy/market_view.py`: one fetch per timeframe per cycle; `CopyRates` and `iBarShift` equivalents.
* `strategy/analysis.py`: ATR (simple mean of true range), AnalyzeOneTimeframe, CalculateOTE,
  FindLatestConfirmedSwing, UpdateConfirmedStructure, GetHTFDirectionalPriority.
* `strategy/sweeps.py`: DetectSweeps, RegisterSweep (duplicate suppression, 16-event ring), ExpireSweeps.
* `strategy/lifecycle.py`: UpdateSetupCandidates with FindPostSweepDisplacement and FindPostDisplacementStructure,
  identical phase strings.
* `strategy/logbook.py`: M36.1 log wording, setup/lifecycle histories, lifecycle CSV with M36.1 columns.
* `strategy/engine.py`: strategy step in the EA's order; wired into the engine after the liquidity map.
* Dashboards: setup lifecycle table, multi-timeframe analysis, sweeps, HTF priority and direction-conflict flag.
* 36 new unit tests (100 in total), including `test_m36_defects_pinned.py`.

Known differences from the EA (by construction, not strategy changes)
* All lookups in a cycle use the same bars; the EA re-copies rates several times per cycle.
* `iBarShift` searches the bars loaded this cycle (500 by default). A time older than that returns a shift beyond
  every expiry limit, so the outcome matches; only the shift printed in an expiry message can differ.
* Chart drawing (FVG rectangles, OTE lines) is replaced by the dashboards.


## 0.1.0 - Phase 1: MT5 foundation (no trading)

Added
* Parameters: all 42 M36.1 inputs with identical defaults, M36.1 `OnInit` validation, parity profile
  `m36_1_parity.toml`, start-up logging of any parameter that differs from M36.1.
* MT5 connector (read-only): connection with reconnect backoff, symbol selection, symbol specification,
  tick, account and terminal information, read-only activity counts for acceptance test I4.
* Nine-timeframe scanner (M1 to MN1) equivalent to `ScanAllTimeframes` / `ScanOneTimeframe`.
* Candle validation (report only): OHLC consistency, duplicate and out-of-order bars, zero-range bars,
  misaligned bar times, intraday versus weekend gaps.
* Liquidity map ported from M36.1 lines 429-594 (PDH/PDL, Asian high/low, H1 and M15 swings), with the same
  build order, 2-point de-duplication, 4-per-side swing limit and 5-second rebuild cadence.
* Server-time helpers and measured server UTC offset.
* Engine loop, SQLite snapshot and event store, local read-only FastAPI.
* Streamlit web dashboard and PySide6 desktop dashboard reading the same API.
* Synthetic data provider for trying the dashboards without MT5.
* Parity helper: `tools/mql5/M36_LevelDump.mq5` and `tools/compare_levels.py`.
* 64 unit tests, including a check that no order code exists in the package.

Known M36.1 behaviours reproduced on purpose (see `docs/M36_1_analysis.html`): Asian levels cover today only
and appear after the session ends (D14); PDH/PDL use D1 shift 1; levels carry no mitigation state (D15).
