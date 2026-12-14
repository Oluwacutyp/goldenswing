"""Fore3 residuals: forged graduation, threshold, F3 split,
bundle/artifact junk, labels, lookahead, features, outlook,
calibration, render guards. Corrupt is absent, never fabricated."""
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest


def test_prob_book_forged_cells_do_not_graduate():
    from goldenswing.forecast.trained import ProbabilityBook
    # Single-class cells: 180 up cells claim n=60, ECE 0.05.
    forged = {"horizons": {"24": {"trained": {"n": 60, "cells": {
        "up|9": {"n": 180, "hits": 180, "sum": 171.0}}}}}}
    ok, info = ProbabilityBook(forged).graduated(24)
    assert not ok and info["n"] == 0
    # Bin/sum inconsistency: stated avg 0.99 inside bin 0.
    cells = {}
    for cls in ("up", "dn", "neutral"):
        cells[f"{cls}|0"] = {"n": 60, "hits": 20, "sum": 59.4}
    forged2 = {"horizons": {"24": {"trained": {"cells": cells}}}}
    assert not ProbabilityBook(forged2).graduated(24)[0]
    # Hits total must equal statements (one realized per statement).
    cells = {f"{c}|3": {"n": 60, "hits": 60, "sum": 21.0}
             for c in ("up", "dn", "neutral")}
    forged3 = {"horizons": {"24": {"trained": {"cells": cells}}}}
    assert not ProbabilityBook(forged3).graduated(24)[0]
    # add() refuses probabilities that do not sum to one.
    book = ProbabilityBook()
    assert not book.add(24, "trained",
                        {"up": 0.9, "dn": 0.9, "neutral": 0.9}, "up")
    assert book.add(24, "trained",
                    {"up": 0.5, "dn": 0.3, "neutral": 0.2}, "up")


def test_mt5_threshold_unvalidated():
    from goldenswing.forecast.mt5 import ForecastRanks, MT5Forecaster
    ranks = ForecastRanks(
        bar_time="2026-01-01", close=4000.0,
        ranks={24: {"up": 90.0, "dn": 5.0}}, horizons=(24,))
    for bad in ("80", float("nan"), -5.0, 200.0, True, None):
        fc = MT5Forecaster(bundle_path="x", threshold=bad)
        text, note = fc._decide(ranks)
        assert text is None and "threshold" in note, bad


def test_f3_split_chronological_and_generated_guard():
    from goldenswing.forecast.validation import _split_segments, build_scored_rows
    # Lexical order != chronological across offsets: the +14:00
    # bar is EARLIER in UTC than the naive-looking later string.
    rows = [{"bar_time": "2026-01-02T00:00:00+14:00", "horizon": 24},
            {"bar_time": "2026-01-01T12:00:00+00:00", "horizon": 24},
            {"bar_time": "2026-01-03T00:00:00+00:00", "horizon": 24},
            {"bar_time": "2026-01-04T00:00:00+00:00", "horizon": 24},
            {"bar_time": "2026-01-05T00:00:00+00:00", "horizon": 24}]
    segments, _ = _split_segments(rows)
    eval_bars = {r["bar_time"] for r in segments["eval"]}
    assert "2026-01-02T00:00:00+14:00" in eval_bars  # = Jan1 10Z
    assert "2026-01-05T00:00:00+00:00" not in eval_bars
    # Falsy/absent generated_at cannot bypass the backfill guard.
    base = {"type": "forecast", "bar_time": "2026-01-01T00:00:00",
            "close": 4000.0, "horizons": {"24": {"up": 90, "dn": 5}},
            "outlook": {"horizons": {"24": {
                "method": "band_conditional", "direction": "UP",
                "point_price": 4010.0}}}}
    recon = {"type": "forecast_reconciliation",
             "bar_time": "2026-01-01T00:00:00",
             "horizons": {"24": {"ret_pct": 0.5, "run_up": 30.0,
                                 "run_dn": 5.0}}}
    for gen in (0, "", False, None):
        rec = dict(base, generated_at=gen)
        scored, _cov = build_scored_rows([rec, recon])
        assert scored == [], gen
    rec = dict(base)  # absent entirely
    scored, _cov = build_scored_rows([rec, recon])
    assert scored == []


def _junk_bundle():
    from goldenswing.forecast.labels import HORIZONS
    from goldenswing.forecast.mtf import BUNDLE_VERSION, FEATURE_SET
    return {
        "version": BUNDLE_VERSION, "symbol": "XAUUSD",
        "features": ["f1"], "feature_set": FEATURE_SET,
        "models": {"up": {"m": "junk"}, "dn": {"m": "junk"}},
        "horizons": {h: {"models": {"up": {"m": "junk"},
                                    "dn": {"m": "junk"}}}
                     for h in HORIZONS},
        "trained_through": "2999-01-01", "trained_at": "2026-01-01",
        "ref_quantiles": {h: {"up": [0.1, 0.9], "dn": [0.1, 0.9]}
                          for h in HORIZONS}}


def test_bundle_artifact_junk_models_future_stamps():
    from goldenswing.forecast.mtf import FEATURE_SET, _validate_bundle
    from goldenswing.forecast.trained import ARTIFACT_VERSION, _validate_artifact
    assert not _validate_bundle(_junk_bundle())[0]
    artifact = {"version": ARTIFACT_VERSION,
                "feature_set": FEATURE_SET, "symbol": "XAUUSD",
                "features": ["f1"],
                "horizons": {999: {"dir_model": "junk"}},
                "trained_through": "2999-01-01",
                "trained_at": "2026-01-01"}
    assert not _validate_artifact(artifact)[0]


def _frame(closes, index=None):
    n = len(closes)
    return pd.DataFrame(
        {"open": closes, "high": [c + 1 for c in closes],
         "low": [c - 1 for c in closes], "close": closes},
        index=index if index is not None
        else pd.date_range("2026-01-01", periods=n, freq="h"))


def test_labels_close_outside_range_unsorted_overflow():
    from goldenswing.forecast.labels import build_labels
    df = _frame([100.0] * 10)
    df.loc[df.index[5], "close"] = 1000.0  # outside [low, high]
    df.loc[df.index[5], "high"] = 101.0
    df.loc[df.index[5], "low"] = 99.0
    out = build_labels(df, np.ones(10), horizon=3)
    assert np.isnan(out["y_up"].iloc[2])
    # Unsorted / duplicate timestamps label from the past.
    idx = pd.DatetimeIndex(["2026-01-01 02:00", "2026-01-01 01:00",
                            "2026-01-01 03:00", "2026-01-01 04:00",
                            "2026-01-01 05:00"])
    out = build_labels(_frame([100.0] * 5, idx), np.ones(5),
                       horizon=2)
    assert out["y_up"].isna().all()
    # Overflow barriers fabricate 0/0.
    out = build_labels(_frame([1e308] * 6), np.full(6, 1e308),
                       horizon=2)
    assert out["y_up"].isna().all()


def test_lookahead_nat_and_int_stamps_refused():
    from goldenswing.forecast.lookahead import check_cutoff
    cutoff = pd.Timestamp("2026-01-02", tz="UTC")
    with pytest.raises(ValueError):
        check_cutoff([pd.NaT], cutoff, what="x")
    with pytest.raises(ValueError):
        check_cutoff(pd.RangeIndex(5), cutoff, what="x")
    with pytest.raises(ValueError):
        check_cutoff([pd.Timestamp("2026-01-01", tz="UTC")],
                     12345, what="x")


def test_features_str_state_no_crash_no_fabrication():
    from goldenswing.forecast.features import build_feature_frame
    state = SimpleNamespace(
        bias="x", trend=["up"], structure_event_age="x",
        last_structure_event=None, trend_since="x", sweep_age=None,
        last_sweep=None, pools_above=[SimpleNamespace(price="x")],
        pools_below=[], close="x", atr="x", bull_disp_3="x",
        bear_disp_3=None, bull_disp_age=None, bear_disp_age=None,
        active_fvgs=[SimpleNamespace(direction=1, bottom="x",
                                     top="y")],
        active_obs=[], eq_position="x", zone=["premium"],
        range_high="x", range_low=None, atr_percentile="x",
        vol_regime=["normal"], momentum="x", body_ratio=None,
        daily_bias=None, daily_trend=None, session=["asia"],
        killzone="yes", session_high="x", session_low=None,
        features=None)
    opinions = pd.DataFrame({"det_score": ["90"], "det_dir": [True],
                             "det_sweep": [True]})
    X = build_feature_frame([state], opinions)
    assert len(X) == 1
    assert np.isnan(X["det_score"].iloc[0])
    assert X["det_dir"].iloc[0] == 0.0
    assert X["killzone"].iloc[0] == 0.0


def test_outlook_pool_complete_rows_and_inf_point():
    from goldenswing.forecast.outlook import horizon_outlook
    # 30 ret rows but only 1 complete: n must not claim 30.
    samples = [{"horizon": 24, "up": 90.0, "dn": 5.0,
                "ret_pct": 1.0,
                "run_up": 30.0 if i == 0 else None,
                "run_dn": 5.0 if i == 0 else None}
               for i in range(30)]
    out = horizon_outlook(horizon=24, up_rank=90.0, dn_rank=5.0,
                          close=4000.0, atr=10.0, samples=samples,
                          h1=None, disagreement=None)
    assert out["point_price"] is None
    # Corrupt magnitudes never render an inf point price.
    samples = [{"horizon": 24, "up": 90.0, "dn": 5.0,
                "ret_pct": 1e308, "run_up": 30.0, "run_dn": 5.0}
               for _ in range(30)]
    out = horizon_outlook(horizon=24, up_rank=90.0, dn_rank=5.0,
                          close=4000.0, atr=10.0, samples=samples,
                          h1=None, disagreement=None)
    assert out["point_price"] is None


def test_calibration_inf_horizon_key_and_ret_overflow():
    from goldenswing.forecast.calibration import realized_outcomes
    idx = pd.date_range("2026-01-01", periods=40, freq="h")
    h1 = _frame([100.0] * 40, idx)
    record = {"bar_time": str(idx[0]),
              "horizons": {float("inf"): {}, 24: {}}}
    out = realized_outcomes(record, h1)  # must not raise
    assert set(out) == {"24"}
    h1b = _frame([1e-308] + [100.0] * 38 + [1e308], idx)
    h1b.loc[idx[0], ["open", "high", "low"]] = [1e-308] * 3
    record = {"bar_time": str(idx[15]), "horizons": {24: {}}}
    out = realized_outcomes(record, h1b)
    assert all(np.isfinite(v) for o in out.values()
               for v in o.values())


def test_render_trust_and_forecast_block_type_guards():
    from goldenswing.execution.forecast_evidence import (
        forecast_block,
        render_trust_lines,
    )
    assert render_trust_lines(["junk"]) == []
    assert render_trust_lines(
        {"horizons": {"24": ["junk"]}}) == []
    block = forecast_block(ranks=object(), direction=True,
                           horizon="x", fresh=True)
    assert block["stance"] == "absent" and not block["weighed"]
    block = forecast_block(ranks=object(), direction=1,
                           horizon=24, fresh=True)
    assert block["stance"] == "absent"
