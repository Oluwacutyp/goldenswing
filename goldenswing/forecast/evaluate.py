"""Forecaster evaluation: discrimination, alert quality, calibration.

Everything is computed on the out-of-fold rows only — the same rows for
every model, the ensemble, and the detector-score baseline, so the
comparison is apples-to-apples.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ._guard import (
    label_array,
    metric_norm,
    pos_int,
    prob_array,
    restore_modules,
    snapshot_modules,
    stored_str,
    tz_ok,
)
from ._guard import unit as _unit
from .calibration import _direction_key, _direction_value
from .governance import (
    _compact15,
    _credential_key,
    _forged15,
    _honest_key,
    _key_matches,
    _nested_dissent,
    _stored_seq15,
    _variants15,
)
from .labels import (
    _auth_stem16,
    _compact16,
    _dissent16,
    _nested_dissent16,
    _plains16,
    _secret_label16,
    _whole_identities16,
)

#: scikit-learn is an optional dependency of this evaluation-only
#: module: it is imported inside the functions that need it, so
#: importing ``evaluate`` (and ``horizons``, which imports it)
#: never kills a host without sklearn.  A call without sklearn
#: raises ImportError at the call, with the missing module named.

THRESHOLDS = (0.5, 0.6, 0.7)


def _numeric_label(label):
    """Exact numeric identity of an index label, else None."""
    from decimal import Decimal as _Dec
    from fractions import Fraction as _Frac
    if isinstance(label, (bool, np.bool_)):
        return _Frac(int(label))
    if isinstance(label, (int, np.integer)):
        return _Frac(int(label))
    if isinstance(label, (float, np.floating)):
        value = float(label)
        return _Frac(value) if np.isfinite(value) else None
    if type(label) in (_Dec, _Frac):
        try:
            return _Frac(label)
        except Exception:  # noqa: BLE001 — non-finite dress
            return None
    plain = stored_str(label)
    if plain is not None:
        for text in [plain.strip()] + sorted(
                _variants15(plain)) + sorted(
                _plains16(plain)):
            try:
                return _Frac(_Dec(text.strip())) \
                    if text.strip() else None
            except Exception:  # noqa: BLE001,S112 — not numeric
                continue
    return None


def _index_instants_unique(index) -> bool:
    """No bar stated twice under respelled labels (round9):
    a Timestamp row beside its string spelling is one bar
    counted twice in every denominator.  Non-temporal
    labels keep exact-duplicate semantics."""
    seen = set()
    for label in index:
        temporal = isinstance(label, (str, pd.Timestamp)) \
            or type(label).__name__ in (
                "datetime", "date", "datetime64")
        stamp = None
        if temporal and not tz_ok(getattr(label, "tzinfo", None)):
            # Evil tzinfo label (round13): one instant to
            # the duplicate check, another to the read.
            return False
        if temporal:
            plain = stored_str(label)
            candidates = [plain] if plain is not None else [label]
            if plain is not None:
                candidates += sorted(_plains16(plain))
            stamp = None
            for cand in candidates:
                try:
                    got = pd.Timestamp(cand)
                except Exception:  # noqa: BLE001,S112 — non-temporal
                    continue
                if got is not None and not pd.isna(got):
                    # A birth plain stating an instant is
                    # that bar; prefer a sane instant over
                    # a dressed far-future parse.
                    try:
                        aware0 = got if got.tzinfo is not None \
                            else got.tz_localize("UTC")
                        int(aware0.tz_convert("UTC").value)
                    except Exception:  # noqa: BLE001
                        return False
                    stamp = got
                    break
        if stamp is not None and not pd.isna(stamp):
            aware = stamp if stamp.tzinfo is not None \
                else stamp.tz_localize("UTC")
            try:
                key = ("instant",
                       int(aware.tz_convert("UTC").value))
            except Exception:  # noqa: BLE001 — overflow dress
                return False
        elif _numeric_label(label) is not None:
            # Numeric twin dress (round14): "1" beside 1
            # (or True / np.int64(1)) is one bar counted
            # twice in every denominator.
            key = ("number", _numeric_label(label))
        else:
            try:
                shown = repr(label)
            except Exception:  # noqa: BLE001 — forged label
                # A raising __repr__ crashed the table
                # instead of stating no bars (round10).
                return False
            key = ("label", type(label).__name__, shown)
        if key in seen:
            return False
        seen.add(key)
    return True


def _columns_unique(columns) -> bool:
    """No column stated twice under a respelling (round9):
    ``ENS_UP`` beside ``ens_up`` is a second statement of
    the ensemble probability the read never took."""
    cols = list(columns)
    if any(type(c) is not str for c in cols):
        return False
    norms = [metric_norm(c) for c in cols]
    if len(set(norms)) != len(norms):
        return False
    for i, col in enumerate(cols):
        for variant in _variants15(col):
            if _compact15(variant) in (
                    norms[:i] + norms[i + 1:]):
                return False
    if any(_whole_identities16(c) & {_compact16(o)}
           for i, c in enumerate(cols)
           for o in cols[:i] + cols[i + 1:]):
        return False
    return not any(
        _key_matches(c, {metric_norm(o)})
        for i, c in enumerate(cols)
        for o in cols[:i] + cols[i + 1:])


def _frames_ok(probs, labels) -> bool:
    # A duplicated index double-counts one bar (reindex
    # expands its label onto every alias row).  Exact frames
    # only (round9): a subclass whose index/columns flip
    # between the shape check and the read is a claim.
    if type(probs) is not pd.DataFrame \
            or type(labels) is not pd.DataFrame \
            or not _columns_unique(probs.columns) \
            or not _columns_unique(labels.columns) \
            or not _index_instants_unique(probs.index) \
            or not _index_instants_unique(labels.index):
        return False
    for frame in (probs, labels):
        attrs = getattr(frame, "attrs", None)
        if attrs and (_nested_dissent(attrs, set())
                      or _direction_value(attrs)
                      or _nested_dissent16(attrs, {
                          "down", "fail", "blocked",
                          "future", "bias", "label",
                          "target", "outcome"})):
            return False
    # A synonym of a column the table reads (``ens_down``
    # for ``ens_dn``, ``y_down`` for ``y_dn``) is a second
    # statement in dress the read never takes (round10):
    # the direction silently vanished from the table.
    # Plain-phrase dissent column beside the exact reads
    # (round12): "going down" / "short side" / "at odds"
    # stated the opposite direction the table dropped.
    # Honest columns survive.
    for _c in list(probs.columns) + list(labels.columns):
        if type(_c) is str and "".join(
                ch for ch in _c.lower() if ch.isalnum()) in (
                "goingdown", "goingup", "shortside", "longside",
                "atodds", "innameonly"):
            return False
    read_probs = {f"{m}_{d}" for m in
                  ("gbm", "logreg", "extratrees", "ens")
                  for d in ("up", "dn")}
    for column in probs.columns:
        if column not in read_probs and _key_matches(
                column, {metric_norm(k) for k in read_probs}):
            return False
    for column in labels.columns:
        if column not in ("y_up", "y_dn") and _key_matches(
                column, {metric_norm(k)
                         for k in ("y_up", "y_dn")}):
            return False
    # Direction/future/label dress beside the exact reads
    # (round14): bias / encoded-down / usd_ens_up /
    # future_ret / y_up in the probs frame is a second
    # statement (or the label itself) the table dropped.
    # Honest session/pin/token/margin names survive.
    for columns, known in ((probs.columns, read_probs),
                           (labels.columns, ("y_up", "y_dn"))):
        for column in columns:
            if column in known or _honest_key(column):
                continue
            norm = metric_norm(column) or ""
            if _direction_key(column) or _forged15(column) \
                    or _credential_key(column) \
                    or _auth_stem16(column) \
                    or _secret_label16(column) \
                    or _dissent16(column, {
                        "down", "fail", "blocked", "future",
                        "bias", "label", "target",
                        "outcome"}) \
                    or _compact15(column) in ("pass", "pwd") \
                    or any(
                        word in norm for word in (
                            "future", "label", "target",
                            "outcome")):
                return False
            for variant in _variants15(column):
                vnorm = _compact15(variant)
                if vnorm in (
                        "down", "up", "dn", "bias", "fail",
                        "blocked", "future", "label",
                        "target", "outcome") or any(
                        word in vnorm for word in (
                            "future", "label", "target",
                            "outcome")) or _key_matches(
                        variant,
                        {metric_norm(k) for k in known}):
                    return False
    return True


def auc_table(probs: pd.DataFrame, labels: pd.DataFrame,
              det_signed: pd.Series) -> pd.DataFrame:
    """AUC per model / ensemble / detector-score baseline, per
    direction.  ``det_signed`` is the detector's signed score series
    (score x direction) aligned positionally with ``probs``."""
    from sklearn.metrics import roc_auc_score

    if not _frames_ok(probs, labels):
        return pd.DataFrame()
    det_name = getattr(det_signed, "name", None)
    det_attrs = getattr(det_signed, "attrs", None)
    if (type(det_name) is str and (
            _auth_stem16(det_name)
            or _secret_label16(det_name)
            or _dissent16(det_name, {
                "down", "fail", "blocked", "future",
                "bias", "label", "target", "outcome"}))) \
            or (det_attrs and _nested_dissent16(
                det_attrs, {
                    "down", "fail", "blocked", "future",
                    "bias", "label", "target", "outcome"})):
        return pd.DataFrame()
    rows = []
    idx = probs.index
    # Both barrier races won on one bar is geometrically
    # impossible (mutually exclusive labels): the row is
    # absent from BOTH directions, never an AUC point.
    both_won = np.zeros(len(idx), dtype=bool)
    if {"y_up", "y_dn"} <= set(labels.columns):
        yu = label_array(labels["y_up"].reindex(idx))
        yd = label_array(labels["y_dn"].reindex(idx))
        both_won = (yu == 1.0) & (yd == 1.0)
    for dname, ycol in (("up", "y_up"), ("dn", "y_dn")):
        if ycol not in labels.columns:
            continue
        y = label_array(labels[ycol].reindex(idx))
        y = np.where(both_won, np.nan, y)
        # Bool/string detector scores coerced under to_numeric
        # (True->1, "0.9"->0.9): absent, never a fabricated AUC.
        if type(det_signed) is not pd.Series \
                or det_signed.dtype.kind not in "fiu" \
                or not _index_instants_unique(det_signed.index):
            det_pred = np.full(len(idx), np.nan)
        else:
            det_pred = det_signed.reindex(idx) \
                .to_numpy(dtype=float)
        det_pred = np.where(np.isfinite(det_pred), det_pred, np.nan)
        det_pred = np.clip(det_pred, 0.0, None) if dname == "up" \
            else np.clip(-det_pred, 0.0, None)
        preds = {m: prob_array(probs[f"{m}_{dname}"])
                 for m in ("gbm", "logreg", "extratrees")
                 if f"{m}_{dname}" in probs.columns}
        if f"ens_{dname}" in probs.columns:
            preds["ensemble"] = prob_array(probs[f"ens_{dname}"])
        preds["detector_score"] = det_pred
        for name, p in preds.items():
            ok = np.isfinite(p) & np.isfinite(y)
            auc = roc_auc_score(y[ok], p[ok]) if len(np.unique(y[ok])) > 1 \
                else float("nan")
            rows.append({"direction": dname, "model": name,
                         "auc": float(auc), "n": int(ok.sum())})
    return pd.DataFrame(rows)


def alert_quality(probs: pd.DataFrame, labels: pd.DataFrame,
                  column: str, ycol: str,
                  thresholds: tuple[float, ...] = THRESHOLDS
                  ) -> pd.DataFrame:
    """Precision / recall / alert count at probability thresholds."""
    from sklearn.metrics import precision_score, recall_score

    # Exact stored column names: a str subclass whose
    # equality claims membership read a column that is not
    # there (or a different one than stored).
    column, ycol = stored_str(column), stored_str(ycol)
    try:
        # Only a model probability column graded against a
        # label column (round14): session_high dressed as
        # a probability stated alert quality no model made.
        cols_ok = column in {
            f"{m}_{d}" for m in
            ("gbm", "logreg", "extratrees", "ens")
            for d in ("up", "dn")} \
            and ycol in ("y_up", "y_dn") \
            and column in probs.columns \
            and ycol in labels.columns
    except Exception:  # noqa: BLE001 — unhashable junk column
        cols_ok = False
    snap = _stored_seq15(thresholds)
    if snap is None and isinstance(thresholds, (set, frozenset)):
        snap = sorted(thresholds, key=repr)
    elif snap is None and not isinstance(
            thresholds, (str, bytes, dict)):
        # A generator states its thresholds by yielding
        # them; one that raises mid-statement (or a dict
        # whose keys pose as thresholds) states nothing —
        # never a crash, never truncated dissent (round10).
        # KeyboardInterrupt still propagates.
        import sys as _sys
        _snap = snapshot_modules([
            name for name in _sys.modules
            if name.startswith("goldenswing.forecast")])
        try:
            snap = list(thresholds)
        except Exception:  # noqa: BLE001 — absent statement
            snap = None
        finally:
            restore_modules(_snap)
    if not _frames_ok(probs, labels) or not cols_ok \
            or snap is None \
            or globals().get("THRESHOLDS") != (0.5, 0.6, 0.7):
        # A rebound threshold table (round13 callback dress)
        # is not the predeclared alert line.
        return pd.DataFrame()
    thresholds = snap
    idx = probs.index
    y = label_array(labels[ycol].reindex(idx))
    p = prob_array(probs[column])
    ok = np.isfinite(y) & np.isfinite(p)
    y, p = y[ok], p[ok]
    rows = []
    seen_th: set[float] = set()
    for th in thresholds:
        th_v = _unit(th)
        if th_v is None or th_v <= 0.0 or th_v in seen_th:
            # Threshold 0 fires on every bar: an alert rate
            # manufactured from the threshold, not the model.
            continue
        seen_th.add(th_v)
        th = th_v
        fired = p >= th
        rows.append({
            "threshold": th, "alerts": int(fired.sum()),
            "alert_rate_pct": float(100.0 * fired.mean())
            if len(fired) else float("nan"),
            "precision": float(precision_score(y, fired, zero_division=0)),
            "recall": float(recall_score(y, fired, zero_division=0)),
            "base_rate": float(y.mean()) if len(y)
            else float("nan"),
        })
    return pd.DataFrame(rows)


def calibration(probs: pd.DataFrame, labels: pd.DataFrame,
                column: str, ycol: str, bins: int = 10) -> pd.DataFrame:
    """Reliability by predicted-probability decile: mean predicted vs
    empirical event rate per bin."""
    # Exact stored column names: a str subclass whose
    # equality claims membership read a column that is not
    # there (or a different one than stored).
    column, ycol = stored_str(column), stored_str(ycol)
    try:
        # Only a model probability column graded against a
        # label column (round14): session_high dressed as
        # a probability stated alert quality no model made.
        cols_ok = column in {
            f"{m}_{d}" for m in
            ("gbm", "logreg", "extratrees", "ens")
            for d in ("up", "dn")} \
            and ycol in ("y_up", "y_dn") \
            and column in probs.columns \
            and ycol in labels.columns
    except Exception:  # noqa: BLE001 — unhashable junk column
        cols_ok = False
    if pos_int(bins) is None or bins > 100 \
            or not _frames_ok(probs, labels) or not cols_ok:
        return pd.DataFrame()
    idx = probs.index
    d = pd.DataFrame({"p": prob_array(probs[column]),
                      "y": label_array(labels[ycol].reindex(idx))})
    d = d.dropna()
    if d.empty:
        return pd.DataFrame()
    try:
        d["bin"] = pd.qcut(d["p"], bins, duplicates="drop")
    except ValueError:
        d["bin"] = pd.cut(d["p"], bins)
    g = d.groupby("bin", observed=True).agg(
        n=("y", "size"), mean_pred=("p", "mean"), empirical=("y", "mean"))
    return g.reset_index(drop=True)
