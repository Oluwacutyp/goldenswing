"""BT5 slice B audit: evidence floors, boundary convention,
causality and verdict completeness fail closed.

Each test pins a fabricated-pass / leak shape: windows too small
to mean anything, losing train/validation waved through on a
lucky OOS tail, fold averages outvoting pooled trades, the
newest tail never graded, purge_seconds as an on/off flag,
segment starts naming the neighbour's boundary, truncated
triple-barrier horizons evaluated as outcomes, candidates
decided after entry / stopped on the wrong side, judgment
holdouts ordered by string instead of instant, battery
within_band on partially measured cells, reversed non-datetime
forecast indexes, and governance subsets passing gates the
holdout never sat.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import numpy as np
import pandas as pd
import pytest

from goldenswing.execution.judgment_validation import validate as jv
from goldenswing.forecast.governance import evaluate_gates
from goldenswing.forecast.validation import _verdict, battery_summary
from goldenswing.forecast.walkforward import run_walk_forward
from goldenswing.research.harness.metrics import (
    compute_relative_degradation,
)
from goldenswing.research.harness.mt5_export import (
    samples_from_candidates,
)
from goldenswing.research.harness.samples import (
    ExecutionAssumptions,
    TradeSample,
)
from goldenswing.research.harness.splitting import (
    split_temporal,
    walk_forward_folds,
)
from goldenswing.research.harness.triple_barrier import (
    TripleBarrierConfig,
    TripleBarrierLabeler,
)
from goldenswing.research.harness.walkforward import (
    MIN_FOLD_N,
    MIN_WINDOW_N,
    OOSGate,
    WalkForwardEngine,
)

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
A = ExecutionAssumptions(spread_usd=0.24)


def _s(i, r=1.0, hold_h=2, pb="t", dt=None):
    d = dt or T0 + timedelta(days=i)
    return TradeSample(f"s{i}", pb, 1, d, d + timedelta(hours=hold_h),
                       r, 10.0)


# ---------------------------------------------------------- OOS gate
def test_oos_gate_losing_train_val_never_passes_on_lucky_oos():
    samples = [_s(i, r=-1.0 if i < 40 else 1.0) for i in range(50)]
    res = OOSGate(A).evaluate(samples, "t")
    assert res.train.expectancy_r < 0 and res.validation.n >= 5
    assert not res.passed
    assert any("train expectancy" in r for r in res.reasons)
    assert any("validation expectancy" in r for r in res.reasons)
    assert res.degradation == 1.0  # non-positive ref, never 0.0


def test_oos_gate_min_window_n():
    res = OOSGate(A).evaluate([_s(i) for i in range(12)], "t",
                              purge_seconds=0, embargo_seconds=0)
    assert not res.passed
    assert any("evidence floor" in r for r in res.reasons)
    assert MIN_WINDOW_N == 5


def test_oos_gate_positive_control_still_passes():
    res = OOSGate(A).evaluate([_s(i) for i in range(100)], "t")
    assert res.passed, res.summary()
    assert min(res.train.n, res.validation.n, res.oos.n) >= 5


def test_degradation_nonpositive_reference_is_fully_degraded():
    assert compute_relative_degradation(-1.0, 1.0) == 1.0
    assert compute_relative_degradation(0.0, 0.5) == 1.0
    assert compute_relative_degradation(1.0, 0.5) == 0.5


# ------------------------------------------------------- walk-forward
def test_walkforward_pooled_oos_floor_beats_fold_average():
    # Fold-average OOS +0.059R, but the tail-extended last fold
    # pools to ~0: the average must not outvote the trades.
    samples = [_s(i, r=-0.35 if i >= 40 else 0.3) for i in range(54)]
    res = WalkForwardEngine(A).validate(samples, "t")
    assert res.avg_oos_expectancy_r >= 0.02
    assert res.pooled_oos_expectancy_r < 0.02
    assert res.pooled_oos_n > sum(f.oos.n for f in res.folds[:2])
    assert not res.passed


def test_walkforward_below_economic_floor_never_passes():
    # Net +0.016R everywhere: positive, under the 0.02R floor.
    res = WalkForwardEngine(A).validate(
        [_s(i, r=0.04) for i in range(60)], "t")
    assert 0 < res.pooled_oos_expectancy_r < 0.02
    assert not res.passed


def test_walkforward_min_fold_n():
    samples = [_s(i, hold_h=24 * 20 if 10 <= i < 19 else 2)
               for i in range(50)]
    res = WalkForwardEngine(A).validate(samples, "t")
    assert res.folds[0].val.n < MIN_FOLD_N
    assert res.folds[0].status == "FAIL"
    assert not res.passed


def test_walkforward_positive_control_still_passes():
    res = WalkForwardEngine(A).validate([_s(i) for i in range(60)],
                                        "t")
    assert res.passed, res.summary()
    assert res.pooled_oos_expectancy_r >= 0.02


def test_playbook_label_bound_to_samples_both_engines():
    samples = [_s(i, pb="real_pb") for i in range(50)]
    with pytest.raises(ValueError, match="does not match"):
        OOSGate(A).evaluate(samples, "other")
    with pytest.raises(ValueError, match="does not match"):
        WalkForwardEngine(A).validate(samples, "other")
    mixed = samples[:25] + [_s(i, pb="second") for i in range(25, 50)]
    with pytest.raises(ValueError, match="does not match"):
        OOSGate(A).evaluate(mixed, "real_pb")


# ---------------------------------------------------------- splitting
def test_walk_forward_folds_cover_newest_tail():
    samples = [_s(i) for i in range(53)]
    folds = walk_forward_folds(samples, n_splits=3, purge_seconds=0,
                               embargo_seconds=0)
    assert folds[-1].oos[-1].sample_id == "s52"
    assert folds[-1].oos_end == samples[-1].decision_ts


def test_purge_seconds_is_a_horizon_not_a_flag():
    samples = [_s(i, dt=T0 + timedelta(hours=i), hold_h=0.5)
               for i in range(60)]
    small = split_temporal(samples, purge_seconds=3600,
                           embargo_seconds=0)
    big = split_temporal(samples, purge_seconds=10 * 3600,
                         embargo_seconds=0)
    assert len(big.train) < len(small.train)
    assert big.purged > small.purged


def test_boundary_convention_unified_and_segment_starts_true():
    samples = [_s(i) for i in range(50)]
    sp = split_temporal(samples)
    # Embargo zone [B, B+embargo): the first validation-block
    # sample is embargoed in split_temporal exactly as in folds.
    assert all(x.sample_id != "s32" for x in sp.validation)
    assert sp.train_start == sp.train[0].decision_ts
    assert sp.train_end == sp.train[-1].decision_ts
    assert sp.val_start == sp.validation[0].decision_ts
    assert sp.val_end == sp.validation[-1].decision_ts
    assert sp.oos_start == sp.oos[0].decision_ts
    assert sp.oos_end == sp.oos[-1].decision_ts
    for fold in walk_forward_folds(samples, n_splits=3):
        assert fold.val_start == fold.validation[0].decision_ts
        assert fold.oos_start == fold.oos[0].decision_ts
        assert fold.train_end == fold.train[-1].decision_ts
        # No kept earlier sample's outcome crosses the next
        # segment's first kept decision.
        assert all(x.outcome_ts <= fold.val_start
                   for x in fold.train)
        assert all(x.outcome_ts <= fold.oos_start
                   for x in fold.validation)


# ----------------------------------------------------- triple barrier
def _tb_bars(n):
    return pd.DataFrame(
        {"open": [100.0] * n, "high": [101.0] * n,
         "low": [99.0] * n, "close": [100.0] * n,
         "atr": [2.0] * n, "spread_usd": [0.1] * n},
        index=pd.date_range("2026-01-01", periods=n, freq="15min",
                            tz="UTC"))


def test_triple_barrier_truncated_horizon_not_evaluated():
    lab = TripleBarrierLabeler(TripleBarrierConfig(
        friction_usd=0.1, no_trade_stride_bars=1,
        embargo_bars=0)).label_bars(_tb_bars(20))
    ev = np.flatnonzero(lab["is_eval_sample"].to_numpy())
    # max_holding_bars=16: only i with i+16 <= 19 may evaluate.
    assert len(ev) and ev.max() <= 3
    assert (lab["exit_reason"] == "TRUNCATED_HORIZON").any()
    assert not lab["is_eval_sample"].iloc[4:].any()


# -------------------------------------------------- samples_from_cands
def _bars(n=10):
    return pd.DataFrame(
        {"spread_usd": [0.2] * n},
        index=pd.date_range("2026-01-05", periods=n, freq="1h",
                            tz="UTC"))


def _cand(sig_idx=2, entry=3, exit_=5, direction=1, inv=99.0):
    return NS(playbook="p", outcome=NS(
        entry_index=entry, exit_index=exit_, exit_reason="tp",
        r_net=1.0, signal=NS(index=sig_idx, direction=direction,
                             entry_ref=100.0, invalidation=inv)))


def test_samples_signal_causality_stop_side_decision_ts():
    samples, skipped = samples_from_candidates([_cand()], _bars())
    assert skipped == 0 and len(samples) == 1
    # Decision stamped at the signal bar, not the entry bar.
    assert samples[0].decision_ts == _bars().index[2].to_pydatetime()
    bad = [_cand(sig_idx=4),                # signal after entry
           _cand(sig_idx=-1),               # wrapped signal index
           _cand(inv=101.0),                # long stop above entry
           _cand(direction=-1, inv=99.0)]   # short stop below entry
    samples, skipped = samples_from_candidates(bad, _bars())
    assert samples == [] and skipped == 4
    good_short, skipped = samples_from_candidates(
        [_cand(direction=-1, inv=101.0)], _bars())
    assert len(good_short) == 1 and skipped == 0


# --------------------------------------------------- judgment holdout
def _pair(ts, r, decision):
    return [{"type": "judgment_shadow", "ts": ts, "playbook": "p",
             "gate_order_result": "filled",
             "judgment": {"decision": decision, "expected_r": 0.4,
                          "confidence": 0.6}},
            {"type": "judgment_reconciliation", "judged_ts": ts,
             "playbook": "p", "horizon_h": 4, "entry": 4000.0,
             "realized_r": r, "move": r}]


def test_judgment_holdout_ordered_by_instant_not_string():
    recs = []
    # 50 abstains at 06:00Z written +14:00 (lexicographically
    # AFTER the naive takes), 50 takes at naive 12:00 (UTC).
    for i in range(50):
        recs += _pair(f"2026-01-10T20:{i:02d}:00+14:00", -0.5,
                      "abstain")
    for i in range(50):
        recs += _pair(f"2026-01-10T12:{i:02d}:00", 1.0, "take")
    res = jv(recs)
    # Chronological tail is all takes; string order would put
    # the +14:00 abstains in the holdout instead.
    assert res["holdout"]["judgment"]["take_n"] == 30
    assert res["holdout"]["judgment"]["abstain_n"] == 0
    assert res["unplaced_pairs"] == 0


def test_judgment_unplaceable_stamp_funds_no_segment():
    recs = []
    for i in range(70):
        d = "take" if i % 2 == 0 else "abstain"
        recs += _pair(f"2026-01-{(i % 27) + 1:02d}T{i % 24:02d}:00:00",
                      1.0 if d == "take" else -0.5, d)
    recs += _pair("not-a-time", 5.0, "take")
    res = jv(recs)
    assert res["unplaced_pairs"] == 1
    assert res["evaluation"]["with_outcome"] \
        + res["holdout"]["with_outcome"] == 70


def test_judgment_min_arm_n():
    recs = []
    for i in range(70):  # eval: 69 takes, 1 abstain
        d = "abstain" if i == 0 else "take"
        recs += _pair(f"2026-01-{(i % 27) + 1:02d}T{i % 24:02d}:00:00",
                      1.0 if d == "take" else -0.5, d)
    for i in range(30):
        d = "take" if i % 2 == 0 else "abstain"
        recs += _pair(f"2026-03-{(i % 27) + 1:02d}T{i % 24:02d}:00:00",
                      1.0 if d == "take" else -0.5, d)
    res = jv(recs)
    assert res["bars"]["discrimination_eval"] == "insufficient_data"
    assert res["verdict"] != "ready_for_owner_decision"


# ----------------------------------------------------- forecast battery
def _seg(**over):
    seg = {"point": {"n": 100, "skill": 0.5, "mae_usd": 1.0},
           "interval": {"n": 100, "coverage": 0.8, "target": 0.8},
           "probabilities": {"n": 100, "ece": 0.05},
           "direction": {"calls": 100, "hit_rate": 0.6}}
    seg.update(over)
    return seg


def test_battery_within_band_requires_all_components():
    full = _seg()
    v = _verdict({"holdout": full, "pooled": full})
    assert v["state"] == "within_band" and v["unmeasured"] == []
    partial = _seg(interval={"n": 0, "coverage": None, "target": 0.8},
                   probabilities={"n": 0, "ece": None},
                   direction={"calls": 0, "hit_rate": None})
    v = _verdict({"holdout": partial, "pooled": partial})
    assert v["state"] == "insufficient_data"
    assert set(v["unmeasured"]) == {"coverage", "ece", "direction"}
    failing = _seg(probabilities={"n": 0, "ece": None},
                   direction={"calls": 100, "hit_rate": 0.4})
    v = _verdict({"holdout": failing, "pooled": failing})
    assert v["state"] == "outside_band" and v["fails"] == ["direction"]


def test_battery_summary_forged_within_band_without_components():
    cell = {"horizon": 24, "method": "f1-empirical",
            "verdict": {"state": "within_band", "firm": False,
                        "segment": "pooled", "n": 100, "fails": []}}
    summary = battery_summary(
        {"cells": {"24|f1-empirical": cell}, "head_to_head": {},
         "coverage": {}, "overall": "report_ready"})
    entry = summary["horizons"]["24"]
    assert entry["f1"] is None
    assert entry["winner"] == "insufficient_data"


# ------------------------------------------------ forecast walk-forward
def test_forecast_wf_reversed_non_datetime_index_refused():
    n = 120
    rng = np.random.default_rng(0)
    for idx in (pd.Index(range(n - 1, -1, -1)),
                pd.Index([f"bar{i}" for i in range(n)])):
        x = pd.DataFrame({"a": rng.normal(size=n)}, index=idx)
        y = pd.DataFrame(
            {"y_up": (rng.random(n) > 0.5).astype(float),
             "y_dn": (rng.random(n) > 0.5).astype(float)}, index=idx)
        with pytest.raises(ValueError):
            run_walk_forward(x, y, horizon=5, initial_train=60,
                             step=60)


# ---------------------------------------------------------- governance
def _gov(**over):
    kw = {"system": "x",
          "oos": {"n_holdout": 120, "auc_up": 0.62, "auc_dn": 0.58,
                  "horizon": 24},
          "calibration": {"n": 120, "ece": 0.07},
          "friction": {"n_signals": 40, "n_refused": 3,
                       "hit_rate": 0.60},
          "stability": {"chunks": [{"n": 40, "auc": 0.60},
                                   {"n": 40, "auc": 0.57},
                                   {"n": 40, "auc": 0.61}],
                        "pooled_auc": 0.59}}
    kw.update(over)
    return evaluate_gates(**kw)


def test_governance_subset_must_cover_holdout():
    assert _gov()["live_allowed"] is True
    subset_cal = _gov(calibration={"n": 60, "ece": 0.07})
    assert subset_cal["live_allowed"] is False
    assert "cross_field" in subset_cal["blockers"]
    subset_chunks = _gov(stability={
        "chunks": [{"n": 20, "auc": 0.60}] * 3, "pooled_auc": 0.59})
    assert subset_chunks["live_allowed"] is False
    assert "cross_field" in subset_chunks["blockers"]
