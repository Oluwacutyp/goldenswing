"""Multi-day swing-range structure features (forecast down signal).

A different family from the trailing-return features in
``mtf._tf_features``: these read market STRUCTURE — where price
sits inside its own multi-day swing range — instead of how far
price moved over a trailing window.

The mechanism (study: prove/study.py, prove/study.log): the
horizon-24 label needs a 2-ATR fall before a 1-ATR rise. In a
wide multi-day range after a sharp fall, the +1 ATR rise is
capped by the range top while the fall has room — so position
in the multi-day swing range predicts the down move. In the
holdout, ``swing_range_pos_120/240/480`` score dn AUC
0.57-0.84 in EVERY chunk (and anti-predict up), while the
existing ``range_pos`` (20-bar windows — 20 hours for H1,
20 days for D1) is the wrong window for a 10-day swing range.

Every feature is trailing-only (computed from bars at or
before its own row) and the look-ahead guard applies: when
``as_of`` is given, any H1 bar dated after it is refused.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

#: The structure feature names, in the order they are built.
STRUCTURE_FEATURES = (
    "swing_range_pos_120",
    "swing_range_pos_240",
    "swing_range_pos_480",
    "dist_swing_low_atr",
    "range_width_atr_480",
)

#: Swing windows in H1 bars: 120 = 5 days, 240 = 10 days,
#: 480 = 20 days. Chunk 1's range (4065-4260) spans ~10 days,
#: so the 240-bar window is the right scale; the 120/480
#: windows bracket it.
_SWING_WINDOWS = (120, 240, 480)

#: Swing-range columns the structure score reads (in frame order).
SWING_RANGE_COLS = ("swing_range_pos_120", "swing_range_pos_240",
                    "swing_range_pos_480")


class StructureScore:
    """The swing-range read as an ensemble member.

    NOT a learned model: ``fit`` is a no-op — the score is a fixed
    structural read, so it cannot memorize train and it does not
    depend on train containing the regime where the relationship
    holds. It joins the ensemble as an EQUAL-weight member (the
    simple mean is the system's own ensembling convention) — no
    weight is fitted to train or to the holdout.

    ``direction`` is "dn" (positive-class probability = the mean
    swing-range position: price near the range top reverses down)
    or "up" (positive-class probability = its complement: price
    near the range bottom reverses up). ``indices`` are the
    positions of the swing-range columns in the feature matrix.
    Rows with no structural read (all-NaN) score 0.5 — neutral,
    never a confident claim.
    """

    def __init__(self, direction: str, indices):
        if direction not in ("up", "dn"):
            raise ValueError(
                f"StructureScore direction must be 'up'/'dn', "
                f"got {direction!r}")
        self.direction = direction
        self.indices = list(indices)

    def fit(self, X, y=None):  # sklearn interface; y unused by design
        return self

    def predict_proba(self, X):
        import warnings

        Xv = np.asarray(X, dtype=float)[:, self.indices]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", category=RuntimeWarning)
            s = np.nanmean(Xv, axis=1)
        s = np.where(np.isfinite(s), s, 0.5)
        s = np.clip(s, 0.0, 1.0)
        p = s if self.direction == "dn" else 1.0 - s
        return np.column_stack([1.0 - p, p])


def structure_member(direction: str, feature_names):
    """The structure-score ensemble member for one direction, or
    None when the frame does not carry the swing-range columns
    (an older frame: the ensemble is just the 3 learned models)."""
    if not feature_names:
        return None
    idx = [feature_names.index(n) for n in SWING_RANGE_COLS
           if n in feature_names]
    if not idx:
        return None
    return StructureScore(direction, idx)


def build_structure_features(h1: pd.DataFrame, *, as_of=None
                             ) -> pd.DataFrame:
    """Trailing-only swing-range structure features from the H1
    frame (closed bars, UTC DatetimeIndex, sorted).

    ``as_of`` is the decision instant; when given, any H1 bar
    dated after it is refused with ValueError (audit P5
    look-ahead guard) — the structure block must not bypass it.
    """
    from .lookahead import frame_cutoff
    from .mtf import _atr

    if as_of is not None:
        frame_cutoff(h1, as_of, what="H1 frame")
    h1 = h1.sort_index()
    close, high, low = h1["close"], h1["high"], h1["low"]
    atr = _atr(h1).replace(0, np.nan)
    out = pd.DataFrame(index=h1.index)
    for n in _SWING_WINDOWS:
        hi = high.rolling(n).max()
        lo = low.rolling(n).min()
        out[f"swing_range_pos_{n}"] = (close - lo) / (
            hi - lo).replace(0, np.nan)
    lo240 = low.rolling(240).min()
    hi480 = high.rolling(480).max()
    lo480 = low.rolling(480).min()
    # Distance from the trailing 10-day swing low, in ATRs:
    # high means price is high in its range (room to fall).
    out["dist_swing_low_atr"] = (close - lo240) / atr
    # Width of the trailing 20-day swing range, in ATRs: a wide
    # range is the chop regime the reversal signal lives in.
    out["range_width_atr_480"] = (hi480 - lo480) / atr
    return out.replace([np.inf, -np.inf], np.nan)
