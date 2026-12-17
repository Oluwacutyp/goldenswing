"""Forecast stamp alignment (honesty round 2).

Live stack frames are OPEN-stamped (MT5 bar opens, converted to
UTC by feed/mt5.py; hierarchy._causal_window stamp="open" is the
same convention). The gate's resampled frames are CLOSE-stamped
(backtest.mtf12.resample_bars). build_mtf_frame's as-of merge
compared stamps directly, so on live frames a training row read
the H4/D1 bar CONTAINING its decision instant — bars closing up
to +3h/+23h after the decision (measured: D1 median +12h, 95%
of rows future) — while M5/M15 read 55/45 minutes stale. At
serving time the frames are closed-only, so the scored row
could not see those bars: train/serve skew on 18 of 51 columns,
leaked holdout AUC 0.78/0.75 vs honest 0.62/0.56, and the
leak-trained model scored 0.55/0.51 on honest features.

Pins: open-stamped frames (the default) build exactly the frame
their close-stamped twins build; the serving row equals the
training row for the same bar; old-version bundles/artifacts
(trained on leaked features) are refused so they retrain.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast.mtf import (
    BUNDLE_VERSION,
    FEATURE_SET,
    _validate_bundle,
    build_mtf_frame,
    close_stamped_frames,
    last_mtf_row,
)

TF_MIN = {"M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440}


def _frame(n: int, freq: str, seed: int) -> pd.DataFrame:
    idx = pd.date_range("2026-06-01", periods=n, freq=freq, tz="UTC")
    rng = np.random.default_rng(seed)
    close = 4000.0 + np.cumsum(rng.normal(0, 1.5, size=n))
    open_ = close + rng.normal(0, 0.4, size=n)
    high = np.maximum(open_, close) + np.abs(rng.normal(0, 0.5, size=n))
    low = np.minimum(open_, close) - np.abs(rng.normal(0, 0.5, size=n))
    return pd.DataFrame(
        {"open": open_, "high": high, "low": low, "close": close},
        index=idx)


def _open_frames(days: int = 100) -> dict:
    """Stack-shaped frames: every stamp is the bar OPEN."""
    return {
        "M5": _frame(days * 288, "5min", 11),
        "M15": _frame(days * 96, "15min", 12),
        "H1": _frame(days * 24, "h", 13),
        "H4": _frame(days * 6, "4h", 14),
        "D1": _frame(days, "D", 15),
    }


def test_open_stamped_default_equals_close_stamped_twin():
    open_frames = _open_frames()
    close_frames = close_stamped_frames(open_frames, stamp="open")
    X_open = build_mtf_frame(open_frames)  # default: stack convention
    X_close = build_mtf_frame(close_frames, stamp="close")
    pd.testing.assert_frame_equal(X_open, X_close)
    assert len(X_open) >= 500


def test_close_stamped_frames_shifts_by_tf_duration():
    open_frames = _open_frames(days=3)
    closed = close_stamped_frames(open_frames, stamp="open")
    for tf, minutes in TF_MIN.items():
        assert closed[tf].index[0] == open_frames[tf].index[0] \
            + pd.Timedelta(minutes=minutes)
    # Already close-stamped frames pass through untouched.
    again = close_stamped_frames(closed, stamp="close")
    for tf in TF_MIN:
        pd.testing.assert_frame_equal(again[tf], closed[tf])
    with pytest.raises(ValueError):
        close_stamped_frames(open_frames, stamp="middle")


def test_no_row_reads_a_bar_closing_after_its_decision():
    """Poison the last D1 bar: rows deciding before it closes
    must not move when its values change."""
    frames = _open_frames()
    X_before = build_mtf_frame(frames)
    poisoned = {tf: df.copy() for tf, df in frames.items()}
    # Poison INSIDE gold scale (round7/8: a D1 tail beyond
    # 2x the H1 median is a foreign-scale splice and the
    # frame refuses) — still ~3000 away from every real bar,
    # so any leaked read moves the row loudly.
    poisoned["D1"].iloc[-1, :] = [6900.0, 7000.0, 6800.0, 6950.0]
    X_after = build_mtf_frame(poisoned)
    d1_close = frames["D1"].index[-1] + pd.Timedelta(days=1)
    before = X_before[X_before.index < d1_close]
    after = X_after.loc[before.index]
    pd.testing.assert_frame_equal(before, after)


def test_serving_row_equals_training_row_same_bar():
    """Closed-only frames at a decision instant (serving) score
    the same row the full-history build (training) carries."""
    frames = _open_frames()
    X = build_mtf_frame(frames)
    decision = X.index[len(X) // 2]
    serve = {}
    for tf, df in frames.items():
        closed_by = df.index + pd.Timedelta(minutes=TF_MIN[tf]) <= decision
        serve[tf] = df[closed_by]
    row = last_mtf_row(serve)
    assert len(row) == 1
    assert row.index[0] == decision
    pd.testing.assert_series_equal(row.iloc[0], X.loc[decision])


def test_old_bundle_versions_refused_for_retrain():
    assert BUNDLE_VERSION != "forecast-bundle-v2"
    assert FEATURE_SET != "mtf-v2"
    ok, _ = _validate_bundle({
        "version": "forecast-bundle-v2", "symbol": "XAUUSD",
        "features": ["h1_ret1"], "feature_set": "mtf-v2",
        "models": {"up": {}, "dn": {}}, "horizons": {},
        "trained_through": "2026-01-01", "trained_at": "x",
        "ref_quantiles": {}})
    assert not ok


def test_old_trained_artifact_refused_for_retrain():
    from goldenswing.forecast.trained import _validate_artifact

    ok, reason = _validate_artifact({
        "version": __import__(
            "goldenswing.forecast.trained", fromlist=["x"]
        ).ARTIFACT_VERSION,
        "feature_set": "mtf-v2",
        "features": ["h1_ret1"],
        "horizons": {24: {"dir_model": object()}},
        "trained_through": "2026-01-01", "trained_at": "2026-01-01"})
    assert not ok
    assert "feature" in reason
