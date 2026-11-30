# Checking that Python gives the same signals as M36.1

The brief asks for proof that the Python port produces the same signals as M36.1 on the
same historical data, with every discrepancy investigated. `xauusd-bot parity` does that:
it reads M36.1's own log from the MT5 Strategy Tester, replays the same bars through the
Python engine, and compares the two event by event.

What is compared: sweeps, duplicate-sweep suppression, setup start, superseding,
displacement, structure, FVG, FVG invalidation, rejection, expiry, invalidation, unlinked
observations, lifecycle events and (with `--trading`) orders. Both sides use M36.1's exact
wording, so the lines can be compared as text. Not compared by default: risk previews
(they depend on balance and spread modelling; add `--include risk_preview`), new-bar lines,
and the Python-only READY line.

## 1. Run M36.1 in the Strategy Tester

1. Copy `XAUUSD_MultiTimeframe_Liquidity_Sweep_EA_M36_1_MANUAL_EXPOSURE_LABEL_FIXED.mq5`
   to `MQL5\Experts` (*File > Open Data Folder* in MT5) and compile it in MetaEditor.
2. Delete the old `XLS_M36_XAUUSDm_lifecycle.csv` from the Common Files folder
   (`%APPDATA%\MetaQuotes\Terminal\Common\Files`), so the CSV holds this run only.
3. Open the Strategy Tester (Ctrl+R) and set:

   | Setting | Value |
   |---|---|
   | Expert | the M36.1 EA |
   | Symbol | XAUUSDm |
   | Timeframe | M5 (the EA scans all timeframes itself) |
   | Date | Custom period, e.g. 2026.10.01 to 2026.10.31 |
   | Modelling | **1 minute OHLC** (uses exactly the M1 bars the Python replay uses) |
   | Deposit / leverage | 10000 USD, 1:200 (pass the same `--balance` to the parity command) |
   | Inputs | defaults, with `InpPrintEvents = true`, `InpPersistLifecycleLog = true`, `InpEnableAutoTrading = false` |
   | Optimization / Visual mode | off |

4. Start, and wait for the test to finish.
5. In the tester's **Journal** tab, right-click > *Open*. This opens
   `...\Tester\Agent-127.0.0.1-3000\logs\`. The log is named after **today's** date
   (the day you ran the test), for example `20261130.log`. If the test ran past midnight,
   there are two files; pass both.

## 2. Copy the same history and compare

With the terminal still open (same account and server), in the project folder:

```powershell
# history from a month before the test start, so the replay has the same warm-up
.venv\Scripts\xauusd-bot.exe download --from 2026-09-01 --to 2026-11-01 --output data\parity

.venv\Scripts\xauusd-bot.exe parity --ea-journal "C:\...\Tester\Agent-127.0.0.1-3000\logs\20261130.log" `
    --data data\parity --from 2026-10-01 --to 2026-10-31 --output reports\parity_2026_10
```

Exit code 0 means identical, 1 means differences were found, and 2 means the check could
not run (for example, the wrong log file or a period outside the data).

Only the lifecycle CSV available? `--ea-lifecycle XLS_M36_XAUUSDm_lifecycle.csv` compares
lifecycle events only.

Ran the tester with `InpEnableAutoTrading = true`? Add `--trading`, so the Python replay
sends orders too. On XAUUSDm, the 100-point spread limit (defect D11) will block most of
them on both sides.

## 3. Reading the report

`reports\...\parity_report.md` has a table per event kind (M36.1 count, Python count,
matched, text differs, M36.1 only, Python only) and the **first difference** with a hint
where to look. `differences.csv` lists all of them, with the line number in the tester log.

* **Text differs**: the event happened on both sides, but a value in it differs (a price,
  a candle time, a bar count).
* **M36.1 only / Python only**: the event exists on one side.
* Start with the first difference: a missed sweep produces a chain of later differences.
* **Matched time offsets** shows how far apart matched events were stamped. M36.1 runs
  every second; the replay runs once a minute at the minute's open, so offsets of 0 to
  a few seconds are normal. The default tolerance is 90 s (`--tolerance`).

Send me `parity.json` and `differences.csv` (or the whole report folder) and I will trace
each difference to its cause in the source. Fixes to the Python port are made only where
it differs from M36.1. Defects in M36.1 itself stay as they are unless you approve a
switch for them.

## Known reasons for differences that are not port errors

* **Different bars**: the tester and the download must use the same server's history.
  Re-download right after the test, from the same terminal.
* **Tester start**: the EA starts with whatever history the tester loads before the start
  date. Events in the first hour can differ if the liquidity map needs older bars than
  the tester provided. Compare from a day after the tester start if so.
* **Exposure lines**: the first `SYMBOL_EXPOSURE` lifecycle line depends on the tester account.

## Live (demo) run against a replay: `xauusd-bot live-vs-replay`

The same comparison checks your demo run. While it runs, the live engine records its strategy
log (sweeps, setup steps, observations) with the broker server time. After the period, download
that period's history from the same terminal and replay it through the same engine:

```powershell
xauusd-bot download --from 2026-11-01 --to 2026-12-12 --output data\history   # start a month earlier: the replay needs the history before the period
xauusd-bot live-vs-replay --data data\history --from 2026-12-01 --to 2026-12-12 --output reports\live_vs_replay
```

Exit 0 means identical, 1 means differences, and 2 means it was not run (no database, or no live lines in that period).
The report uses the same files as `parity` (`parity_report.md`, `parity.json`, `differences.csv`), labelled
**Live** and **Replay**. It uses the profile in `XLS_PARAMETERS_FILE` (or `--parameters`), so the replay runs
with the settings the live engine used.

Not compared by default: lifecycle and order lines, which depend on the live account and fills, plus
risk previews, new-bar lines and the READY signal (`--include` adds them back).

How to read it:

* **Replay only** lines mean the live log has nothing at that time. Usually the engine was not running
  or not connected. The report lists engine start times, and `xauusd-bot demo-report` counts
  disconnections and restarts.
* **Live only** or **text differs** usually means different bars. The terminal can correct a bar after
  the live engine saw it, or a bar can arrive late. Download again and compare the candle named in the line.
* After an engine restart, the live engine starts with no candidates. The replay keeps the state it built,
  so setups in progress at a restart can differ.

This checks that the live run is consistent with a replay. It is not a parity check against
M36.1 (`xauusd-bot parity`), and it does not judge results.
