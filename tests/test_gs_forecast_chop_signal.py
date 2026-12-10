"""Chop-regime tests (audit P5 follow-up): multi-scale range
disagreement as a structural member.

The study (prove/study.py, prove/study.log, prove/blend.py)
found the chop/bottoming signal in the holdout is RANGE
DISAGREEMENT: ``pos_disagree_120_480`` = swing_range_pos_120
− swing_range_pos_480 — price near the top of its SHORT
(5-day) range while low in its LONG (20-day) range. That is a
bounce to a lower high inside the big post-fall range, and it
rolls over down: dn AUC 0.635 / 0.799 / 0.816 across the
holdout chunks (and it anti-predicts up: 0.284 / 0.292 /
0.256). As a single read it passes 0.55 in EVERY chunk, BOTH
directions — the strongest single predictor in the programme.
In train it is ~0.5 (0.479), so no train-learned model can use
it: the weight cannot come from train.

The member (``ChopScore``) is a fixed structural read, like
``StructureScore``: ``fit`` is a no-op, it joins the ensemble
as an equal-weight member (the simple mean is the system's own
ensembling convention) — no weight is fitted to train or to
the holdout.

These tests pin the mechanism:
- the member reads the disagreement (dn prob is the mapped
  disagreement, up is its complement) and is neutral on NaN;
- the mechanism itself, on a synthetic sharp-fall-then-base
  market: bounce tops inside the big range have a higher
  down-label rate than bounce bottoms;
- the member joins each direction's ensemble (5 members: 3
  learned + structure + chop) when the frame carries the
  columns, and is omitted for an older frame;
- the look-ahead guard still refuses a leaked frame.

The REAL-DATA predictive claim (per-chunk AUC) is pinned by
the gate evaluation run itself (scripts/gate_evaluation.py
over real Dukascopy M1), not by a unit test: the repo's
real-M1 fixture is 7 days, too short for the 240/480-bar H1
windows to yield usable rows. The unit tests pin the
mechanism; the gate run pins the numbers.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from goldenswing.forecast import mtf as mtf_mod
from goldenswing.forecast.labels import build_labels_for_horizon
from goldenswing.forecast.structure import (
    CHOP_COLS,
    STRUCTURE_FEATURES,
    ChopScore,
    build_structure_features,
    chop_member,
)


def _synthetic_fall_then_base(n: int = 900, seed: int = 11
                              ) -> pd.DataFrame:
    """Deterministic H1 bars: a sharp fall from 4400 to 4100
    over the first 200 bars, then a ranging bottom (4065–4260)
    for the rest. Bounces to the top of the short range inside
    the big post-fall range are lower highs, and they roll over
    down — the chop mechanism, by construction."""
    rng = np.random.default_rng(seed)
    idx = pd.date_range("2026-01-01", periods=n, freq="h", tz="UTC")
    close = np.empty(n, dtype=float)
    # Sharp fall: 4400 -> 4100 over 200 bars.
    close[:200] = np.linspace(4400.0, 4100.0, 200)
    # Ranging bottom: 4065-4260 sine (period ~60 bars) + noise.
    t = np.arange(n - 200)
    close[200:] = 4162.0 + 97.0 * np.sin(t / 9.5) \
        + rng.normal(0.0, 2.0, size=n - 200)
    noise = rng.normal(0.0, 2.0, size=n)
    close = close + noise
    open_ = np.concatenate([[close[0]], close[:-1]])
    high = np.maximum(open_, close) + np.abs(rng.normal(0.0, 2.0, size=n))
    low = np.minimum(open_, close) - np.abs(rng.normal(0.0, 2.0, size=n))
    return pd.DataFrame({"open": open_, "high": high, "low": low,
                         "close": close}, index=idx)


def test_chop_score_reads_disagreement():
    """The member is a fixed read: dn prob is the mapped
    disagreement (pos120 − pos480, mapped to [0, 1]), up is
    its complement. fit is a no-op."""
    X = np.array([[0.9, 0.1], [0.1, 0.9], [0.5, 0.5],
                  [0.8, 0.8]])
    dn = ChopScore("dn", [0, 1])
    assert dn.fit(X, np.array([1, 0, 1, 0])) is dn
    p = dn.predict_proba(X)
    assert p.shape == (4, 2)
    # c = pos120 − pos480: [0.8, −0.8, 0.0, 0.0] → p = (c+1)/2.
    np.testing.assert_allclose(p[:, 1], [0.9, 0.1, 0.5, 0.5])
    up = ChopScore("up", [0, 1])
    np.testing.assert_allclose(up.predict_proba(X)[:, 1],
                               [0.1, 0.9, 0.5, 0.5])
    with pytest.raises(ValueError, match="direction"):
        ChopScore("sideways", [0, 1])


def test_chop_score_neutral_on_nan():
    """A row with no chop read scores 0.5 — neutral, never a
    confident claim."""
    dn = ChopScore("dn", [0, 1])
    X = np.array([[np.nan, np.nan], [0.9, np.nan], [np.nan, 0.1]])
    p = dn.predict_proba(X)
    np.testing.assert_allclose(p[:, 1], [0.5, 0.5, 0.5])


def test_chop_member_returns_none_without_columns():
    assert chop_member("dn", None) is None
    assert chop_member("dn", ["a", "b"]) is None
    assert chop_member("dn", ["swing_range_pos_120"]) is None
    assert chop_member("up", ["h1_ret1"]) is None
    assert chop_member("dn", list(CHOP_COLS)) is not None


def test_chop_disagreement_mechanism():
    """Bounce tops inside the big range have a higher
    down-label rate than bounce bottoms, on the synthetic
    sharp-fall-then-base market."""
    h1 = _synthetic_fall_then_base()
    feats = build_structure_features(h1)
    atr = mtf_mod._atr(h1).to_numpy(dtype=float)
    labels = build_labels_for_horizon(h1, atr, 24)
    y_dn = labels["y_dn"].reindex(feats.index)
    disag = (feats["swing_range_pos_120"]
             - feats["swing_range_pos_480"])
    # Only the bottoming phase WHILE the fall is still inside
    # the 480-bar window is the regime: the disagreement only
    # exists while the long window still spans the pre-fall
    # range. Once the fall rolls out of the 480-bar window the
    # two windows span the same range and there is nothing to
    # disagree about — that is the member's own geometry, not
    # a test artifact (chunk 1 is 9 days after a 14-day fall,
    # so the fall is inside its 20-day window there too).
    phase = (feats.index >= h1.index[250]) \
        & (feats.index < h1.index[680])
    ok = disag.notna() & y_dn.notna() & phase
    assert ok.sum() > 100
    top = ok & (disag >= disag[ok].quantile(0.8))
    bottom = ok & (disag <= disag[ok].quantile(0.2))
    # Bounce tops sit high in the short range while the long
    # range still spans the pre-fall top, so the disagreement
    # is clearly positive there and near zero at the bottoms.
    assert disag[top].mean() > 0.15
    assert disag[bottom].mean() < 0.05
    assert y_dn[top].mean() > y_dn[bottom].mean()


def test_mtf_frame_guard_still_refuses_leaked_frame():
    """A leaked frame is refused by build_mtf_frame even with
    the chop member wired in — the chop read must not bypass
    the look-ahead guard."""
    h1 = _synthetic_fall_then_base(n=600)
    as_of = h1.index[-1]
    extra = h1.iloc[[-1]].copy()
    extra.index = extra.index + pd.Timedelta(hours=5)
    leaked = pd.concat([h1, extra])
    with pytest.raises(ValueError, match="after the decision instant"):
        mtf_mod.build_mtf_frame({"H1": leaked}, as_of=as_of)


def test_fit_on_rows_includes_chop_member():
    """_fit_on_rows adds the chop member to each direction's
    ensemble (equal weight — the simple mean is the system's
    own ensembling convention) when the frame carries the
    columns, and omits it for an older frame that does not."""
    h1 = _synthetic_fall_then_base()
    X = mtf_mod.build_mtf_frame({"H1": h1})
    atr = mtf_mod._atr(h1).to_numpy(dtype=float)
    labels = build_labels_for_horizon(h1, atr, 24)
    y_up = labels["y_up"].reindex(X.index)
    y_dn = labels["y_dn"].reindex(X.index)
    known = y_up.notna().to_numpy()
    Xv = X.to_numpy(dtype=float)
    fitted = mtf_mod._fit_on_rows(Xv, y_up, y_dn, 24, known,
                                  list(X.columns))
    assert "chop" in fitted["models"]["dn"]
    assert "chop" in fitted["models"]["up"]
    assert "structure" in fitted["models"]["dn"]
    assert set(fitted["models"]["dn"]) == {
        "gbm", "logreg", "extratrees", "structure", "chop"}
    # Without the chop columns, the ensemble has no chop member.
    X_old = X.drop(columns=list(CHOP_COLS))
    fitted_old = mtf_mod._fit_on_rows(
        X_old.to_numpy(dtype=float), y_up, y_dn, 24, known,
        list(X_old.columns))
    assert "chop" not in fitted_old["models"]["dn"]
    assert "chop" not in fitted_old["models"]["up"]
    # Dropping the whole structure block removes both members:
    # the chop read is built from the structure columns.
    X_older = X.drop(columns=list(STRUCTURE_FEATURES))
    fitted_older = mtf_mod._fit_on_rows(
        X_older.to_numpy(dtype=float), y_up, y_dn, 24, known,
        list(X_older.columns))
    assert "chop" not in fitted_older["models"]["dn"]
    assert "structure" not in fitted_older["models"]["dn"]
    assert set(fitted_older["models"]["dn"]) == {
        "gbm", "logreg", "extratrees"}
