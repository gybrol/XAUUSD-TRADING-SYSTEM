# M36.1 defect switches

The Python port reproduces M36.1 exactly, defects included, so it can be checked against the
EA (`xauusd-bot parity`). Each defect from the analysis report that has a clear fix can be
switched on separately. **All switches are off by default**, and the engine logs a
`DEFECT_FIXES_ON` warning at start-up when any is on. Backtest and parity reports list the
switches that were on.

Turn a switch on in your profile (copy `xauusd_bot/config/profiles/m36_1_parity.toml`, edit,
and point `XLS_PARAMETERS_FILE` or `--parameters` at it):

```toml
[defect_fixes]
d2_m1_does_not_suppress_entry_timeframes = true
```

Before using a switch on demo, compare a backtest with and without it on the same history:

```powershell
xauusd-bot backtest --data data\history --from 2026-07-01 --to 2026-11-27 --output reports\m36_parity
xauusd-bot backtest --data data\history --from 2026-07-01 --to 2026-11-27 --parameters my_profile.toml --output reports\with_d2
```

| Switch | Defect | M36.1 behaviour (off) | With the switch on |
|---|---|---|---|
| `d2_m1_does_not_suppress_entry_timeframes` | D2 (critical) | The first timeframe to see a sweep keeps it. M1 candles close first, so a one-candle wick sweep is usually registered on M1 only, and M1 can never trade. | An M1 sweep no longer suppresses the same excursion on M5, M15, M30 or H1, so M5 gets its own candidate. Duplicates among M5 and above are still suppressed, as before. |
| `d3_fvg_checks_after_rejection` | D3 (critical) | After the rejection candle, FVG expiry and the close-through check stop. A setup can be entered many bars later, even after a candle closed through the FVG. | Both checks continue on every new bar. A close through the far edge invalidates the setup (`FVG INVALIDATED`), and the risk preview is cleared. |
| `d4_no_recreate_after_invalidation` | D4 (critical) | An invalidated candidate is recreated from the same still-active sweep a second later, with the same ID and its progress reset, and can be invalidated again every second. | A candidate that expired or was invalidated is not recreated from that sweep. A newer sweep still starts a new candidate. |
| `d5_strongest_sweep_source` | D5 (critical) | When one candle sweeps several levels, the candidate takes the last registered one, usually the weakest (M15 swing). Two levels sharing a name produce identical sweep IDs. | The candidate takes the strongest source swept by that candle (PDH/PDL 15, Asian 13, H1 swing 11, M15 swing 8). On an ID collision, the level price is appended (`H1 SWING HIGH_PERIOD_M5_<time>@101.200`). |
| `d6_m1_does_not_block_entry_timeframes` | D6 (critical) | M1 runs its own candidate and never trades, so its only effect is negative: an active opposite-direction M1 candidate is a "symbol-wide direction conflict" that zeroes the M5/M15/M30 quality score and fails their risk preview. | Your choice "Stop M1 blocking trades": an M1 candidate no longer counts as a conflict for M5/M15/M30, and the dashboards' "both directions active" flag ignores it. M1 stays display-only: it still never trades, and its own score is still zeroed by an opposite M5/M15/M30 candidate or a missing M5/M15 parent. Opposite candidates among M5/M15/M30 still block each other, as before. |

## How the switches interact

* **D2 works best with D5.** Once M5 can register its own sweep, an M5 candle often sweeps
  more than one level (for example PDH and the Asian low). Without D5, the candidate takes the
  last one registered, which can be the weaker level in the opposite direction. The tests
  include such a case: with D2 alone, the setup follows the Asian-low sweep and is then
  superseded, so nothing trades. With the Asian levels off, D2 alone trades the M5 PDH setup.
* **D2 can also cost trades, because superseding is unchanged** (D15): a newer sweep on the
  same timeframe still replaces the candidate, even one at the ready stage. With D2 on, M5
  registers many more sweeps (everything M1 used to take), so an M5 setup is superseded more
  often. In the test history, the M5 displacement candle also sweeps the Asian high: with
  D2 alone or D2+D5, that sweep supersedes the PDH setup and nothing trades. The same history
  trades under M36.1 behaviour, because M1 had already taken the Asian sweeps.
  Fixing this needs a rule for when a newer sweep may replace a candidate, for example
  "only before structure is confirmed" or "only in the same direction". That changes the
  strategy, so it is your decision. Until then, judge D2 with a backtest on real history.

## Not switched (yet)

* **D1** (D1 and W1 never vote in the HTF priority) needs a design decision about what the
  fixed behaviour should be. It is waiting on your answer, and will get a switch after that.
* **D6** has a switch for the option you chose ("Stop M1 blocking trades"). True M1 refinement
  (an M1 rejection letting an M5/M15 setup enter earlier) is not built; it can follow once demo
  results exist.
* **D11** (the spread limit of 100 points is below typical XAUUSDm spreads): this is the
  `max_spread_points` parameter, not a code defect. Change it in your profile if you decide
  to. The change is logged as "parameters changed from M36.1".
* D7 (log flooding) is already handled in the Python executor: each block reason is
  logged once per setup. D8 (labels) is cosmetic and kept for parity.
