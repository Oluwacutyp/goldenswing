"""Forecast lane audit (2026-12-13): degenerate inputs, leakage,
gate holes. Corrupt is absent, never fabricated: a NaN label
window is unknown (not a loss), a negative horizon cannot invert
a purge into leakage, a forged "false" cannot open a live gate,
and out-of-range probabilities are unmeasured (not ECE 0)."""
import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast.calibration import (
    CalibrationBook,
    band_for_rank,
    magnitude_block,
)
from goldenswing.forecast.fresh_pipeline import _ece, select_live
from goldenswing.forecast.governance import (
    chronological_split,
    live_use_decision,
    validate_split,
)
from goldenswing.forecast.labels import build_labels
from goldenswing.forecast.lookahead import check_cutoff
from goldenswing.forecast.mtf import _rank_from_quantiles
from goldenswing.forecast.trained import ProbabilityBook, direction_class
from goldenswing.forecast.walkforward import make_folds


def _frame(n=30, close=2000.0):
    idx = pd.date_range("2026-01-01", periods=n, freq="h", tz="UTC")
    return pd.DataFrame(
        {"open": close, "high": close + 1, "low": close - 1,
         "close": close}, index=idx)


def test_nan_label_window_is_unknown_not_loss():
    df = _frame()
    df.iloc[5, df.columns.get_loc("high")] = np.nan
    labels = build_labels(df, np.full(len(df), 10.0), horizon=12)
    assert np.isnan(labels.iloc[0]["y_up"])


def test_negative_horizon_labels_nothing():
    labels = build_labels(_frame(), np.full(30, 10.0), horizon=-1)
    assert labels.isna().all().all()


def test_negative_horizon_fold_purge_refused():
    with pytest.raises(ValueError):
        make_folds(100, np.ones(100, dtype=bool), horizon=-10,
                   initial_train=50, step=10)


def test_negative_horizon_split_refused():
    with pytest.raises(ValueError):
        chronological_split(100, horizon=-5)
    with pytest.raises(ValueError):
        validate_split(np.arange(80), np.arange(80, 100), -5)


def test_forged_live_verdict_blocked():
    assert live_use_decision(
        {"live_allowed": "false", "status": "live"}) == "blocked"
    assert live_use_decision(None) == "blocked"
    assert select_live(
        {"live_allowed": "false", "status": "live"}) is None


def test_ece_corrupt_probs_unmeasured():
    assert _ece([2.0, 2.0], [1, 1]) is None
    assert _ece([float("nan")] * 3, [1, 1, 1]) is None


def test_probability_book_partial_statement_folds_nothing():
    book = ProbabilityBook()
    assert book.add(24, "trained", {"up": 5.0}, "up") is False
    assert book.view() == {"horizons": {}}


def test_probability_book_forged_n_cannot_graduate():
    book = ProbabilityBook({"horizons": {"24": {"trained": {
        "n": 60,
        "cells": {"up|5": {"n": 1, "hits": 1, "sum": 0.5},
                  "dn|5": {"n": 1, "hits": 0, "sum": 0.5},
                  "neutral|5": {"n": 1, "hits": 0, "sum": 0.0}}}}}})
    ok, info = book.graduated(24)
    assert ok is False and info["n"] == 1


def test_direction_class_nan_deadband_unknown():
    assert direction_class(5.0, float("nan")) is None
    assert direction_class(5.0, "junk") is None


def test_band_for_rank_rejects_bool_string_overflow():
    assert band_for_rank(True) is None
    assert band_for_rank("90") is None
    assert band_for_rank(100.9) is None
    assert band_for_rank(95) == "90+"


def test_magnitude_junk_shapes_absent():
    out = magnitude_block({"24": "junk"})
    assert out["24"]["move_pressure"] is None


def test_calibration_book_rejects_y2():
    book = CalibrationBook()
    folded = book.add(
        {"horizons": {"24": {"up": 95, "dn": 10}}},
        {"24": {"y_up": 2, "y_dn": 0}})
    assert folded == 0
    assert book.view()["horizons"] == {}


def test_rank_from_quantiles_corrupt_absent():
    assert np.isnan(_rank_from_quantiles(float("inf"), [0.1, 0.5]))
    assert np.isnan(_rank_from_quantiles(0.5, [np.nan, np.nan]))
    assert _rank_from_quantiles(0.5, [0.1, 0.9]) == 50.0


def test_cutoff_nan_as_of_refused():
    with pytest.raises(ValueError):
        check_cutoff([pd.Timestamp("2030-01-01", tz="UTC")],
                     float("nan"), what="x")


def test_evidence_forged_fresh_unweighed():
    from goldenswing.execution.forecast_evidence import forecast_block

    class Ranks:
        bar_time = "2026-01-01"

        def rank(self, h, word):
            return 95.0 if word == "up" else 10.0

    block = forecast_block(
        ranks=Ranks(), direction=1, horizon=24, fresh="false",
        fresh_gate={"live_allowed": "false", "status": "live",
                    "live_variant": "expanding_all"})
    assert block["weighed"] is False
    assert block["fresh_gate"] == "blocked"


def test_friction_nan_spread_refused_not_surviving():
    from goldenswing.forecast.friction import measure_friction
    times = pd.date_range("2026-01-01", periods=3, freq="h", tz="UTC")
    out = measure_friction(
        list(times), [0.9] * 3, [0.1] * 3, [1] * 3, [0] * 3,
        [10.0] * 3,
        pd.Series([np.nan] * 3, index=times), threshold=0.5)
    assert out["n_signals"] == 0
    assert out["hit_rate"] is None


def test_outlook_probability_never_above_one():
    from goldenswing.forecast.outlook import _probabilities
    samples = [{"y_up": 2, "y_dn": 0, "ret_pct": 1.0}
               for _ in range(30)]
    probs = _probabilities(samples, 0.1, samples)
    for key in ("up", "dn", "neutral", "large_up", "large_dn"):
        v = probs.get(key)
        assert v is None or 0.0 <= v <= 1.0
