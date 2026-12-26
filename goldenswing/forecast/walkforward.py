"""Walk-forward training with purged, embargoed folds.

Time-series discipline:

- Expanding window: fold ``k`` tests on bars
  ``[start_k, start_k + step)`` and trains on bars before ``start_k``.
- PURGE / EMBARGO: a training row ``t`` is admitted only if its whole
  label window lies before the test block: ``t + horizon < start_k``.
  A row whose 72-bar outcome window overlaps the test block would leak
  test-period price action into training — it is dropped, always.
- Test rows are admitted only when their label is known (full window
  inside the data).
- Models are retrained from scratch at every fold boundary.  No random
  shuffling anywhere: order is time, always.

Models (per direction, up and down trained separately):

1. ``gbm`` — sklearn HistGradientBoosting (handles NaN natively).
2. ``logreg`` — median-imputed, standardised, class-weighted logistic
   regression (the calibrated linear baseline).
3. ``extratrees`` — ExtraTrees ensemble (bagged trees, different bias
   from boosting).

The ensemble probability is the simple mean of the three.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ._guard import (
    _numeric_array,
    class_labels,
    count,
    descriptor_claim,
    label01,
    label_array,
    pos_int,
    prob_array,
    restore_modules,
    snapshot_modules,
    stored_int,
    stored_list,
)
from .calibration import _direction_value
from .governance import (
    _compact15,
    _credential_key,
    _forged15,
    _nested_dissent,
    _variants15,
)
from .labels import (
    _auth_stem16,
    _dissent16,
    _nested_dissent16,
    _secret_label16,
)

INITIAL_TRAIN = 5000   # bars before the first test block
STEP = 500             # test block size / retrain cadence

MODEL_NAMES = ("gbm", "logreg", "extratrees")


def _check_seed(seed) -> int:
    v = stored_int(seed)
    if v is None or not 0 <= v < 2 ** 32:
        raise ValueError(
            "seed must be an int in [0, 2**32)")
    return v


def make_models(seed: int = 0) -> dict:
    """Fresh model instances (one set per direction per fold)."""
    seed = _check_seed(seed)
    from sklearn.ensemble import ExtraTreesClassifier, HistGradientBoostingClassifier
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    gbm = HistGradientBoostingClassifier(
        max_iter=300, learning_rate=0.06, max_leaf_nodes=31,
        min_samples_leaf=40, l2_regularization=1.0, random_state=seed)
    logreg = Pipeline([
        ("impute", SimpleImputer(strategy="median")),
        ("scale", StandardScaler()),
        ("clf", LogisticRegression(max_iter=1000, class_weight="balanced",
                                   random_state=seed)),
    ])
    extratrees = Pipeline([
        ("impute", SimpleImputer(strategy="median")),
        ("clf", ExtraTreesClassifier(
            n_estimators=300, min_samples_leaf=5, class_weight="balanced",
            n_jobs=-1, random_state=seed)),
    ])
    return {"gbm": gbm, "logreg": logreg, "extratrees": extratrees}


@dataclass
class Fold:
    k: int
    train_idx: np.ndarray    # purged training rows (positions)
    test_idx: np.ndarray     # test rows (positions, labels known)


def make_folds(n: int, label_known: np.ndarray, horizon: int,
               initial_train: int = INITIAL_TRAIN,
               step: int = STEP) -> list[Fold]:
    """Expanding-window folds with the embargo purge applied.

    Degenerate geometry is refused loudly: a negative horizon
    put TEST rows inside the training set (the purge inverted
    into a leak), a non-positive step never terminated, and a
    label mask that does not align with ``n`` purged the wrong
    rows. None of those is a fold design."""
    h, st = pos_int(horizon), pos_int(step)
    if h is None or st is None:
        raise ValueError(
            f"make_folds: horizon/step must be positive ints, "
            f"got horizon={horizon!r} step={step!r}")
    n = count(n)
    if n is None:
        raise ValueError("make_folds: n must be a count")
    initial_train = count(initial_train)
    if initial_train is None:
        raise ValueError(
            "make_folds: initial_train must be a count")
    if initial_train <= h:
        # The first test block would have no purged training
        # rows (train is t < start - horizon): it was silently
        # skipped and absorbed into later training, renumbering
        # folds as if OOS coverage started where asked (bt6b).
        raise ValueError(
            f"make_folds: initial_train={initial_train} does "
            f"not cover the purge horizon={h} — the "
            "first test block would have no training rows")
    # Stored mask only (round7): evil-int elements claimed
    # known over stored unknown, masked cells read hidden
    # True, and a bare __array__ claim fabricated a mask.
    # astype(bool) read NaN and 2 as "known" — only a real
    # bool mask (or exact stored 0/1) is a known-label mask.
    def _known_from_items(items):
        out = []
        for v in items:
            if isinstance(v, (bool, np.bool_)):
                out.append(bool(v))
                continue
            lab = label01(v)
            if lab is None:
                raise ValueError(
                    "make_folds: label_known must be bool or "
                    "exact 0/1 — NaN/other values are "
                    "unknown, not known")
            out.append(bool(lab))
        return np.asarray(out, dtype=bool)

    # Generator mask materializes once (round12); a set
    # states no bar order and stays refused below.
    if not isinstance(label_known, (list, tuple, set, frozenset,
                                    str, bytes, dict)) \
            and not isinstance(label_known, np.ndarray) \
            and type(label_known) is not pd.Series \
            and label_known is not None:
        import sys as _sys
        _snap = snapshot_modules([
            name for name in _sys.modules
            if name.startswith("goldenswing.forecast")])
        try:
            label_known = list(label_known)
        except TypeError:
            raise ValueError(
                "make_folds: label_known is not a stored "
                "bool/0-1 mask") from None
        finally:
            restore_modules(_snap)
    snap = stored_list(label_known)
    if snap is not None:
        known = _known_from_items(snap)
    elif isinstance(label_known, np.ma.MaskedArray):
        raise ValueError(
            "make_folds: label_known masked cells are "
            "unknown, not known")
    elif isinstance(label_known, np.ndarray):
        direct = np.asarray(label_known)
        if direct.dtype == bool and direct.ndim == 1:
            known = direct.copy()
        elif direct.ndim == 1:
            known = _known_from_items(
                list(np.asarray(label_known, dtype=object)))
        else:
            raise ValueError(
                "make_folds: label_known is not a 1-D mask")
    elif type(label_known) is pd.Series:
        # Stamped mask chronology (round14): a reversed or
        # duplicated stamp index read positionally applied
        # known/unknown to the wrong bars.
        if not label_known.index.is_monotonic_increasing \
                or not label_known.index.is_unique:
            raise ValueError(
                "make_folds: label_known stamps are not a "
                "chronology")
        if label_known.dtype == bool:
            known = label_known.to_numpy(dtype=bool)
        else:
            known = _known_from_items(list(label_known))
    else:
        raise ValueError(
            "make_folds: label_known is not a stored "
            "bool/0-1 mask")
    if known.shape != (n,):
        raise ValueError(
            f"make_folds: label_known shape {known.shape} does "
            f"not align with n={n}")
    folds: list[Fold] = []
    start = initial_train
    k = 0
    while start < n:
        test = np.arange(start, min(start + st, n))
        test = test[known[test]]
        train = np.arange(0, max(0, start - h))
        train = train[known[train]]
        if len(test) and len(train):
            folds.append(Fold(k=k, train_idx=train, test_idx=test))
            k += 1
        start += st
    return folds


@dataclass
class WalkForwardResult:
    """Out-of-fold probabilities, one row per predicted bar."""
    probs: pd.DataFrame      # index = bar position; columns:
                             # {model}_{up,dn}, ens_up, ens_dn
    folds: list[Fold] = field(default_factory=list)

    @property
    def index(self) -> pd.Index:
        return self.probs.index


def run_walk_forward(X: pd.DataFrame, labels: pd.DataFrame,
                     horizon: int, initial_train: int = INITIAL_TRAIN,
                     step: int = STEP, seed: int = 0) -> WalkForwardResult:
    """Train per fold / per direction / per model; collect OOF probs.

    ``labels`` columns ``y_up`` / ``y_dn`` are float 0/1/NaN aligned
    positionally with ``X``.
    """
    _check_seed(seed)
    # Frozen geometry (round13): a callback rebinding the
    # module constants/defaults shrank the purge/train
    # window every later run inherited.
    if globals().get("INITIAL_TRAIN") != 5000 \
            or globals().get("STEP") != 500 \
            or globals().get("MODEL_NAMES") != (
                "gbm", "logreg", "extratrees") \
            or run_walk_forward.__defaults__ != (5000, 500, 0) \
            or make_folds.__defaults__ != (5000, 500) \
            or make_models.__defaults__ != (0,):
        raise ValueError(
            "run_walk_forward: fold geometry is not the "
            "predeclared contract")
    if type(X) is not pd.DataFrame \
            or type(labels) is not pd.DataFrame:
        # Exact frames only (round7): a subclass whose
        # index/columns flip between the chronology check
        # and to_numpy trains on a different frame.
        raise ValueError(
            "run_walk_forward: X/labels must be DataFrames")
    if X.columns.duplicated().any() \
            or labels.columns.duplicated().any():
        raise ValueError("run_walk_forward: duplicate columns")
    # Producer feature names are lowercase identifiers
    # (round9): a secret/respelled column is not a feature
    # the walk-forward measured.
    import re as _re
    if any(type(c) is not str
           or not _re.fullmatch(r"[a-z][a-z0-9_]*", c)
           for c in X.columns):
        raise ValueError(
            "run_walk_forward: feature columns are not "
            "producer identifiers")
    # Affix/currency/plural twins (round12): displacement
    # beside usd_displacement / displacement2 is one feature
    # stated twice. Honest names survive.
    _cols = set(X.columns)
    for _c in X.columns:
        if any(_t in _cols for _t in (
                "usd_" + _c, _c + "_usd", _c + "2", _c + "s",
                "xau_" + _c, "gold_" + _c)):
            raise ValueError(
                "run_walk_forward: feature twin columns")
    for _frame in (X, labels):
        _attrs = getattr(_frame, "attrs", None)
        if _attrs and (_nested_dissent(_attrs, set())
                       or _direction_value(_attrs)
                       or _nested_dissent16(_attrs, {
                           "down", "fail", "blocked",
                           "future", "bias", "label",
                           "target", "outcome"})):
            raise ValueError(
                "run_walk_forward: frame attrs state dissent")
    for _c in X.columns:
        if _forged15(_c) or _credential_key(_c) \
                or _auth_stem16(_c) or _secret_label16(_c) \
                or _dissent16(_c, {
                    "down", "fail", "blocked", "future",
                    "bias", "label", "target", "outcome"}) \
                or _compact15(_c) in ("pass", "pwd") \
                or any(_compact15(v) in (
                    "down", "fail", "blocked", "future",
                    "label", "target", "outcome", "bias")
                    for v in _variants15(_c)):
            raise ValueError(
                "run_walk_forward: feature columns state "
                "dissent/forged authority")
    # Leak dress (round14): a future/label/target feature
    # trains on the outcome it claims to predict, and a
    # label frame carrying a second outcome statement
    # (y_down / bias) is not the producer's label frame.
    if any(set(_c.split("_")) & {
            "future", "label", "target", "outcome", "next"}
            or _c in ("y_up", "y_dn", "y") for _c in X.columns):
        raise ValueError(
            "run_walk_forward: feature columns state the "
            "outcome")
    if set(labels.columns) != {"y_up", "y_dn"}:
        raise ValueError("run_walk_forward: labels need y_up/y_dn")
    if X.shape[1] == 0 or len(X) == 0:
        raise ValueError("run_walk_forward: X has no rows/features")
    for col in X.columns:
        dtype = X[col].dtype
        if dtype == bool or pd.api.types.is_complex_dtype(dtype) \
                or not pd.api.types.is_numeric_dtype(dtype):
            raise ValueError(
                f"run_walk_forward: feature {col!r} dtype "
                f"{dtype} is not plain numeric")
    n = len(X)
    if len(labels) != n:
        raise ValueError(
            f"run_walk_forward: labels ({len(labels)}) do not "
            f"align with X ({n})")
    # Positional alignment is the contract, so the indexes must
    # agree: a shifted/reversed index is misaligned labels, and
    # an unsorted or duplicated time index puts future rows in
    # the training block.
    if not X.index.equals(labels.index):
        raise ValueError(
            "run_walk_forward: X/labels index mismatch — "
            "positional alignment cannot be trusted")
    # The index IS the chronology claim, whatever its dtype: a
    # reversed/shuffled integer index trains on the future just
    # as surely as a reversed time index, and a string/object
    # index states no verifiable order at all (bt5b).  Only a
    # strictly increasing datetime or finite numeric index is
    # a time order this engine will trust.
    idx = X.index
    if isinstance(idx, pd.DatetimeIndex):
        if idx.hasnans or not idx.is_monotonic_increasing \
                or idx.has_duplicates:
            raise ValueError(
                "run_walk_forward: time index must be strictly "
                "increasing (unsorted/duplicated bars leak)")
        if len(idx) > 2:
            # Dense-copy/future tape (round9): horizons are
            # H1-bar counts; a minute tape's purge window
            # is minutes wearing an H1 embargo.
            _gaps = np.diff(idx.as_unit('ns').asi8) / 1e9
            _median = float(np.median(_gaps))
            if _median < 3300.0 or _median > 4 * 3600.0 \
                    or float(np.mean(_gaps < 3300.0)) > 0.02:
                raise ValueError(
                    "run_walk_forward: time index is not an "
                    "H1 tape")
            _last = idx[-1]
            _aware = _last if _last.tzinfo is not None \
                else _last.tz_localize("UTC")
            if _aware > pd.Timestamp.now(tz="UTC") \
                    + pd.Timedelta(days=1):
                raise ValueError(
                    "run_walk_forward: future-stamped bars")
    elif pd.api.types.is_numeric_dtype(idx.dtype) \
            and not pd.api.types.is_bool_dtype(idx.dtype) \
            and not pd.api.types.is_complex_dtype(idx.dtype):
        vals = idx.to_numpy(dtype=float)
        if not np.all(np.isfinite(vals)) \
                or (len(vals) > 1 and not np.all(np.diff(vals) > 0)):
            raise ValueError(
                "run_walk_forward: numeric index must be finite "
                "and strictly increasing (reversed/shuffled rows "
                "train on the future)")
    else:
        raise ValueError(
            f"run_walk_forward: index dtype {idx.dtype} states "
            "no verifiable chronology — datetime or strictly "
            "increasing numeric index required")
    # Non-{0,1} labels are unknown, never a third class the
    # proba column then misreads.
    y = {"up": label_array(labels["y_up"].to_numpy()),
         "dn": label_array(labels["y_dn"].to_numpy())}
    # Both barrier races won is impossible: such a row's label
    # is unknown, never training/test evidence for both sides.
    label_known = ~np.isnan(y["up"]) & ~np.isnan(y["dn"]) \
        & ~((y["up"] == 1.0) & (y["dn"] == 1.0))
    folds = make_folds(n, label_known, horizon, initial_train, step)

    cols = [f"{m}_{d}" for m in MODEL_NAMES for d in ("up", "dn")] \
        + ["ens_up", "ens_dn"]
    out = pd.DataFrame(np.nan, index=pd.RangeIndex(n), columns=cols)

    Xv = X.to_numpy(dtype=float, copy=True)
    if (np.abs(Xv[np.isfinite(Xv)]) > 1e12).any():
        raise ValueError(
            "run_walk_forward: feature magnitudes are not "
            "measurements")
    # Inf features poison scaler/imputer statistics for the whole
    # fold; corrupt = absent (NaN), which every model handles.
    Xv = np.where(np.isfinite(Xv), Xv, np.nan)
    for fold in folds:
        tr, te = fold.train_idx, fold.test_idx
        for dname in ("up", "dn"):
            ytr = y[dname][tr]
            if len(np.unique(ytr)) < 2:
                continue
            preds = []
            for mname, model in make_models(seed).items():
                def _class_desc(name, _model=model):
                    for klass in type(_model).__mro__:
                        if name in klass.__dict__:
                            attr = klass.__dict__[name]
                            if not hasattr(
                                    type(attr), "__get__") or \
                                    isinstance(attr, (
                                        type(lambda: None),
                                        classmethod,
                                        staticmethod)):
                                return False
                            fget = getattr(attr, "fget", None)
                            if fget is not None and getattr(
                                    fget, "__module__",
                                    "").split(".")[0] \
                                    == "sklearn":
                                return False
                            return type(attr).__module__.split(
                                ".")[0] != "sklearn"
                    return False
                if descriptor_claim(
                            model, "predict_proba") \
                        or _class_desc("classes_") \
                        or _class_desc("predict_proba") \
                        or _class_desc("fit"):
                    continue
                # Int labels (ytr is label_array {0, 1} on
                # known rows): float classes_ [0., 1.] was
                # refused by the exact-int class guards.
                # Callback dress (round13): fit/predict is
                # external code; rebinding MODEL_NAMES, the
                # gate vocabulary or defaults during it must
                # not change the ensemble stated after it.
                import sys as _sys
                _snap = snapshot_modules([
                    name for name in _sys.modules
                    if name.startswith("goldenswing.forecast")])
                try:
                    model.fit(Xv[tr], ytr.astype(int)
                              if np.isfinite(ytr).all() else ytr)
                    # Stored elements only (round7):
                    # evil/masked proba rows are absent, not
                    # distributions.
                    proba = _numeric_array(
                        model.predict_proba(Xv[te]))
                finally:
                    restore_modules(_snap)
                classes = class_labels(
                    getattr(model, "classes_", [0, 1]))
                if classes is None or proba.ndim != 2 \
                        or 1 not in classes:
                    continue
                p = prob_array(proba[:, classes.index(1)])
                if len(p) != len(te):
                    continue
                out.loc[te, f"{mname}_{dname}"] = p
                preds.append(p)
            if len(preds) == len(MODEL_NAMES):
                # The ensemble is the mean of ALL THREE models;
                # a subset mean wearing the ensemble name is a
                # different (unmeasured) estimator.
                out.loc[te, f"ens_{dname}"] = np.mean(preds, axis=0)
    probs = out.dropna(subset=["ens_up", "ens_dn"])
    return WalkForwardResult(probs=probs, folds=folds)
