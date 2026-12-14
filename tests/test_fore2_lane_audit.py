"""Forecast degenerate audit (fore2): corrupt is absent.

1. Array guard coerced bool/str to probabilities, labels and
   sound bars while the scalar guard refused them.
2. fresh_gate_live was threshold-blind: shape-consistent
   payload with failing metrics / measured values read live.
3. Bytes were measurements (fin accepted b"0.9"), then gate
   comparisons crashed on the raw bytes.
4. apply_platt crashed on corrupt probabilities instead of
   stating absent.
5. validate_split / plan_blocks coerced bool/str indices and
   known masks; absurd counts passed gates.
"""
import copy

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast._guard import fin, frame_arrays, label_array, prob_array
from goldenswing.forecast.calibration import (
    apply_platt_calibrator,
    fit_platt_calibrator,
)
from goldenswing.forecast.fresh_pipeline import (
    evaluate_fresh,
    fresh_gate_live,
    plan_blocks,
)
from goldenswing.forecast.governance import evaluate_gates, validate_split


def test_array_guard_refuses_bool_str_bytes():
    assert np.isnan(prob_array([True, False])).all()
    assert np.isnan(prob_array(["0.9", "0.1"])).all()
    assert np.isnan(prob_array([b"0.9"])).all()
    assert np.isnan(label_array([True, False])).all()
    assert np.isnan(label_array(["1", "0"])).all()
    # Clean numerics unchanged.
    assert prob_array([0.9, 0.1]).tolist() == [0.9, 0.1]
    assert label_array([1, 0]).tolist() == [1.0, 0.0]
    # Scalar / overflow inputs are absent, never a crash.
    assert len(prob_array(0.5)) == 0
    assert len(prob_array(None)) == 0
    assert np.isnan(prob_array([10 ** 400, 0.9]))[0]


def test_frame_arrays_refuses_bool_str_dup_columns():
    bool_df = pd.DataFrame(
        {c: [True] * 3 for c in ("open", "high", "low", "close")})
    assert frame_arrays(bool_df) == (None, None)
    str_df = pd.DataFrame(
        {"open": ["3738"] * 3, "high": ["3740"] * 3,
         "low": ["3730"] * 3, "close": ["3739"] * 3})
    assert frame_arrays(str_df) == (None, None)
    dup = pd.DataFrame(
        [[1.0, 2.0, 3.0, 4.0, 5.0]] * 3,
        columns=["open", "open", "high", "low", "close"])
    assert frame_arrays(dup) == (None, None)
    clean = pd.DataFrame(
        {"open": [1.0], "high": [2.0], "low": [0.5],
         "close": [1.5]})
    _arrays, sound = frame_arrays(clean)
    assert sound.tolist() == [True]


def test_fin_refuses_bytes_and_gates_do_not_crash():
    assert fin(b"0.9") is None
    assert fin(bytearray(b"0.9")) is None
    verdict = evaluate_gates(
        system="x",
        oos={"n_holdout": b"100", "auc_up": b"0.9",
             "auc_dn": 0.9, "horizon": 24},
        calibration={"n": 100, "ece": b"0.01"},
        friction={"n_signals": 100, "n_refused": 0,
                  "hit_rate": b"0.9"},
        stability={"chunks": [{"n": b"30", "auc": b"0.9"}] * 3})
    assert verdict["live_allowed"] is False


def test_absurd_counts_do_not_pass_gates():
    verdict = evaluate_gates(
        system="x",
        oos={"n_holdout": 10 ** 400, "auc_up": 0.9,
             "auc_dn": 0.9, "horizon": 24},
        calibration={"n": 10 ** 400, "ece": 0.01},
        friction={"n_signals": 10, "n_refused": 10 ** 400,
                  "hit_rate": 0.9},
        stability={"chunks": [{"n": 10 ** 400, "auc": 0.9}] * 3})
    assert verdict["live_allowed"] is False


def _honest():
    times = pd.date_range("2026-11-01", periods=1400, freq="h",
                          tz="UTC")
    rng = np.random.default_rng(7)
    X = pd.DataFrame({"f": rng.normal(size=1400)}, index=times)
    y_up = pd.Series((X["f"] > 0).astype(float), index=times)

    def perfect(Xv, yu, yd, train_mask, rows):
        p = (Xv[rows, 0] > 0).astype(float) * 0.9 + 0.05
        return p, 1.0 - p, p

    return evaluate_fresh(
        X, y_up, 1.0 - y_up, np.full(1400, 10.0),
        np.full(1400, 0.24), fit_predict=perfect)


def test_fresh_gate_live_checks_thresholds_and_measured():
    honest = _honest()
    assert fresh_gate_live(honest) is True
    entry = honest["variants"][honest["live_variant"]]
    for key, bad in (("auc_up", 0.10), ("auc_dn", 0.0),
                     ("ece_up", 0.99), ("hit_rate", 0.0)):
        forged = copy.deepcopy(honest)
        forged["variants"][honest["live_variant"]][key] = bad
        assert fresh_gate_live(forged) is False, key
    forged = copy.deepcopy(honest)
    gates = forged["variants"][honest["live_variant"]] \
        ["verdict"]["gates"]
    for gate in gates.values():
        gate["measured"] = {"n": 0, "auc": 0.0, "ece": 1.0}
    assert fresh_gate_live(forged) is False
    assert entry["auc_up"] >= 0.55


def test_apply_platt_corrupt_is_absent_not_crash():
    rng = np.random.default_rng(1)
    probs = rng.uniform(0.05, 0.95, 100)
    labels = (rng.uniform(size=100) < probs).astype(float)
    clf = fit_platt_calibrator(probs, labels)
    out = apply_platt_calibrator(clf, [np.nan, 0.5, np.inf, 2.0])
    assert np.isnan(out[0]) and np.isnan(out[2])
    assert np.isnan(out[3])
    assert 0.01 <= out[1] <= 0.99
    assert len(apply_platt_calibrator(clf, [])) == 0
    with pytest.raises(ValueError):
        fit_platt_calibrator(0.5, 1)


def test_validate_split_and_plan_blocks_refuse_coercion():
    for train, hold in (([False, True], [50, 51]),
                        (["0", "1"], [50, 51]),
                        ([0.0, 1.0], [50, 51]),
                        ([10 ** 400], [10 ** 400 + 100])):
        with pytest.raises(ValueError):
            validate_split(train, hold, horizon=24)
    validate_split([0, 1], [50, 51], horizon=24)
    times = pd.date_range("2026-12-12", periods=600, freq="h",
                          tz="UTC")
    for known in (["False"] * 600, [np.nan] * 600, [1] * 600):
        with pytest.raises(ValueError):
            plan_blocks(times, known)
    blocks = plan_blocks(times, [True] * 600)
    assert [len(b) for b in blocks] == [168, 168, 168]
