"""Down-signal tests (audit P5 follow-up): multi-day swing-range
structure features.

The study (prove/study.py, prove/study.log) found the down signal
in the holdout is multi-day swing-range position: price near the
top of its trailing 5/10/20-day H1 range reverses down (dn AUC
0.57-0.84 in every holdout chunk; it anti-predicts up). The
existing `range_pos` uses 20-bar windows — the wrong windows for
a 10-day swing range. These tests pin the mechanism:

- the structure features exist and are computed trailing-only
  (appending a future bar never changes an already-computed row);
- the look-ahead guard refuses a frame carrying a bar after the
  decision instant (the structure block must not bypass it);
- the mechanism itself, on a synthetic range market: rows near
  the range top have swing_range_pos near 1, rows near the
  bottom near 0, and the down-label rate is higher at the top
  than at the bottom;
- the MTF frame wires the structure block in.

The REAL-DATA predictive claim (dn AUC per holdout chunk) is
pinned by the gate evaluation run itself (scripts/
gate_evaluation.py over real Dukascopy M1), not by a unit test:
the repo's real-M1 fixture is 7 days, too short for the 240-bar
H1 windows and the MTF warmup to yield usable rows. The unit
tests pin the mechanism; the gate run pins the numbers.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast import mtf as mtf_mod
from goldenswing.forecast.labels import build_labels_for_horizon
from goldenswing.forecast.structure import (
    STRUCTURE_FEATURES,
    StructureScore,
    build_structure_features,
    structure_member,
)


def _synthetic_h1(n: int = 600, seed: int = 7) -> pd.DataFrame:
    """Deterministic H1 bars: price oscillates in a 3900-4100
    range (a 200-point range, ~13 ATR) with a small noise term.
    After a range top, price falls; after a range bottom, price
    rises — the range-reversal mechanism, by construction."""
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2026-01-01", periods=n, freq="h", tz="UTC")
    base = 4000.0 + 100.0 * np.sin(np.arange(n) / 10.0)
    noise = rng.normal(0.0, 2.0, size=n)
    close = base + noise
    open_ = np.concatenate([[close[0]], close[:-1]])
    high = np.maximum(open_, close) + np.abs(rng.normal(0.0, 2.0, size=n))
    low = np.minimum(open_, close) - np.abs(rng.normal(0.0, 2.0, size=n))
    return pd.DataFrame({"open": open_, "high": high, "low": low,
                         "close": close}, index=idx)


def test_structure_features_exist():
    feats = build_structure_features(_synthetic_h1())
    for name in ("swing_range_pos_120", "swing_range_pos_240",
                 "swing_range_pos_480", "dist_swing_low_atr",
                 "range_width_atr_480"):
        assert name in feats.columns, name
    assert list(feats.columns) == list(STRUCTURE_FEATURES)
    # Warmup drops the first rows (480-bar window); the rest are usable.
    assert len(feats.dropna()) > 0
    assert feats["swing_range_pos_240"].dropna().between(0.0, 1.0).all()


def test_structure_features_trailing_only():
    """Appending a future bar must not change already-computed rows:
    the features are trailing-only, like _tf_features."""
    h1 = _synthetic_h1()
    before = build_structure_features(h1)
    extra = h1.iloc[[-1]].copy()
    extra.index = extra.index + pd.Timedelta(hours=1)
    extra["close"] = extra["close"] + 500.0  # a wild future bar
    extra["high"] = extra["close"] + 5.0
    extra["low"] = extra["close"] - 5.0
    after = build_structure_features(pd.concat([h1, extra]))
    common = before.index.intersection(after.index)
    pd.testing.assert_frame_equal(before.loc[common],
                                  after.loc[common])


def test_structure_guard_refuses_future_bar():
    h1 = _synthetic_h1()
    as_of = h1.index[-1]
    leaked = h1.copy()
    extra = h1.iloc[[-1]].copy()
    extra.index = extra.index + pd.Timedelta(hours=5)
    leaked = pd.concat([leaked, extra])
    with pytest.raises(ValueError, match="after the decision instant"):
        build_structure_features(leaked, as_of=as_of)


def test_swing_range_pos_mechanism():
    """Range-reversal mechanism on the synthetic range market:
    near the range top the position is near 1 and the down-label
    rate is higher than near the bottom."""
    h1 = _synthetic_h1()
    feats = build_structure_features(h1)
    atr = mtf_mod._atr(h1).to_numpy(dtype=float)
    labels = build_labels_for_horizon(h1, atr, 24)
    y_dn = labels["y_dn"].reindex(feats.index)
    pos = feats["swing_range_pos_240"]
    ok = pos.notna() & y_dn.notna()
    assert ok.sum() > 50
    top = ok & (pos >= pos[ok].quantile(0.8))
    bottom = ok & (pos <= pos[ok].quantile(0.2))
    assert pos[top].mean() > 0.8
    assert pos[bottom].mean() < 0.2
    assert y_dn[top].mean() > y_dn[bottom].mean()


def test_mtf_frame_includes_structure():
    """build_mtf_frame wires the structure block in (H1-only frame
    is enough: the structure features come from the H1 frame)."""
    h1 = _synthetic_h1(n=600)
    X = mtf_mod.build_mtf_frame({"H1": h1})
    for name in STRUCTURE_FEATURES:
        assert name in X.columns, name
    assert X["swing_range_pos_240"].notna().sum() > 0


def test_mtf_frame_guard_still_refuses_leaked_frame():
    """A leaked frame is refused by build_mtf_frame even with the
    structure block wired in — the structure features must not
    bypass the look-ahead guard."""
    h1 = _synthetic_h1(n=600)
    as_of = h1.index[-1]
    extra = h1.iloc[[-1]].copy()
    extra.index = extra.index + pd.Timedelta(hours=5)
    leaked = pd.concat([h1, extra])
    with pytest.raises(ValueError, match="after the decision instant"):
        mtf_mod.build_mtf_frame({"H1": leaked}, as_of=as_of)


def test_structure_member_returns_none_without_columns():
    assert structure_member("dn", None) is None
    assert structure_member("dn", ["a", "b"]) is None
    assert structure_member("up", ["h1_ret1"]) is None


def test_structure_score_reads_range_position():
    """The member is a fixed read, not a learned model: fit is a
    no-op, and predict_proba returns the mean swing-range
    position for dn and its complement for up."""
    X = np.array([[0.9, 0.8, 0.7], [0.1, 0.2, 0.3], [0.5, 0.5, 0.5]])
    dn = StructureScore("dn", [0, 1, 2])
    assert dn.fit(X, np.array([1, 0, 1])) is dn
    p = dn.predict_proba(X)
    assert p.shape == (3, 2)
    np.testing.assert_allclose(p[:, 1], [0.8, 0.2, 0.5])
    up = StructureScore("up", [0, 1, 2])
    np.testing.assert_allclose(up.predict_proba(X)[:, 1],
                               [0.2, 0.8, 0.5])
    with pytest.raises(ValueError, match="direction"):
        StructureScore("sideways", [0])


def test_structure_score_neutral_on_nan():
    """A row with no structural read scores 0.5 — neutral, never
    a confident claim.  A PARTIAL row (2 of 3 swing cols) is
    not the 3-scale read the member names either (round8):
    neutral too, never the mean of the surviving cols."""
    dn = StructureScore("dn", [0, 1, 2])
    X = np.array([[np.nan, np.nan, np.nan], [0.9, np.nan, 0.7]])
    p = dn.predict_proba(X)
    np.testing.assert_allclose(p[:, 1], [0.5, 0.5])


def test_fit_on_rows_includes_structure_member():
    """_fit_on_rows adds the structure member to each direction's
    ensemble (equal weight — the simple mean is the system's own
    ensembling convention) when the frame carries the columns,
    and omits it for an older frame that does not."""
    h1 = _synthetic_h1(n=600)
    X = mtf_mod.build_mtf_frame({"H1": h1})
    atr = mtf_mod._atr(h1).to_numpy(dtype=float)
    labels = build_labels_for_horizon(h1, atr, 24)
    y_up = labels["y_up"].reindex(X.index)
    y_dn = labels["y_dn"].reindex(X.index)
    known = y_up.notna().to_numpy()
    Xv = X.to_numpy(dtype=float)
    fitted = mtf_mod._fit_on_rows(Xv, y_up, y_dn, 24, known,
                                  list(X.columns))
    assert "structure" in fitted["models"]["dn"]
    assert "structure" in fitted["models"]["up"]
    # Without the columns, the ensemble is just the 3 learned models.
    X_old = X.drop(columns=list(STRUCTURE_FEATURES))
    fitted_old = mtf_mod._fit_on_rows(
        X_old.to_numpy(dtype=float), y_up, y_dn, 24, known,
        list(X_old.columns))
    assert "structure" not in fitted_old["models"]["dn"]
    assert set(fitted_old["models"]["dn"]) == {
        "gbm", "logreg", "extratrees"}
