"""Setup lifecycle parity with M36.1 UpdateSetupCandidates (lines 1105-1375)."""

from _scenario import Scenario, run_bearish_m5_setup

from xauusd_bot.core.models import LevelSource, LiquidityLevel, Timeframe
from xauusd_bot.strategy.lifecycle import PHASE_REJECTION_CONFIRMED

M5 = Timeframe.M5


def test_full_bearish_sequence_phases_and_ids():
    sc = Scenario()
    tf = M5
    sc.step()
    phases = []
    bars = [
        (100.0, 101.5, 99.8, 100.6),  # sweep
        (100.5, 100.6, 98.5, 98.6),  # displacement
        (98.6, 98.7, 97.6, 97.8),  # structure
        (97.8, 98.0, 97.0, 97.2),  # FVG
        (97.3, 97.9, 97.0, 97.5),  # away from FVG
        (98.0, 98.4, 97.8, 97.9),  # touch + rejection
    ]
    times = []
    for b in bars:
        times.append(sc.close_bar(tf, *b))
        sc.step()
        phases.append(sc.a().setup_phase)
    assert phases == [
        "WAIT POST-SWEEP DISPLACEMENT",
        "WAIT POST-DISPLACEMENT STRUCTURE",
        "STRUCTURE CONFIRMED - WAIT FVG",
        "FVG FOUND - WAIT RETRACEMENT",
        "WAIT FVG RETRACEMENT",
        PHASE_REJECTION_CONFIRMED,
    ]
    a = sc.a()
    assert a.candidate_id == f"SETUP_PDH_PERIOD_M5_{times[0]}"
    assert a.candidate_sweep_id == f"PDH_PERIOD_M5_{times[0]}"
    assert a.candidate_bearish and a.candidate_source_level == "PDH" and a.candidate_liquidity_price == 101.0
    assert (a.candidate_sweep_high, a.candidate_sweep_low) == (101.5, 99.8)
    assert a.candidate_sweep_confirmed_at == times[0] + 300
    assert a.candidate_displacement_time == times[1]
    assert a.candidate_structure_time == times[2]
    assert (a.candidate_fvg_time, a.candidate_fvg_lower, a.candidate_fvg_upper) == (times[3], 98.0, 98.5)
    assert a.candidate_rejection_time == times[5]
    assert sc.messages("Chronological BEARISH CLOSE BELOW PRIOR RANGE on M5")[0].endswith("level 98.500")
    assert sc.messages("No order sent in M33 validation build.")


def test_bullish_mirror_sequence():
    lvl = [LiquidityLevel("ASIAN LOW", 99.0, 0, LevelSource.ASIAN_SESSION, False)]
    sc = Scenario(levels=lvl)
    sc.step()
    for b in [
        (100.0, 100.2, 98.5, 99.4),  # sweep below 99, close back above
        (99.5, 101.5, 99.4, 101.4),  # bullish displacement
        (101.4, 102.4, 101.3, 102.2),  # close above prior high 101.5
        (102.2, 103.0, 102.0, 102.8),  # FVG: low 102.0 > displacement high 101.5
        (102.0, 102.1, 101.6, 102.05),  # touches 101.5-102.0, lower wick 0.4 >= 1.2 x 0.05
    ]:
        sc.close_bar(M5, *b)
        sc.step()
    a = sc.a()
    assert not a.candidate_bearish
    assert (a.candidate_fvg_lower, a.candidate_fvg_upper) == (101.5, 102.0)
    assert a.setup_phase == PHASE_REJECTION_CONFIRMED


def test_displacement_on_sweep_candle_does_not_count():
    sc = Scenario()
    sc.step()
    sc.close_bar(M5, 101.2, 101.5, 99.0, 99.1)  # sweep candle is itself a big bearish body
    sc.step()
    sc.close_flat(M5)
    sc.step()
    assert sc.a().candidate_displacement_time == 0
    assert sc.a().setup_phase == "WAIT POST-SWEEP DISPLACEMENT"


def test_wrong_direction_displacement_ignored():
    sc = Scenario()
    sc.step()
    sc.close_bar(M5, 100.0, 101.5, 99.8, 100.6)
    sc.step()
    sc.close_bar(M5, 98.6, 100.8, 98.5, 100.7)  # big bullish candle after a bearish sweep
    sc.step()
    assert sc.a().candidate_displacement_time == 0


def test_rejection_requires_close_in_setup_direction():
    sc = Scenario()
    sc.step()
    for b in [(100.0, 101.5, 99.8, 100.6), (100.5, 100.6, 98.5, 98.6), (98.6, 98.7, 97.6, 97.8),
              (97.8, 98.0, 97.0, 97.2)]:
        sc.close_bar(M5, *b)
        sc.step()
    sc.close_bar(M5, 97.9, 98.4, 97.8, 98.0)  # touches, long upper wick, but closes bullish
    sc.step()
    assert sc.a().setup_phase == "FVG TOUCHED - WAIT REJECTION"


def test_fvg_invalidated_by_close_through_far_edge():
    sc = Scenario()
    sc.step()
    for b in [(100.0, 101.5, 99.8, 100.6), (100.5, 100.6, 98.5, 98.6), (98.6, 98.7, 97.6, 97.8),
              (97.8, 98.0, 97.0, 97.2)]:
        sc.close_bar(M5, *b)
        sc.step()
    sc.close_bar(M5, 97.5, 98.8, 97.4, 98.7)  # closes above FVG upper 98.5
    sc.step()
    assert not sc.a().candidate_active and sc.a().setup_phase == "FVG INVALIDATED"
    assert sc.lifecycle() == ["INVALIDATED"]


def test_setup_expires_after_20_bars_from_sweep():
    sc = Scenario()
    sc.step()
    sweep_t = sc.close_bar(M5, 100.0, 101.5, 99.8, 100.6)
    sc.step()
    sc.close_flat(M5, 19)
    sc.step()
    assert sc.a().candidate_active  # sweep at shift 20: still alive
    sc.close_flat(M5)
    sc.step()
    a = sc.a()
    assert not a.candidate_active and a.setup_phase == "EXPIRED - SWEEP TOO OLD"
    # The lifecycle writes "SETUP EXPIRED", but UpdateRiskPreviews runs later in the same
    # cycle and resets it to "SETUP NOT READY" (lines 1708-1709), exactly as in the EA.
    assert sc.strategy.risk[M5].reason == "SETUP NOT READY"
    assert sc.lifecycle() == ["EXPIRED"]
    assert sc.messages(f"SETUP_ID=SETUP_PDH_PERIOD_M5_{sweep_t} | Setup expired on M5 after 21 bars")


def test_newer_sweep_on_same_timeframe_supersedes():
    sc = Scenario()
    sc.step()
    first = sc.close_bar(M5, 100.0, 101.5, 99.8, 100.6)
    sc.step()
    sc.close_flat(M5, 3)  # leave the duplicate window (sync gap) of the first sweep
    sc.step()
    second = sc.close_bar(M5, 100.0, 101.4, 99.8, 100.7)
    sc.step()
    assert sc.a().candidate_id == f"SETUP_PDH_PERIOD_M5_{second}"
    assert "SUPERSEDED" in sc.lifecycle()
    assert sc.messages(f"SETUP_PDH_PERIOD_M5_{first} | SUPERSEDED by newer sweep event PDH_PERIOD_M5_{second}")


def test_transitions_once_per_closed_bar():
    sc = Scenario()
    sc.step()
    sc.close_bar(M5, 100.0, 101.5, 99.8, 100.6)
    sc.step()
    before = list(sc.events)
    sc.step()  # same bars again: nothing new
    sc.step()
    assert sc.events == before


def test_entry_timeframes_only_m1_m5_m15_m30():
    sc = Scenario(timeframes=(Timeframe.H1,))
    sc.step()
    sc.close_bar(Timeframe.H1, 100.0, 101.5, 99.8, 100.6)
    sc.step()
    assert sc.strategy.sweeps.sweeps  # H1 sweeps are detected...
    assert not any(sc.strategy.analysis[tf].candidate_active for tf in Timeframe)  # ...but never start a setup


def test_lifecycle_csv_matches_m36_columns(tmp_path):
    from xauusd_bot.strategy.logbook import LogBook

    path = tmp_path / "XLS_M36_XAUUSDm_lifecycle.csv"
    book = LogBook("XAUUSDm", 3, None, path)
    book.now = 1_795_564_800 + 3661
    book.record_lifecycle("SETUP_X", "EXPIRED", "Sweep exceeded setup age; shift=21")
    assert path.read_text().strip() == "2026.11.25 01:01:01;XAUUSDm;SETUP_X;EXPIRED;Sweep exceeded setup age; shift=21"
    assert book.lifecycle_history == ["2026.11.25 01:01:01 | SETUP_X | EXPIRED | Sweep exceeded setup age; shift=21"]


def test_scenario_helper_reaches_rejection():
    sc = Scenario()
    run_bearish_m5_setup(sc)
    assert sc.a().setup_phase == PHASE_REJECTION_CONFIRMED
