"""Judge4c forecast-gates audit: degenerate/forged/stale/duplicate
evidence must never open the live gate, graduate, calibrate, or
win a battery verdict. Honest shapes keep passing."""
import json
from typing import ClassVar

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast._guard import fin
from goldenswing.forecast.calibration import apply_platt_calibrator, load_state
from goldenswing.forecast.evaluate import auc_table, calibration
from goldenswing.forecast.governance import evaluate_gates, live_use_decision
from goldenswing.forecast.outlook import _apply_trained, _graduation_ok, build_outlook
from goldenswing.forecast.trading import permutation_control
from goldenswing.forecast.validation import (
    METHOD_F1,
    METHOD_F2,
    battery_block_for,
    battery_summary,
    build_scored_rows,
    validate,
)

GOOD = {
    "oos": {"n_holdout": 100, "auc_up": 0.60, "auc_dn": 0.60,
            "horizon": 24},
    "calibration": {"n": 100, "ece": 0.05},
    "friction": {"n_signals": 50, "n_refused": 2, "hit_rate": 0.60},
    "stability": {"chunks": [{"n": 34, "auc": 0.60},
                             {"n": 33, "auc": 0.60},
                             {"n": 33, "auc": 0.60}],
                  "pooled_auc": 0.60}}


def test_governance_invalid_system_never_live():
    assert evaluate_gates(system="probe", **GOOD)["live_allowed"]
    for bad in ("", "   ", None, True, 123, float("nan")):
        v = evaluate_gates(system=bad, **GOOD)
        assert v["live_allowed"] is False, bad
        assert v["status"] == "blocked"
        assert live_use_decision(v) == "blocked"


def test_guard_fin_rejects_vector_arrays():
    assert fin(0.9) == 0.9
    assert fin(np.array(0.9)) == 0.9
    assert fin(np.array([0.9])) is None
    assert fin(np.array([[0.9]])) is None


def _fields():
    return {
        "direction": "UP", "point_price": 4040.0,
        "interval": {"low": 3980.0, "high": 4100.0,
                     "coverage": 0.8},
        "expected_move_usd": 40.0, "expected_move_pct": 1.0,
        "fav_excursion_usd": 60.0, "adv_excursion_usd": 25.0,
        "probabilities": {"state": "calibrated", "n": 80,
                          "up": 0.6, "dn": 0.25, "neutral": 0.15,
                          "large_up": 0.3, "large_dn": None},
        "method": "f2-trained-v1", "n": 500, "deadband_pct": 0.1,
        "barriers": None, "scenario": None, "invalidation": None,
        "unavailable_reason": None}


def _f1():
    return {"direction": "NEUTRAL", "point_price": 4000.0,
            "method": "band_conditional", "disagreement": 0.2}


@pytest.mark.parametrize("entry", [
    {"graduated": True, "graduation": {"n": "80", "min_n": 60,
                                       "ece": 0.05,
                                       "max_ece": 0.10}},
    {"graduated": True, "graduation": {"n": 80, "min_n": "60",
                                       "ece": 0.05,
                                       "max_ece": 0.10}},
    {"graduated": True, "graduation": {"n": 80, "min_n": 60,
                                       "ece": "0.05",
                                       "max_ece": 0.10}},
    {"graduated": True, "graduation": {"n": 80, "min_n": 60,
                                       "ece": 0.99}},
    {"graduated": True, "graduation": {"ece": 0.05}},
    {"graduated": True, "graduation": {"n": 0, "min_n": 0,
                                       "ece": 0.0,
                                       "max_ece": 0.0}},
    {"graduated": True, "graduation": {"n": 80, "min_n": 60,
                                       "ece": None,
                                       "max_ece": 0.10}},
    {"graduated": True, "battery": {"firm": 1}},
    {"graduated": True, "battery": {"firm": "true"}},
    {"graduated": True, "battery": "junk"},
    {"graduated": True, "graduation": {
        "n": 80, "min_n": 60, "ece": 0.05, "max_ece": 0.10,
        "battery_block": {"firm": 1}}},
])
def test_graduation_corrupt_evidence_never_substitutes(entry):
    assert _graduation_ok(entry) is False
    out = _f1()
    _apply_trained(out, {**entry, "fields": _fields(),
                         "meta": {}})
    assert out["method"] == "band_conditional"
    assert out["trained"]["graduated"] is False


def test_graduation_honest_evidence_substitutes():
    entry = {"graduated": True,
             "graduation": {"n": 80, "min_n": 60, "ece": 0.05,
                            "max_ece": 0.10},
             "battery": None, "fields": _fields(), "meta": {}}
    assert _graduation_ok(entry) is True
    out = _f1()
    _apply_trained(out, entry)
    assert out["method"] == "f2-trained-v1"


@pytest.mark.parametrize("mutate", [
    lambda f: f["probabilities"].update(n=0),
    lambda f: f["probabilities"].update(n=5),
    lambda f: f.update(n=0),
    lambda f: f["interval"].update(coverage=0.01),
    lambda f: f["interval"].update(coverage=0.5),
])
def test_trained_thin_or_relabelled_fields_never_substitute(mutate):
    fields = _fields()
    mutate(fields)
    out = _f1()
    _apply_trained(out, {"graduated": True, "fields": fields,
                         "meta": {}})
    assert out["method"] == "band_conditional"


def _sample(bar):
    return {"bar_time": bar, "horizon": 24, "up": 95.0, "dn": 10.0,
            "ret_pct": 1.0, "run_up": 10.0, "run_dn": 2.0,
            "y_up": 1, "y_dn": 0}


def test_cutoff_drops_unprovable_samples():
    kw = {"ranks": {"24": {"up": 95.0, "dn": 10.0}},
          "close": 4000.0, "atr": None, "h1": None,
          "created": "2026-01-02T00:00:00+00:00",
          "data_cutoff": "2026-01-02T00:00:00+00:00"}
    unprovable = [{k: v for k, v in _sample("x").items()
                   if k != "bar_time"} for _ in range(30)]
    ho = build_outlook(samples=unprovable, **kw)["horizons"]["24"]
    assert ho["probabilities"]["state"] == "uncalibrated"
    junk = [_sample("not-a-time") for _ in range(30)]
    ho = build_outlook(samples=junk, **kw)["horizons"]["24"]
    assert ho["probabilities"]["state"] == "uncalibrated"
    honest = [_sample("2025-12-01T00:00:00+00:00")
              for _ in range(30)]
    ho = build_outlook(samples=honest, **kw)["horizons"]["24"]
    assert ho["method"] == "band_conditional"


def _ho(coverage=0.8):
    return {"method": "band_conditional", "direction": "UP",
            "point_price": 4010.0,
            "interval": {"low": 3900.0, "high": 4100.0,
                         "coverage": coverage},
            "probabilities": {"state": "uncalibrated",
                              "reason": "x"},
            "deadband_pct": 0.1}


def _records(outlook_h, recon_h):
    return [
        {"type": "forecast",
         "bar_time": "2026-01-01T00:00:00+00:00",
         "generated_at": "2026-01-01T00:00:00+00:00",
         "close": 4000.0,
         "horizons": {"24": {"up": 90.0, "dn": 10.0}},
         "outlook": {"horizons": outlook_h}},
        {"type": "forecast_reconciliation",
         "bar_time": "2026-01-01T00:00:00+00:00",
         "horizons": recon_h}]


_OUTCOME = {"ret_pct": 0.5, "run_up": 20.0, "run_dn": 5.0,
            "y_up": 1, "y_dn": 0}


def test_validation_duplicate_horizon_alias_scored_once():
    rows, _ = build_scored_rows(_records(
        {24: _ho(), "24": _ho()}, {"24": dict(_OUTCOME)}))
    assert len(rows) == 1
    rows, _ = build_scored_rows(_records(
        {"24": _ho(), "024": _ho()},
        {"24": dict(_OUTCOME), "024": dict(_OUTCOME)}))
    assert len(rows) == 1
    rows, _ = build_scored_rows(_records(
        {"999": _ho()}, {"999": dict(_OUTCOME)}))
    assert rows == []


def test_validation_relabelled_interval_coverage_unmeasured():
    rows, _ = build_scored_rows(_records(
        {"24": _ho(coverage=0.01)}, {"24": dict(_OUTCOME)}))
    assert len(rows) == 1
    assert rows[0]["interval_low"] is None
    assert rows[0]["interval_high"] is None
    rows, _ = build_scored_rows(_records(
        {"24": _ho()}, {"24": dict(_OUTCOME)}))
    assert rows[0]["interval_low"] == 3900.0


def _cell(state, firm, n=80, fails=None, method=METHOD_F2):
    # Real method stated, as validate() writes it:
    # battery_summary (round9) treats a cell whose method
    # contradicts its key as forged.
    return {"horizon": 24, "method": method,
            "verdict": {"state": state, "firm": firm,
                        "segment": "holdout" if firm else "pooled",
                        "n": n, "unmeasured": [],
                        "fails": [] if fails is None else fails}}


def _result(cells, h2h=None):
    return {"overall": "report_ready", "journal_records": 99,
            "malformed_lines": 0, "coverage": {"scored_rows": 160},
            "cells": cells, "head_to_head": h2h or {}}


def test_battery_summary_forged_cells_never_win():
    forged = _result({
        "24|f1-empirical": _cell("within_band", False, n=0,
                                 method=METHOD_F1,
                                 fails=["ece"]),
        "24|f2-trained": _cell("within_band", False, n=0,
                               fails=["ece"])},
        {"24": {"leader": "junk", "contested": True}})
    entry = battery_summary(forged)["horizons"]["24"]
    assert entry["winner"] == "insufficient_data"
    # Both honestly within but leader junk: no default winner.
    both = _result({
        "24|f1-empirical": _cell("within_band", False,
                                 method=METHOD_F1),
        "24|f2-trained": _cell("within_band", True)},
        {"24": {"leader": "junk", "contested": True}})
    assert battery_summary(both)["horizons"]["24"]["winner"] \
        == "insufficient_data"
    # Junk shapes do not crash and win nothing.
    for bad in (None, [], {"cells": []},
                {"cells": {"24|f2-trained": "junk"}},
                {"cells": {"24|f2-trained": {
                    "horizon": "24", "method": "f2-trained",
                    "verdict": {"state": "within_band"}}}}):
        assert battery_summary(bad)["horizons"] == {}
    honest = _result(
        {"24|f2-trained": _cell("within_band", True)})
    assert battery_summary(honest)["horizons"]["24"]["winner"] \
        == "trained"


def test_battery_block_requires_consistent_firm_block():
    firm = battery_summary(_result(
        {"24|f2-trained": _cell("outside_band", True,
                                fails=["direction"])}))
    assert battery_block_for(firm, 24) is not None
    for bad_h in (24.9, "24", True, None):
        assert battery_block_for(firm, bad_h) is None
    thin = {"horizons": {"24": {"f2": {
        "state": "outside_band", "firm": True,
        "segment": "pooled", "n": 3, "fails": []}}}}
    assert battery_block_for(thin, 24) is None


def test_validate_degenerate_counts_sanitised():
    r = validate(None, malformed=True, journal_records=-5)
    assert r["malformed_lines"] == 0
    assert r["journal_records"] == 0
    r = validate([], malformed=2, journal_records=7)
    assert r["malformed_lines"] == 2
    assert r["journal_records"] == 7


class _FakeCal:
    classes_: ClassVar = [0, 1]

    def __init__(self, proba, classes=None):
        self._proba = proba
        if classes is not None:
            self.classes_ = classes

    def predict_proba(self, X):
        return np.asarray(self._proba * len(X))


def test_platt_forged_proba_absent():
    honest = _FakeCal([[0.2, 0.8]])
    assert apply_platt_calibrator(honest, [0.5])[0] == \
        pytest.approx(0.8)
    for proba, classes in (
            ([[False, True]], [0, 1]),
            ([["0.1", "0.9"]], [False, True]),
            ([[5.0, 0.9, 1.0]], [0, 1]),
            ([[5.0, 0.9]], [0, 1]),
            ([[0.2, 0.8]], [1, 1])):
        out = apply_platt_calibrator(
            _FakeCal(proba, classes), [0.5])
        assert np.isnan(out[0]), (proba, classes)


def test_load_state_huge_counters_absent(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(json.dumps(
        {"resolved_total": 10 ** 30, "dropped": 3}))
    state, quarantined = load_state(path)
    assert quarantined is False
    assert state["resolved_total"] == 0
    assert state["dropped"] == 3


def test_evaluate_bool_detector_and_dup_columns_absent():
    probs = pd.DataFrame({"gbm_up": [0.9, 0.1, 0.8, 0.2],
                          "gbm_dn": [0.1, 0.9, 0.2, 0.8]})
    labels = pd.DataFrame({"y_up": [1, 0, 1, 0],
                           "y_dn": [0, 1, 0, 1]})
    table = auc_table(probs, labels,
                      pd.Series([True, False, True, False]))
    det = table[table["model"] == "detector_score"]
    assert det["auc"].isna().all()
    assert (det["n"] == 0).all()
    dup = pd.DataFrame([[0.9, 0.1]] * 4,
                       columns=["gbm_up", "gbm_up"])
    assert auc_table(dup, labels, pd.Series([1.0] * 4)).empty
    assert calibration(probs, labels, "gbm_up", "y_up",
                       bins=10 ** 9).empty


def test_permutation_duplicate_seeds_counted_once():
    df = pd.DataFrame({"close": [4000.0] * 30})
    probs = pd.DataFrame({"ens_up": [0.9] * 30,
                          "ens_dn": [0.1] * 30})
    out = permutation_control(df, probs, np.ones(30) * 10.0, 1.0,
                              seeds=(1, 1, 1))
    assert out["seeds"] == 1
