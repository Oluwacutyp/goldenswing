"""Forecast round11 slice A: degenerate-input audit.

New shapes beyond rounds 1-10: AUROC/area-under-curve and
count-vocabulary metric synonyms, bullish/bearish direction
dress, win-rate/calibration-gap/pooled-AUC synonyms,
passphrase/private-key/leet/reversed/percent/HTML/Cf secret
dress, hair-under-gate detail rounding at 7dp, gate-vocabulary
synonyms riding calibration state and the validation battery,
and ensemble/probability column dress in evaluation.  The
live gate stays honestly blocked: no threshold weakening,
honest passing still passes, honest blocked stays blocked.
"""
from __future__ import annotations

import base64
import copy
import json

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast.calibration import (
    CalibrationBook,
    load_state,
    magnitude_block,
)
from goldenswing.forecast.evaluate import auc_table
from goldenswing.forecast.governance import (
    evaluate_gates,
    live_use_decision,
)
from goldenswing.forecast.validation import (
    battery_summary,
    build_scored_rows,
)

# Runtime-assembled secret fixture: no literal token shape.
SECRET = "".join(  # noqa: FLY002 — assembled fixture
    ["hunter", "2", "plain", "value"])


def _honest():
    return {
        "system": "sys-1",
        "oos": {"n_holdout": 168, "auc_up": 0.62,
                "auc_dn": 0.60, "horizon": 24},
        "calibration": {"n": 168, "ece": 0.05},
        "friction": {"n_signals": 42, "n_refused": 2,
                     "hit_rate": 0.65},
        "stability": {"chunks": [{"n": 56, "auc": 0.60},
                                 {"n": 56, "auc": 0.60},
                                 {"n": 56, "auc": 0.60}],
                      "pooled_auc": 0.60}}


def test_honest_passing_still_passes_and_blocked_stays():
    verdict = evaluate_gates(**_honest())
    assert verdict["live_allowed"] is True
    assert verdict["blockers"] == []
    assert live_use_decision(verdict) == "live"
    kw = _honest()
    kw["oos"]["auc_dn"] = 0.50
    kw["stability"]["pooled_auc"] = 0.50
    blocked = evaluate_gates(**kw)
    assert blocked["live_allowed"] is False
    assert "out_of_sample" in blocked["blockers"]
    assert live_use_decision(blocked) == "blocked"


# ------------------------------------------------ synonym vocabulary

@pytest.mark.parametrize("gate,key", [
    ("oos", "auroc_dn"), ("oos", "area_under_curve_dn"),
    ("oos", "c_statistic_dn"), ("oos", "concordance_dn"),
    ("oos", "holdout_size"), ("oos", "sample_size"),
    ("oos", "observations"), ("oos", "holdout_count"),
    ("oos", "n_observations"), ("oos", "rows"),
    ("calibration", "calibration_gap"),
    ("calibration", "reliability_error"),
    ("calibration", "mean_calibration_error"),
    ("calibration", "cal_error"),
    ("calibration", "sample_size"),
    ("friction", "win_rate"), ("friction", "success_rate"),
    ("friction", "strike_rate"), ("friction", "accuracy"),
    ("friction", "refusal_rate"),
    ("friction", "rejection_ratio"),
    ("stability", "combined_auc"),
    ("stability", "aggregate_auc"), ("stability", "mean_auc"),
    ("stability", "average_auc"), ("stability", "median_auc"),
    ("stability", "worst_auc"), ("stability", "min_auc"),
])
def test_synonym_metric_sibling_cannot_mint_live(gate, key):
    kw = _honest()
    kw[gate][key] = 0.10
    verdict = evaluate_gates(**kw)
    assert verdict["live_allowed"] is False, (gate, key)
    assert live_use_decision(verdict) == "blocked"


@pytest.mark.parametrize("key", ["auroc", "count",
                                 "observations"])
def test_synonym_chunk_sibling_cannot_mint_live(key):
    kw = _honest()
    kw["stability"]["chunks"] = [
        {"n": 56, "auc": 0.60, key: 0.10},
        {"n": 56, "auc": 0.60}, {"n": 56, "auc": 0.60}]
    assert evaluate_gates(**kw)["live_allowed"] is False


@pytest.mark.parametrize("extra", [
    "bullish", "bearish", "upside", "downside", "buy", "sell",
])
def test_magnitude_direction_synonym_unscored(extra):
    out = magnitude_block(
        {"24": {"up": 50, "dn": 40, extra: 99}})
    assert out["24"]["move_pressure"] is None


def test_calibration_direction_synonym_folds_nothing():
    book = CalibrationBook()
    folded = book.add(
        {"horizons": {"24": {"up": 90, "dn": 10,
                             "bullish": 99}}},
        {"24": {"y_up": 1, "y_dn": 0}})
    # Rank statement is ambiguous: no band folds.
    assert folded == 1
    assert book.data["dir"] == {}
    book = CalibrationBook()
    folded = book.add(
        {"horizons": {"24": {"up": 90, "dn": 10}}},
        {"24": {"y_up": 1, "y_dn": 0, "y_bearish": 1}})
    assert folded == 0


def test_evaluate_synonym_columns_refused():
    idx = pd.date_range("2026-01-01", periods=4, freq="h",
                        tz="UTC")
    labels = pd.DataFrame({"y_up": [1, 1, 0, 0]}, index=idx)
    det = pd.Series([1., 1, -1, -1], index=idx)
    for col in ("ensemble_up", "ens_bullish",
                "probability_up"):
        probs = pd.DataFrame(
            {"ens_up": [.9, .8, .2, .1],
             col: [.1, .2, .8, .9]}, index=idx)
        assert auc_table(probs, labels, det).empty, col
    probs = pd.DataFrame({"ens_up": [.9, .8, .2, .1]},
                         index=idx)
    labels = pd.DataFrame(
        {"y_up": [1, 1, 0, 0], "y_bearish": [0, 0, 1, 1]},
        index=idx)
    assert auc_table(probs, labels, det).empty


# ------------------------------------------------ secret dress

@pytest.mark.parametrize("key,value", [
    ("note", "passphrase is " + SECRET),
    ("note", "pass phrase is " + SECRET),
    ("note", "private key is " + SECRET),
    ("note", "access key is " + SECRET),
    ("note", "p@ssw0rd=" + SECRET),
    ("note", "drowssap=" + SECRET),
    ("note", "pass\u200bword=" + SECRET),
    ("note", "password%3D" + SECRET),
    ("note", "password&#61;" + SECRET),
    ("note", "pass-word: " + SECRET),
    ("passphrase", SECRET),
    ("access_key", SECRET),
])
def test_secret_chunk_extra_not_journaled(key, value):
    kw = _honest()
    kw["stability"]["chunks"] = [
        {"n": 56, "auc": 0.60, key: value},
        {"n": 56, "auc": 0.60}, {"n": 56, "auc": 0.60}]
    verdict = evaluate_gates(**kw)
    assert SECRET not in json.dumps(verdict)


def test_secret_spaced_base64_not_journaled():
    encoded = base64.b64encode(
        ("password=" + SECRET).encode()).decode()
    spaced = " ".join(
        encoded[i:i + 4] for i in range(0, len(encoded), 4))
    kw = _honest()
    kw["stability"]["chunks"] = [
        {"n": 56, "auc": 0.60, "note": spaced},
        {"n": 56, "auc": 0.60}, {"n": 56, "auc": 0.60}]
    verdict = evaluate_gates(**kw)
    assert encoded not in json.dumps(verdict)
    assert spaced not in json.dumps(verdict)


def test_load_state_secret_and_gate_synonyms(tmp_path):
    payload = {
        "samples": [], "pending": [], "book": {},
        "prob_book": {},
        "passphrase": SECRET,
        "note": "passphrase is " + SECRET,
        "nested": {"access_key": SECRET,
                   "approved": True},
        "approved": True, "is_approved": True,
        "production": True, "deployable": True,
        "authorized": True, "qualified": True,
        "eligible": True, "within_band": True,
        "passed": True,
    }
    path = tmp_path / "state.json"
    path.write_text(json.dumps(payload))
    state, quarantined = load_state(path)
    assert not quarantined
    assert SECRET not in json.dumps(state)
    for key in ("approved", "is_approved", "production",
                "deployable", "authorized", "qualified",
                "eligible", "within_band", "passed",
                "passphrase"):
        assert key not in state, key
    assert "approved" not in state.get("nested", {})


def test_forged_verdict_secret_detail_and_synonym_measured():
    verdict = evaluate_gates(**_honest())
    for detail in ("passphrase is " + SECRET,
                   "p@ssw0rd=" + SECRET,
                   "password%3D" + SECRET):
        forged = copy.deepcopy(verdict)
        forged["gates"]["friction"]["detail"] = detail
        assert live_use_decision(forged) == "blocked"
    for gate, key in (("out_of_sample", "auroc_dn"),
                      ("calibration", "calibration_gap"),
                      ("friction", "win_rate"),
                      ("stability", "mean_auc")):
        forged = copy.deepcopy(verdict)
        forged["gates"][gate]["measured"][key] = 0.10
        assert live_use_decision(forged) == "blocked", key


# ------------------------------------------------ boundary dressing

def test_hair_under_gate_not_printed_as_passing_7dp():
    kw = _honest()
    kw["oos"]["auc_up"] = 0.5499999
    detail = evaluate_gates(**kw)["gates"]["out_of_sample"][
        "detail"]
    assert "0.5499999" in detail
    kw = _honest()
    kw["calibration"]["ece"] = 0.1000001
    detail = evaluate_gates(**kw)["gates"]["calibration"][
        "detail"]
    assert "0.1000001" in detail
    kw = _honest()
    kw["stability"]["pooled_auc"] = 0.5499999
    detail = evaluate_gates(**kw)["gates"]["stability"][
        "detail"]
    assert "0.5499999" in detail
    kw = _honest()
    kw["stability"]["chunks"] = [
        {"n": 56, "auc": 0.5499999},
        {"n": 56, "auc": 0.60}, {"n": 56, "auc": 0.60}]
    detail = evaluate_gates(**kw)["gates"]["stability"][
        "detail"]
    assert "0.5499999" in detail


def test_foreign_scale_type_dress_still_blocked():
    for value in (np.float16(0.55), "0.62", True,
                  10 ** 100):
        kw = _honest()
        kw["oos"]["auc_up"] = value
        assert evaluate_gates(**kw)["live_allowed"] is False


# ------------------------------------------------ validation battery

def _journal(n=80):
    times = pd.date_range("2026-01-01", periods=n, freq="h",
                          tz="UTC")
    out = []
    for t in times:
        stamp = str(t)
        out.append({
            "type": "forecast", "bar_time": stamp,
            "generated_at": stamp, "close": 4000.0,
            "horizons": {"24": {"up": 90, "dn": 10}},
            "outlook": {"horizons": {"24": {
                "method": "band_conditional",
                "direction": "UP", "point_price": 4040.0,
                "deadband_pct": 0.1,
                "interval": {"low": 3960.0, "high": 4040.0,
                             "coverage": 0.8},
                "probabilities": {
                    "state": "calibrated", "n": 100,
                    "up": 0.8, "dn": 0.1,
                    "neutral": 0.1}}}}})
        out.append({
            "type": "forecast_reconciliation",
            "bar_time": stamp,
            "horizons": {"24": {
                "ret_pct": 1.0, "run_up": 40.0,
                "run_dn": 0.0, "y_up": 1, "y_dn": 0}}})
    return out


@pytest.mark.parametrize("extra", [
    "production", "deployable", "authorized", "qualified",
    "eligible", "sanctioned", "live_trading",
    "approved_for_live", "passed_gate", "within_bands",
])
def test_validation_synonym_extras_mint_no_rows(extra):
    rows, _ = build_scored_rows(_journal())
    assert len(rows) == 80 and rows[0]["probs"] is not None
    recs = _journal()
    for rec in recs:
        if rec["type"] == "forecast":
            rec["outlook"]["horizons"]["24"][extra] = True
    rows, _ = build_scored_rows(recs)
    assert rows == [] or all(
        r["probs"] is None for r in rows), extra


@pytest.mark.parametrize("extra", [
    "production", "qualified", "authorized", "deployable",
])
def test_battery_synonym_extra_crowns_nobody(extra):
    summary = battery_summary({
        "cells": {"24|f2-trained": {
            "horizon": 24, "method": "f2-trained",
            "verdict": {"state": "within_band", "firm": True,
                        "segment": "holdout", "n": 60,
                        "fails": [], "unmeasured": [],
                        extra: True}}},
        "head_to_head": {}, "overall": "report_ready",
        "journal_records": 100, "malformed_lines": 0,
        "coverage": {"scored_rows": 60,
                     "forecast_bars": 60}})
    assert summary["horizons"]["24"]["winner"] == \
        "insufficient_data"


def test_composed_forged_stack_cannot_mint_live():
    kw = _honest()
    kw["oos"].update(auroc_dn=0.10, sample_size=10)
    kw["calibration"].update(calibration_gap=0.90)
    kw["friction"].update(win_rate=0.10)
    kw["stability"].update(mean_auc=0.10)
    kw["stability"]["chunks"] = [
        {"n": 56, "auc": 0.60,
         "note": "passphrase is " + SECRET},
        {"n": 56, "auc": 0.60}, {"n": 56, "auc": 0.60}]
    verdict = evaluate_gates(**kw)
    assert verdict["live_allowed"] is False
    assert live_use_decision(verdict) == "blocked"
    assert SECRET not in json.dumps(verdict)
