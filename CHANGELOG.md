# Changelog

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
