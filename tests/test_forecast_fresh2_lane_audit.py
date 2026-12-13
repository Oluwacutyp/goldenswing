"""Forecast fresh-pipeline lane audit (2026-12-13): defects
found tracing the pipeline end-to-end, pinned at cause.

1. A fit that cannot train (single-class labels in a
   regime-matched subset) raised out of evaluate_fresh — no
   verdict journaled, runner retried hourly forever.
2. Future-dated frame bars minted labels from outcomes that
   had not happened (no now cap in evaluate_frames / cycle).
3. A shallow forged fresh_gate payload passed the evidence
   vote's consistency check.
4. due_blocks stalled forever when history shrank or the
   persisted trigger was forged huge.
"""
import copy

import numpy as np
import pandas as pd

from goldenswing.execution.forecast_evidence import forecast_block
from goldenswing.forecast.fresh_pipeline import (
    due_blocks,
    evaluate_frames,
    evaluate_fresh,
    fresh_gate_live,
)


def _frame(n=1400):
    times = pd.date_range("2026-11-01", periods=n, freq="h",
                          tz="UTC")
    rng = np.random.default_rng(7)
    X = pd.DataFrame({"f": rng.normal(size=n)}, index=times)
    y_up = pd.Series((X["f"] > 0).astype(float), index=times)
    return X, y_up, 1.0 - y_up, np.full(n, 10.0), \
        np.full(n, 0.24)


def _perfect_fit(Xv, y_up, y_dn, train_mask, rows):
    p_up = (Xv[rows, 0] > 0).astype(float) * 0.9 + 0.05
    return p_up, 1.0 - p_up, p_up


def test_fit_failure_abstains_group_not_kills_evaluation():
    X, y_up, y_dn, atr, spread = _frame()
    calls = {"n": 0}

    def flaky(Xv, yu, yd, train_mask, rows):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ValueError(
                "This solver needs samples of at least "
                "2 classes")
        return _perfect_fit(Xv, yu, yd, train_mask, rows)

    out = evaluate_fresh(X, y_up, y_dn, atr, spread,
                         fit_predict=flaky)
    first = out["variants"]["expanding_all"]
    assert first["fit_failures"] == 1
    assert first["abstained"] > 0
    # Other variants still graded; verdict exists either way.
    assert out["blocks_evaluated"] > 0
    assert out["status"] in ("live", "blocked")


def test_single_class_labels_default_fit_abstains():
    # Real house ensemble, y_dn single-class: sklearn refuses.
    # The evaluation must complete blocked, not raise.
    X, y_up, _y_dn, atr, spread = _frame()
    y_dn = pd.Series(np.zeros(len(X)), index=X.index)
    out = evaluate_fresh(X, y_up, y_dn, atr, spread)
    assert out["live_allowed"] is False
    assert out["variants"]["expanding_all"]["fit_failures"] > 0


def _ohlc(times, base=4000.0):
    rng = np.random.default_rng(3)
    close = base + np.cumsum(rng.normal(size=len(times)))
    return pd.DataFrame(
        {"open": close, "high": close + 1.0,
         "low": close - 1.0, "close": close,
         "spread": np.full(len(times), 24.0)}, index=times)


def test_evaluate_frames_now_cap_drops_future_bars():
    # Fresh-labelled rows exist only in the future-dated tail:
    # with now before FRESH_START nothing can be graded.
    h1_times = pd.date_range("2026-10-01", periods=2400,
                             freq="h", tz="UTC")
    frames = {"H1": _ohlc(h1_times),
              "H4": _ohlc(h1_times[::4]),
              "D1": _ohlc(h1_times[::24])}
    capped = evaluate_frames(
        frames, now=pd.Timestamp("2026-12-11", tz="UTC"))
    assert capped["blocks_evaluated"] == 0
    assert capped["live_allowed"] is False
    uncapped = evaluate_frames(frames)
    assert uncapped["blocks_evaluated"] > 0


def test_fresh_gate_live_deep_validation():
    X, y_up, y_dn, atr, spread = _frame()
    honest = evaluate_fresh(X, y_up, y_dn, atr, spread,
                            fit_predict=_perfect_fit)
    assert honest["live_allowed"] is True
    assert fresh_gate_live(honest) is True
    # Shallow forgery.
    assert fresh_gate_live(
        {"live_allowed": True, "status": "live",
         "live_variant": "expanding_all"}) is False
    # Tampered counts / gates / metrics.
    for mutate in (
            lambda p: p.update(blocks_evaluated=99),
            lambda p: p.update(fresh_rows_graded=10 ** 6),
            lambda p: p["variants"]["expanding_all"]
            ["verdict"]["gates"]["friction"].update(
                verdict="FAIL"),
            lambda p: p["variants"]["expanding_all"].update(
                auc_up=1.5),
            lambda p: p["variants"].pop("vol_matched"),
            lambda p: p.update(live_variant="trend_matched"),
    ):
        forged = copy.deepcopy(honest)
        mutate(forged)
        assert fresh_gate_live(forged) is False
    for junk in (None, {}, [], "live", 1, True):
        assert fresh_gate_live(junk) is False


def test_forged_gate_unweighed_in_evidence_block():
    class _Ranks:
        bar_time = "2026-12-12 00:00+00:00"

        def rank(self, horizon, word):
            return 92.0 if word == "up" else 40.0

    book = {"horizons": {"24": {"up": {
        "base_rate": 0.28,
        "bands": [{"band": "80-90", "n": 15, "rate": 0.40},
                  {"band": "90+", "n": 10, "rate": 0.50}]}}}}
    b = forecast_block(
        ranks=_Ranks(), direction=1, horizon=24, fresh=True,
        book_view=book,
        fresh_gate={"live_allowed": True, "status": "live",
                    "live_variant": "expanding_all"})
    assert b["fresh_gate"] == "blocked"
    assert b["weighed"] is False


def test_due_blocks_shrunken_or_forged_trigger_rearms():
    assert due_blocks({"trigger_blocks": 5}, 2) is True
    assert due_blocks({"trigger_blocks": 10 ** 9}, 1) is True
    assert due_blocks({"trigger_blocks": 2}, 2) is False
    assert due_blocks({"trigger_blocks": 2}, 3) is True
    assert due_blocks({}, 0) is False
    assert due_blocks({"trigger_blocks": "junk"}, 1) is True
