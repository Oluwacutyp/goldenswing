"""QM subset denominators are counted, never implied.

Conviction/pattern subset n read alone hid the kept
population it was drawn from, qualifiers overlap dropped,
invalid rows absorbed as honest exclusions, and indecision
patterns falling between aligned and against.  Every
subset now reconciles qualifying + excluded_valid +
invalid == denominator at rows and kept stages.
Forecast BLOCKED, live_allowed=false; no gate change.
"""
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _load(name):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


checklist = _load("qm_checklist_replay")
validity = _load("qm_validity_replay")
candles = _load("candles_replay")

PARAMS = SimpleNamespace(max_retrace_bars=4, max_hold_bars=10)


def _frame():
    return pd.DataFrame([
        {"touch": 0, "dir": 1, "time": pd.Timestamp("2026-01-01"),
         "r": 1.0, "wait": 2, "qm_level": 4000.0, "_tc": None,
         "conviction": 3.5, "rej": True},
        {"touch": 5, "dir": 1, "time": pd.Timestamp("2026-01-02"),
         "r": -1.0, "wait": 9, "qm_level": 4000.0, "_tc": None,
         "conviction": 0.5, "rej": False},
        {"touch": 20, "dir": -1, "time": pd.Timestamp("2026-01-03"),
         "r": 0.5, "wait": float("nan"), "qm_level": 4000.0,
         "_tc": None, "conviction": float("nan"), "rej": None},
        {"touch": 40, "dir": 1, "time": pd.Timestamp("2026-01-04"),
         "r": 2.0, "wait": 4, "qm_level": 4000.0, "_tc": None,
         "conviction": 4.0, "rej": 1},
    ])


def test_checklist_subsets_reconcile_rows_and_kept():
    R = _frame()
    subsets = checklist.subset_denominators(R, [0, 2, 3], PARAMS)
    for label, counts in subsets.items():
        for stage in ("rows", "kept"):
            assert counts[f"{stage}_qualifying"] + counts[
                f"{stage}_excluded_valid"] + counts[
                f"{stage}_invalid"] == counts[stage], label
        assert counts["overlap_dropped_qualifying"] == (
            counts["rows_qualifying"]
            - counts["kept_qualifying"])
    conv3 = subsets["conviction>=3"]
    assert conv3["rows_qualifying"] == 2
    assert conv3["rows_excluded_valid"] == 1
    assert conv3["rows_invalid"] == 1  # NaN, not below-threshold
    assert conv3["kept"] == 3
    assert conv3["kept_qualifying"] == 2
    assert conv3["share_of_kept"] == round(2 / 3, 4)
    clock = subsets["current clock expiry"]
    assert clock["rows_qualifying"] == 2
    assert clock["rows_invalid"] == 1  # NaN wait
    rej = subsets["rejection candle"]
    # rej=1 is invalid, never truthy-qualifying.
    assert rej["rows_qualifying"] == 1
    assert rej["rows_invalid"] == 2
    no_rej = subsets["no rejection"]
    assert no_rej["rows_qualifying"] == 1
    assert no_rej["rows_invalid"] == 2


def test_checklist_duplicate_index_refused():
    R = _frame()
    R.index = [0, 0, 1, 2]
    try:
        checklist.subset_denominators(R, [0], PARAMS)
    except ValueError:
        pass
    else:
        raise AssertionError("duplicate index must refuse")


def test_checklist_overlap_dropped_qualifiers_named():
    R = _frame()
    subsets = checklist.subset_denominators(R, [0], PARAMS)
    conv4 = subsets["conviction>=4"]
    assert conv4["rows_qualifying"] == 1
    assert conv4["kept_qualifying"] == 0
    assert conv4["overlap_dropped_qualifying"] == 1
    assert conv4["share_of_kept"] == 0.0


def test_checklist_mask_and_stats_print_denominator(capsys):
    R = _frame()
    mask = checklist.subset_mask(R, "conviction>=3", PARAMS)
    assert list(mask) == [True, False, False, True]
    subsets = checklist.subset_denominators(
        R, list(R.index), PARAMS)
    checklist.stats(R[mask], "conviction>=3",
                    subset=subsets["conviction>=3"])
    out = capsys.readouterr().out
    assert "of_kept=4" in out
    assert "excluded_valid=1" in out
    assert "invalid=1" in out
    assert "H1(n=" in out and "H2(n=" in out


def test_validity_halves_reasons_conviction_denominators():
    trades = [
        {"touch": 0, "exit": 5, "r": 1.0, "reason": "tp",
         "wait_retrace": 0, "wait_pattern": 0, "hold": 5,
         "conviction": 0.8},
        {"touch": 9, "exit": 12, "r": -1.0, "reason": "sl",
         "wait_retrace": "junk", "wait_pattern": 1, "hold": 3,
         "conviction": None},
        {"touch": 60, "exit": 65, "r": 0.5, "reason": ["junk"],
         "wait_retrace": 1, "wait_pattern": 1, "hold": 5,
         "conviction": 7.0},
    ]
    out = validity.stats(trades, 100)
    assert out["half1"]["denominator_kept"] == 3
    assert out["half1"]["rows"] == 2
    assert out["half1"]["excluded_rows"] == 1
    assert out["half2"]["rows"] == 1
    assert out["half1"]["rows"] + out["half2"]["rows"] == 3
    assert out["exit_reasons"] == {"tp": 1, "sl": 1}
    denom = out["exit_reason_denominator"]
    assert denom["kept"] == 3 and denom["invalid_reason"] == 1
    assert denom["reasons"]["tp"]["share_of_kept"] == round(1 / 3, 4)
    conv = out["conviction_denominator"]
    assert conv == {"kept": 3, "present": 1, "missing": 1,
                    "invalid": 1,
                    "share_present_of_kept": round(1 / 3, 4)}
    assert out["wait_retrace_denominator"] == {
        "kept": 3, "measured": 2, "invalid": 1}
    assert out["wait_retrace_max"] == 1


def test_validity_death_stage_sample_denominator():
    engine = SimpleNamespace(
        deaths_total=10,
        deaths=[{"stage": "pattern"}, {"stage": "pattern"},
                 {"stage": "retrace"}, {"stage": None},
                 "junk"])
    out = validity.death_stage_accounting(engine)
    assert out["deaths_total"] == 10
    assert out["journaled_sample"] == 5
    assert out["unjournaled"] == 5
    assert out["invalid_stage"] == 2
    assert out["stages"]["pattern"]["share_of_journaled"] == 0.4
    assert out["stages"]["pattern"]["share_of_deaths_total"] == 0.2
    over = validity.death_stage_accounting(SimpleNamespace(
        deaths_total=1, deaths=[{"stage": "a"}, {"stage": "b"}]))
    assert over["sample_exceeds_total"] is True
    assert over["unjournaled"] is None


def test_candles_pattern_buckets_count_every_assignment():
    ts = pd.Timestamp("2026-01-01")
    touch_rows = [
        (0, 1.0, ts, 1,
         [("engulfing", 1), ("doji", 0), ("engulfing", 1),
          ("hammer", -1), ("junk", 7), (None, 1), "bad"], True, 4),
        (10, -1.0, ts, -1, [("engulfing", -1)], False, 14),
        (20, 0.5, ts, 1, [], True, 24),
    ]
    aligned, against, indecision, acct = candles.pattern_buckets(
        touch_rows)
    assert len(aligned["engulfing"]) == 1  # ATR-invalid excluded
    assert len(against["hammer"]) == 1
    assert len(indecision["doji"]) == 1  # never vanished
    assert acct["assignments"] == 8
    assert acct["invalid_assignments"] == 3
    assert acct["duplicate_assignments_dropped"] == 1
    assert acct["row_touches"] == 3
    assert acct["touches_with_patterns"] == 1
    assert acct["touches_without_patterns"] == 1
    assert acct["multi_pattern_touches"] == 1
    assert acct["atr_invalid_touches"] == 1
    assert acct["assignments"] == (
        acct["aligned_assignments"] + acct["against_assignments"]
        + acct["indecision_assignments"]
        + acct["invalid_assignments"]
        + acct["duplicate_assignments_dropped"]
        + acct["atr_invalid_assignments"])


def test_candles_subset_stats_names_raw_overlap_baseline():
    ts = pd.Timestamp("2026-01-01")
    raw = [(0, 1.0, ts, 4), (5, -1.0, ts, 9),
           (100, 2.0, ts, 104)]
    kept = candles.nonoverlap(raw)
    out = candles.subset_stats(raw, kept, 10, "baseline_qm_kept")
    assert out["raw_rows"] == 3
    assert out["overlap_dropped"] == 3 - len(kept)
    assert out["baseline_kept_denominator"] == 10
    assert out["kept_vs_baseline_kept"] == round(len(kept) / 10, 4)
    assert out["h1_n"] + out["h2_n"] == out["n"]
    try:
        candles.subset_stats(raw[:1], raw, 10, "x")
    except ValueError:
        pass
    else:
        raise AssertionError("kept>raw must refuse")


def test_subset_bases_name_denominators():
    assert "subset" in checklist.POPULATION_BASIS
    assert "denominator" in checklist.POPULATION_BASIS
    assert "denominator" in validity.POPULATION_BASIS
    src = (ROOT / "scripts" / "candles_replay.py").read_text()
    assert "pattern_subsets" in src
    assert "indecision" in src


def test_corrupt_r_never_in_n_and_nonfinite(capsys):
    R = _frame().iloc[:2].copy()
    R["r"] = [2e6, 1.0]
    checklist.stats(R, "ALL touches")
    out = capsys.readouterr().out
    assert "n=   1" in out and "nonfinite=1" in out
    ts = pd.Timestamp("2026-01-01")
    stats = candles.stats([(0, 2e6, ts), (100, 1.0, ts)])
    assert stats["n"] == 1 and stats["nonfinite"] == 1
    nat = candles.stats([(0, 1.0, pd.NaT), (100, 1.0, ts)])
    assert nat["invalid_time_n"] == 1
    assert nat["h1_n"] + nat["h2_n"] == 1


def test_validity_empty_shape_and_junk_n_bars():
    out = validity.stats([], 100)
    for key in ("exit_reasons", "exit_reason_denominator",
                "wait_retrace_denominator", "hold_denominator",
                "conviction_denominator"):
        assert key in out, key
    assert out["exit_reason_denominator"]["kept"] == 0
    for junk in (0, -5, "100", 100.0, True, None):
        try:
            validity.stats([], junk)
        except ValueError:
            pass
        else:
            raise AssertionError(f"n_bars={junk!r} must refuse")
    backwards = validity.stats(
        [{"touch": 10, "exit": 5, "r": 1.0}], 100)
    assert backwards["invalid_rows_dropped"] == 1
    assert backwards["kept_nonoverlap"] == 0


def test_subset_stats_phantom_and_duplicate_kept_refuse():
    ts = pd.Timestamp("2026-01-01")
    raw = [(0, 1.0, ts, 4), (100, 1.0, ts, 104)]
    for kept in ([(999, 5.0, ts, 1000)], [raw[0], raw[0]]):
        try:
            candles.subset_stats(raw, kept, 10, "x")
        except ValueError:
            pass
        else:
            raise AssertionError("phantom kept must refuse")


def test_bounds_and_spoofs_are_invalid():
    R = _frame()
    R.loc[0, "conviction"] = 999.0
    subsets = checklist.subset_denominators(
        R, list(R.index), PARAMS)
    assert subsets["conviction>=4"]["rows_invalid"] >= 2
    fake_bool = type("bool_", (), {
        "__module__": "numpy", "__bool__": lambda s: True})()
    R2 = _frame()
    R2["rej"] = [fake_bool, False, True, False]
    subsets2 = checklist.subset_denominators(
        R2, list(R2.index), PARAMS)
    assert subsets2["rejection candle"]["rows_invalid"] == 1
    death = validity.death_stage_accounting(
        SimpleNamespace(deaths_total=10, deaths="abc"))
    assert death["invalid_deaths_container"] is True
    assert death["journaled_sample"] == 0


def test_verdict_and_subclass_spoofs_refuse():
    import numpy as np
    leg = {"n": 30, "exp": 0.5, "h1": 0.4, "h2": 0.6,
           "h1_n": 15, "h2_n": 15, "nonfinite": 0,
           "censored": 0, "invalid_time_n": 0,
           "invalid_rows": 0}
    base = {**leg, "exp": 0.1}
    assert candles._verdict(leg, {**leg, "exp": 0.0},
                            base) == "EARNS"
    assert candles._verdict(
        {**leg, "censored": 70}, leg, base) == "noise/thin"
    assert candles._verdict(
        {**leg, "h1_n": 1, "h2_n": 29}, leg, base) == "noise/thin"

    class EvilF(np.float64):
        def item(self):
            return 999.0
    assert candles._fin(EvilF(-5.0)) is None
    assert validity._fin(EvilF(0.5)) is None
    out = validity.stats(
        [{"touch": 999, "exit": 1000, "r": 1.0}], 100)
    assert out["kept_nonoverlap"] == 0
    assert out["invalid_rows_dropped"] == 1


def test_verdict_missing_gate_keys_and_half_reconciliation():
    leg = {"n": 30, "exp": 0.5, "h1": 0.4, "h2": 0.6,
           "h1_n": 15, "h2_n": 15, "nonfinite": 0,
           "censored": 0, "invalid_time_n": 0,
           "invalid_rows": 0}
    base = {**leg, "exp": 0.1}
    missing = {k: v for k, v in leg.items() if k != "censored"}
    assert candles._verdict(missing, leg, base) == "noise/thin"
    assert candles._verdict(
        {**leg, "h1_n": 10, "h2_n": 10}, leg,
        base) == "noise/thin"
    assert candles._verdict(
        {**leg, "exp": 1e9}, leg, base) == "noise/thin"
    ts = pd.Timestamp("2026-01-01")
    bad_t = candles.stats([("junk", 1.0, ts), (0, 1.0, ts)])
    assert bad_t["invalid_rows"] == 1 and bad_t["n"] == 1


def test_measure_tf_pattern_dict_no_nameerror(monkeypatch):
    idx = pd.date_range("2026-01-01", periods=80, freq="15min")
    df = pd.DataFrame({
        "open": [4000.0] * 80, "high": [4001.0] * 80,
        "low": [3999.0] * 80, "close": [4000.0] * 80},
        index=idx)
    monkeypatch.setattr(candles, "load", lambda tf: df)
    monkeypatch.setattr(
        candles, "bias_series",
        lambda tf, d: [1] * len(d))
    monkeypatch.setattr(
        candles, "patterns_at",
        lambda o, h, l, c, atr, t: [
            ("engulfing", 1), ("junkdir", 7), ("doji", 0)])
    monkeypatch.setattr(
        candles, "simulate_with_exit", lambda *a: None)
    out = candles.measure_tf("M15")
    assert "junkdir" in out["patterns"]
    assert out["patterns"]["junkdir"]["invalid_assignments"] > 0
    assert out["patterns"]["engulfing"][
        "censored_assignments"]["aligned"] > 0
    pop = out["population"]
    assert pop["pattern_assignments"] == (
        pop["invalid_assignments"]
        + pop["duplicate_assignments_dropped"]
        + pop["sim_none_assignments"])
