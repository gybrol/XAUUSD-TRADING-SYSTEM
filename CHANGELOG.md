# Changelog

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
