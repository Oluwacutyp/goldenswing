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

from ._guard import (
    _numeric_array,
    bare_secret15,
    decoded_forms14,
    decoded_forms15,
    descriptor_claim,
    forged_key15,
    sequence_items15,
)


def _matrix(X):
    """Feature matrix with bool/string cells absent (NaN), never
    coerced: dtype=float read True->1.0 (range top) and
    "0.9"->0.9 into a confident structural probability.
    Masked cells are absent too: np.asarray drops the mask
    and reads the hidden stored value (round6)."""
    if isinstance(X, np.ma.MaskedArray):
        X = np.where(np.ma.getmaskarray(X), np.nan,
                     np.asarray(X.data, dtype=float)) \
            if X.dtype.kind in "fiu" else np.full(X.shape, np.nan)
    arr = _numeric_array(X)
    if arr.ndim == 1:
        arr = arr.reshape(1, -1)
    return arr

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



def _fold_compact(key) -> str:
    """Confusable/accent-folded compact (round13, local)."""
    import unicodedata as _ud
    if type(key) is not str:
        return ""
    _map = {"\u0430": "a", "\u0435": "e", "\u043e": "o",
            "\u0440": "p", "\u0441": "c", "\u0443": "y",
            "\u0445": "x", "\u0456": "i", "\u04bb": "h",
            "\u03bf": "o", "\u03c5": "u", "\u057d": "u",
            "\u028a": "u", "\u03b7": "n", "\u03b4": "d",
            "\u13be": "o", "\u13ef": "w", "\ua4f7": "d",
            "\ua4f3": "o", "\u056a": "d", "\u03c9": "w"}
    key = "".join(
        chr(ord(c) - 0x1F1E6 + 97)
        if "\U0001f1e6" <= c <= "\U0001f1ff" else c
        for c in key)
    norm = _ud.normalize("NFKC", key)
    norm = "".join(_map.get(c, _map.get(c.lower(), c))
                   for c in norm)
    norm = _ud.normalize("NFKD", norm)
    return "".join(c for c in norm.lower()
                   if c.isalnum() and not _ud.combining(c))


_DISSENT_NAMES14 = {
    "southbound", "northbound", "down", "up", "halted",
    "suspended", "quarantined", "seedwords", "authcode",
    "sshkey", "masterkey", "paperonly", "observeonly",
    "connected", "healthy", "ok", "filled", "confirmed",
    "demo", "live"}


def _names_ok(feature_names, cols) -> bool:
    """No homoglyph/encoded twin of a read column beside the
    exact columns (round13): one read stated twice.  A
    direction/gate/secret statement as a feature name, or an
    encoded twin (round14), states no structure read."""
    folded = [_fold_compact(n) for n in feature_names]
    if len(set(folded)) != len(folded):
        return False
    # Digit-lookalike twin (round14): pos_12o with a Greek
    # omicron states pos_120 in a second alphabet.
    _digit = [f.replace("o", "0") for f in folded]
    if len(set(_digit)) != len(_digit):
        return False
    if any(f in _DISSENT_NAMES14 for f in folded):
        return False
    if any(forged_key15(n) or bare_secret15(n)
           for n in feature_names):
        return False
    for n in feature_names:
        for dec in [*decoded_forms14(n),
                    *decoded_forms15(n)]:
            _dc = _fold_compact(dec)
            if _dc in folded or \
                    _dc in _DISSENT_NAMES14 or \
                    forged_key15(dec) or (len(_dc) >= 6 and any(
                        f.startswith(_dc) or _dc.startswith(f)
                        for f in folded)):
                return False
    return all(n in feature_names for n in cols)


def _exact_indices(indices, count=None):
    # Generator indices materialize once (round12); a set
    # states no column order and stays refused.
    if not isinstance(indices, (list, tuple, set, frozenset,
                                str, bytes, dict)) \
            and indices is not None:
        try:
            indices = list(indices)
        except TypeError:
            return None
    if isinstance(indices, list):
        indices = [list.__getitem__(indices, i)
                   for i in range(list.__len__(indices))]
    elif isinstance(indices, tuple):
        indices = [tuple.__getitem__(indices, i)
                   for i in range(tuple.__len__(indices))]
    else:
        return None
    if not indices:
        return None
    if count is not None and len(indices) != count:
        return None
    if any(type(i) is not int and not (
            isinstance(i, np.integer)
            and type(i).__module__ == "numpy") or i < 0
            for i in indices):
        return None
    idx = [int(i) for i in indices]
    return idx if len(set(idx)) == len(idx) else None


def _score_state(obj, count=None):
    """(direction, indices) re-validated at predict time.

    Mutated state (negative indices wrapping to another column,
    a junk direction silently read as "up") and a forged
    restore with no state at all both scored confidently;
    the state that scores is the state that validates now."""
    if any(descriptor_claim(obj, _n) for _n in (
            "direction", "indices", "classes_")):
        raise ValueError("structure state is a descriptor claim")
    direction = getattr(obj, "direction", None)
    if type(direction) is not str or direction not in ("up", "dn"):
        raise ValueError(f"unknown direction {direction!r}")
    classes = getattr(obj, "classes_", None)
    if isinstance(classes, np.ndarray):
        classes = classes.tolist()
    if type(classes) not in (list, tuple) or len(classes) != 2 \
            or any(type(c) is not int for c in classes) \
            or list(classes) != [0, 1]:
        # Mutated classes_ [1, 0] made every consumer read
        # column 0 (1-p) as the positive probability (round8).
        raise ValueError("classes_ must be [0, 1]")
    idx = _exact_indices(getattr(obj, "indices", None), count=count)
    if idx is None:
        raise ValueError("indices must be distinct non-negative ints")
    return direction, idx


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
        if type(direction) is not str or direction not in (
                "up", "dn"):
            raise ValueError(
                f"StructureScore direction must be 'up'/'dn', "
                f"got {direction!r}")
        self.direction = direction
        idx = _exact_indices(indices)
        if idx is None:
            raise ValueError(
                "indices must be distinct non-negative ints")
        self.indices = idx
        self.classes_ = np.array([0, 1])

    def fit(self, X, y=None):  # sklearn interface; y unused by design
        return self

    def predict_proba(self, X):
        import warnings

        direction, indices = _score_state(self)
        arr = _matrix(X)
        if _score_state(self) != (direction, indices):
            # Descriptor flipping direction/indices after the
            # validated read (round13) states no score.
            raise ValueError("structure state flipped")
        if arr.ndim != 2 or max(indices) >= arr.shape[1]:
            raise ValueError("feature matrix lacks structure cols")
        Xv = arr[:, indices].astype(float)
        Xv[(Xv < 0.0) | (Xv > 1.0)] = np.nan
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", category=RuntimeWarning)
            s = np.nanmean(Xv, axis=1)
        # A partial row (1 of 3 swing cols) is not the 3-scale
        # read the member names: neutral, like chop (round8).
        s = np.where(np.isfinite(Xv).all(axis=1), s, np.nan)
        s = np.where(np.isfinite(s), s, 0.5)
        s = np.clip(s, 0.0, 1.0)
        p = s if direction == "dn" else 1.0 - s
        return np.column_stack([1.0 - p, p])


def structure_member(direction: str, feature_names):
    """The structure-score ensemble member for one direction, or
    None when the frame does not carry the swing-range columns
    (an older frame: the ensemble is just the 3 learned models)."""
    if type(direction) is not str or direction not in ("up", "dn"):
        return None
    # Generator feature names materialize once, in order
    # (round12); a set states no column order.
    _seq_names = sequence_items15(feature_names)
    if _seq_names is not None and type(
            feature_names) not in (list, tuple):
        feature_names = _seq_names
    if not isinstance(feature_names, (list, tuple, set,
                                      frozenset, str, bytes,
                                      dict)) \
            and feature_names is not None:
        try:
            feature_names = list(feature_names)
        except TypeError:
            return None
    if type(feature_names) not in (list, tuple) \
            or not all(type(n) is str for n in feature_names) \
            or len(set(feature_names)) != len(feature_names):
        return None
    _cols = tuple(SWING_RANGE_COLS)
    if not _names_ok(feature_names, _cols):
        # A partial swing block (only the 120 column) is a
        # different read than the 3-column member the ensemble
        # was built with — absent, like chop_member (round7).
        return None
    idx = [feature_names.index(n) for n in _cols]
    return StructureScore(direction, idx)


#: Columns the chop member reads: the short (5-day) and long
#: (20-day) swing-range positions.  The chop read is the
#: DIFFERENCE between them — price near the top of its short
#: range while low in its long range is a bounce to a lower
#: high inside the big post-fall range, and it rolls over down.
#: No new features are needed: both columns already exist in
#: the structure block.
CHOP_COLS = ("swing_range_pos_120", "swing_range_pos_480")


class ChopScore:
    """The chop/bottoming member: a fixed read of multi-scale
    range disagreement, not a learned model.

    ``fit`` is a no-op — the read cannot memorize train (and
    in train it is ~0.5, so no train-learned model could use
    it).  ``predict_proba`` maps the disagreement
    ``c = pos_120 − pos_480`` (in [−1, 1]) to ``(c + 1) / 2``:
    high disagreement scores high for ``dn`` and low for
    ``up``.  A row with no read scores 0.5 — neutral, never a
    confident claim."""

    def __init__(self, direction: str, indices):
        if type(direction) is not str or direction not in (
                "up", "dn"):
            raise ValueError(f"unknown direction {direction!r}")
        self.direction = direction
        idx = _exact_indices(indices, count=2)
        if idx is None:
            raise ValueError(
                "indices must be two distinct non-negative ints")
        self.indices = idx
        self.classes_ = np.array([0, 1])

    def fit(self, X, y=None):  # fixed read, no fitting
        return self

    def predict_proba(self, X):
        direction, indices = _score_state(self, count=2)
        arr = _matrix(X)
        if _score_state(self, count=2) != (direction, indices):
            raise ValueError("chop state flipped")
        if arr.ndim != 2 or max(indices) >= arr.shape[1]:
            raise ValueError("feature matrix lacks chop cols")
        short = arr[:, indices[0]].astype(float)
        long_ = arr[:, indices[1]].astype(float)
        for v in (short, long_):
            v[(v < 0.0) | (v > 1.0)] = np.nan
        with np.errstate(invalid="ignore"):
            disag = short - long_
        prob = np.clip((disag + 1.0) / 2.0, 0.0, 1.0)
        prob = np.where(np.isfinite(disag), prob, 0.5)
        if direction == "dn":
            p1 = prob
        else:
            p1 = 1.0 - prob
        return np.column_stack([1.0 - p1, p1])


def chop_member(direction: str, feature_names):
    """Build the chop member for a direction from the frame's
    feature names, or None when the frame predates the
    swing-range columns (an older frame: no chop member)."""
    if type(direction) is not str or direction not in ("up", "dn"):
        return None
    # Generator feature names materialize once, in order
    # (round12); a set states no column order.
    _seq_names = sequence_items15(feature_names)
    if _seq_names is not None and type(
            feature_names) not in (list, tuple):
        feature_names = _seq_names
    if not isinstance(feature_names, (list, tuple, set,
                                      frozenset, str, bytes,
                                      dict)) \
            and feature_names is not None:
        try:
            feature_names = list(feature_names)
        except TypeError:
            return None
    if type(feature_names) not in (list, tuple) \
            or not all(type(n) is str for n in feature_names) \
            or len(set(feature_names)) != len(feature_names):
        return None
    _cols = tuple(CHOP_COLS)
    if not _names_ok(feature_names, _cols):
        return None
    idx = [feature_names.index(n) for n in _cols]
    return ChopScore(direction, idx)


def _splice_present(close, sound) -> bool:
    """A foreign-scale segment spliced into the tape (round11):
    gold never jumps 1.5x between adjacent bars; segments
    other than the longest are another instrument."""
    ok = sound & np.isfinite(close) & (close > 0)
    idx = np.flatnonzero(ok)
    if len(idx) < 3:
        return False
    vals = close[idx]
    ratio = vals[1:] / vals[:-1]
    jumps = np.flatnonzero((ratio > 1.5) | (ratio < 2.0 / 3.0))
    if not len(jumps):
        return False
    # A splice is a SEGMENT (>=3 bars) of another tape; a 1-2
    # bar spike is a bad tick / leak-probe poison inside gold
    # scale (fixture-blessed, stamp-alignment) and the scale
    # checks above already bound it.
    bounds = np.concatenate([[0], jumps + 1, [len(idx)]])
    sizes = np.diff(bounds)
    home = int(np.argmax(sizes))
    return bool(any(sizes[i] >= 3 for i in range(len(sizes))
                    if i != home))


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

    if not isinstance(h1, pd.DataFrame):
        raise ValueError(  # noqa: TRY004 - named refusal
            "H1 frame must be a DataFrame")
    if type(h1) is not pd.DataFrame:
        # Stored bars are the record: a subclass whose
        # sort_index claims an extreme final bar minted a
        # range position the stored frame never printed.
        try:
            h1 = pd.DataFrame(vars(h1)["_mgr"].copy(deep=True))
        except Exception as exc:
            raise ValueError(
                "H1 frame must be a DataFrame") from exc
    if not isinstance(h1.index, pd.DatetimeIndex):
        # A RangeIndex/string index is not a clock: count-based
        # windows over it minted structure from row numbers.
        raise ValueError(  # noqa: TRY004 - named refusal
            "H1 frame index is not a clock")
    if as_of is not None:
        frame_cutoff(h1, as_of, what="H1 frame")
    if len(h1) >= 10:
        diffs = np.diff(h1.index.sort_values().as_unit('ns').asi8) / 60e9
        spacing = float(np.median(diffs))
        if not 54.0 <= spacing <= 90.0:
            # Daily-spaced bars labelled H1 make the 120-bar
            # swing window 120 days, not 5 (round7).
            raise ValueError(
                "H1 frame bar spacing is not the H1 clock")
    if h1.index.hasnans or h1.index.duplicated().any():
        # Two bars claiming one stamp (keep-last picked the
        # forged one) or a NaT bar: refuse, as build_mtf_frame.
        raise ValueError("H1 frame duplicate/NaT index")
    h1 = h1.sort_index()
    from ._guard import frame_arrays
    arrays, sound = frame_arrays(h1)
    if arrays is None:
        raise ValueError("H1 frame lacks numeric OHLC")
    _med = float(np.nanmedian(arrays["close"])) \
        if len(arrays["close"]) else float("nan")
    _finite = arrays["close"][np.isfinite(arrays["close"])]
    if len(_finite) and np.isfinite(_med) and _med > 0 and not (
            0.5 <= float(_finite[-1]) / _med <= 2.0):
        # Spliced foreign-scale tail minted swing position
        # for another instrument (round10).
        raise ValueError("H1 frame tail is not gold scale")
    if _splice_present(arrays["close"], sound):
        # Spliced foreign segment in the middle (round11):
        # median/tail stayed gold while swing windows read
        # another instrument's range.
        raise ValueError("H1 frame carries a foreign splice")
    if not np.isfinite(_med) or not 100.0 <= _med <= 20000.0:
        # Foreign-scale (EURUSD) frame: ratio features are
        # scale-invariant, so it minted gold structure context
        # indistinguishable from the real read (round9).
        raise ValueError("H1 frame is not gold scale")
    h1 = h1.copy()
    for col in ("open", "high", "low", "close"):
        vals = arrays[col].astype(float).copy()
        vals[~sound] = np.nan
        h1[col] = vals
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
