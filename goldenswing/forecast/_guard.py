"""Degenerate-input seam for the forecast pipeline.

One rule everywhere: corrupt is ABSENT, never fabricated.
A bool is not a number (``True`` is not rank 1 / probability 1 /
label 1), a numeric string is not a measurement, a probability
outside [0, 1] is not a probability, and a geometrically
impossible bar (non-finite, non-positive, high < low, body
outside the range) mints no label, feature, or outcome.
Clean inputs pass through byte-identical.
"""
from __future__ import annotations

import math
import os
import stat
import tempfile
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np


def stored_int(value: Any) -> int | None:
    """The int a value STORES, never the one its hooks claim.

    ``int(evil)`` calls a lying ``__int__``/``__index__``: an
    int subclass storing 1 claimed n=168 and minted a gate
    pass over evidence that journals as 1.  Stored reads go
    through the base type; numpy scalars through their array
    storage.  Anything else is not a count."""
    if isinstance(value, (bool, np.bool_)):
        return None
    if isinstance(value, int):
        return int.__int__(value)
    if isinstance(value, np.integer):
        return int(np.asarray(value).item())
    return None


def class_label(value: Any) -> int | None:
    """The class label a fitted model STORES, as an int.

    sklearn keeps the label dtype it was fitted on: every
    classifier here trains on float labels (``label_array`` /
    ``to_numpy(dtype=float)``), so ``classes_`` is
    ``[0., 1.]`` / ``[0., 1., 2.]`` — and the exact-int read
    refused the system's OWN models, silently stating nothing
    (Platt apply all-NaN, trained probabilities
    "uncalibrated", learned ensemble members dropped).  A
    stored integral float is the same label; read it stored
    (``float.__float__`` / array storage), so a subclass
    storing 999 while claiming 1.0 reads as the 999 it stores
    (and fails every expected-class set) and one storing 1.0
    reads as 1.  Bool/str/Decimal/a non-integral float is
    not a class label."""
    v = stored_int(value)
    if v is not None:
        return v if abs(v) <= 10 ** 6 else None
    if isinstance(value, (bool, np.bool_)):
        return None
    if isinstance(value, float):
        f = float.__float__(value)
    elif isinstance(value, np.floating) \
            and type(value).__module__ == "numpy":
        f = float(np.asarray(value).item())
    else:
        return None
    if not math.isfinite(f) or f != int(f) or abs(f) > 10 ** 6:
        return None
    return int(f)


def class_labels(classes) -> list[int] | None:
    """A model's ``classes_`` normalized to stored int labels,
    or None when any entry is not a class label.  Callers
    index columns by the NORMALIZED list — ``list.index(1)``
    on the raw list runs each entry's ``__eq__`` hook."""
    snap = stored_list(classes)
    if snap is None:
        try:
            snap = list(classes)
        except TypeError:
            return None
    out = [class_label(c) for c in snap]
    if any(c is None for c in out):
        return None
    return out


def stored_str(value: Any) -> str | None:
    """The text a str subclass STORES as a plain str, else
    None.  Equality hooks claim "live"/"calibrated" over
    stored "blocked"/"uncalibrated"; the stored text is the
    statement of record."""
    if isinstance(value, str):
        return str.__str__(value)
    return None


def stored_dict(value: Any) -> dict | None:
    """Plain-dict snapshot of a dict's STORED items, else None.

    A dict subclass whose ``.get`` claims passing measurements
    over failing stored ones minted live verdicts the journal
    contradicts.  Keys normalize to plain stored text; a
    collision after normalization is ambiguous evidence and
    refuses (None) rather than picking a winner."""
    if not isinstance(value, dict):
        return None
    out: dict = {}
    for key, item in dict.items(value):
        plain = stored_str(key)
        norm = plain if plain is not None else key
        if norm in out:
            return None
        out[norm] = item
    return out


def stored_list(value: Any) -> list | None:
    """Plain-list snapshot of a list/tuple's STORED items.

    ``len``/iteration hooks claimed the predeclared 3-chunk
    partition over 5 stored chunks (and 2 iterated ones)."""
    if isinstance(value, list):
        return [list.__getitem__(value, i)
                for i in range(list.__len__(value))]
    if isinstance(value, tuple):
        return [tuple.__getitem__(value, i)
                for i in range(tuple.__len__(value))]
    return None


def fin(value: Any) -> float | None:
    """Finite float or None. Bool/str/None/non-finite = absent.

    Stored-value reads only (round6): ``float(evil)`` calls a
    lying ``__float__`` — a float subclass storing AUC 0.10
    claimed 0.99, an int subclass storing label 0 claimed 1,
    and a bare claim object with only ``__float__`` stated a
    measurement nothing stored.  Exact Decimal/Fraction are
    real stored numerics; their subclasses are not read."""
    if isinstance(value, (bool, np.bool_)) or value is None \
            or isinstance(value, (str, bytes, bytearray)):
        return None
    if isinstance(value, np.ndarray):
        if value.ndim > 0 or value.dtype.kind not in "fiu":
            # 0-d bool/string/complex array: float() coerced
            # np.array(True)->1.0 and np.array("0.9")->0.9.
            return None
        out = float(np.asarray(value).item())
    elif isinstance(value, float):
        out = float.__float__(value)
    elif isinstance(value, int):
        try:
            out = float(int.__int__(value))
        except OverflowError:
            return None
    elif isinstance(value, (np.floating, np.integer)):
        out = float(np.asarray(value).item())
    elif type(value) in (Decimal, Fraction):
        try:
            out = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
    else:
        return None
    return out if math.isfinite(out) else None


def unit(value: Any) -> float | None:
    """A probability/rate in [0, 1], else absent."""
    v = fin(value)
    return v if v is not None and 0.0 <= v <= 1.0 else None


def rank100(value: Any) -> float | None:
    """A percentile rank in [0, 100], else absent."""
    v = fin(value)
    return v if v is not None and 0.0 <= v <= 100.0 else None


def pos_int(value: Any) -> int | None:
    """Exact positive int (bool/float/str refused), else None.
    Stored value only: a lying ``__int__`` claims nothing."""
    v = stored_int(value)
    if v is None:
        return None
    return v if 0 < v <= 10 ** 9 else None


def count(value: Any) -> int | None:
    """Exact non-negative count. A float count (50.5 rows) or a
    bool is not a count; an integral float from JSON (50.0) is."""
    v = stored_int(value)
    if v is not None:
        return v if 0 <= v <= 10 ** 9 else None
    if isinstance(value, (bool, np.bool_)):
        return None
    v = fin(value)
    if v is None or v < 0 or v > 10 ** 9 or v != int(v):
        return None
    return int(v)


def label01(value: Any) -> int | None:
    """A binary label exactly 0/1 (bool refused), else absent."""
    if isinstance(value, (bool, np.bool_)):
        return None
    v = fin(value)
    if v is None or v not in (0.0, 1.0):
        return None
    return int(v)


def _numeric_array(values) -> np.ndarray:
    """Float array, corrupt elements absent (NaN). Bool/str/
    bytes elements are not measurements — np.asarray(dtype=
    float) coerced True->1.0 and "0.9"->0.9, fabricating
    probabilities and labels the scalar guard refuses.
    Scalars/None/overflow are absent (empty), never a crash."""
    if values is None or isinstance(
            values, (str, bytes, bytearray, dict)):
        return np.full(0, np.nan)
    snap = stored_list(values)
    if snap is not None:
        values = snap
    try:
        direct = np.asarray(values)
        if direct.dtype.kind in "fiu" and direct.ndim > 0:
            return direct.astype(float)
        raw = np.asarray(values, dtype=object)
    except (TypeError, ValueError):
        return np.full(0, np.nan)
    if raw.ndim == 0:
        return np.full(0, np.nan)
    flat = raw.ravel()
    out = np.full(flat.shape, np.nan)
    for i, v in enumerate(flat):
        fv = fin(v)
        if fv is not None:
            out[i] = fv
    return out.reshape(raw.shape)


def prob_array(values) -> np.ndarray:
    """Float array with non-probabilities (non-finite, outside
    [0, 1], bool/str/bytes) mapped to NaN — absent, never
    clipped or coerced into a claim."""
    arr = _numeric_array(values)
    bad = ~np.isfinite(arr) | (arr < 0.0) | (arr > 1.0)
    if bad.any():
        arr = arr.copy()
        arr[bad] = np.nan
    return arr


def label_array(values) -> np.ndarray:
    """Float array with non-{0,1} entries mapped to NaN."""
    arr = _numeric_array(values)
    bad = ~np.isfinite(arr) | ((arr != 0.0) & (arr != 1.0))
    if bad.any():
        arr = arr.copy()
        arr[bad] = np.nan
    return arr


def sound_bar_mask(open_, high, low, close) -> np.ndarray:
    """Geometrically possible bars: finite, positive,
    high >= low. Body-inside-range is NOT required: label and
    outcome geometry reads high/low/close, and resampled bars
    can carry an open outside the traded range after a gap.

    Bool/string elements are absent, never coerced
    (``np.asarray(dtype=float)`` read True->1.0 and
    "4000"->4000.0, minting sound bars from junk)."""
    cols = [_numeric_array(v) for v in (open_, high, low, close)]
    n = max((len(c) for c in cols), default=0)
    if any(c.ndim != 1 or len(c) != n for c in cols):
        return np.zeros(n, dtype=bool)
    o, h, lo, c = cols
    # Close outside [low, high] is geometrically impossible
    # (open may gap outside after resampling; close cannot) —
    # such a bar minted label wins/outcomes from corrupt data.
    return (np.isfinite(o) & np.isfinite(h) & np.isfinite(lo)
            & np.isfinite(c) & (o > 0) & (h > 0) & (lo > 0)
            & (c > 0) & (h >= lo) & (c >= lo) & (c <= h))


def frame_arrays(df, cols=("open", "high", "low", "close")):
    """(arrays dict, sound mask) or (None, None) when the frame
    cannot carry OHLC at all. Missing/non-numeric columns are
    absent data, not a crash in the order-adjacent path."""
    if df is None:
        return None, None
    try:
        if df.columns.duplicated().any():
            return None, None
        for c in cols:
            # Bool/str columns coerce to numbers under
            # dtype=float (True->1.0, "3738"->3738): a
            # fabricated bar. Only real numeric dtypes carry
            # OHLC.
            if df[c].dtype.kind not in "fiu":
                return None, None
    except Exception:  # noqa: BLE001 — absent, named by caller
        return None, None
    try:
        arrays = {c: np.asarray(df[c].to_numpy(), dtype=float)
                  for c in cols}
    except Exception:  # noqa: BLE001 — absent, named by caller
        return None, None
    n = len(df)
    if any(len(a) != n for a in arrays.values()):
        return None, None
    if all(c in arrays for c in ("open", "high", "low", "close")):
        mask = sound_bar_mask(arrays["open"], arrays["high"],
                              arrays["low"], arrays["close"])
    else:
        mask = np.ones(n, dtype=bool)
        for a in arrays.values():
            mask &= np.isfinite(a)
    return arrays, mask


def model_ok(obj, method: str = "predict_proba") -> bool:
    """A fitted model carries a callable prediction method; a
    junk string/dict in a bundle's model slot is not a model —
    validation that only checks truthiness waves it through to
    a crash (or a silent no-score) at scoring time."""
    return callable(getattr(obj, method, None))


def stamps_sane(trained_through, trained_at) -> str | None:
    """Reason string when bundle/artifact stamps are impossible,
    else None. Parseable is not sane: a trained_through in year
    2999 or after trained_at claims training on bars that did
    not exist when it trained; a trained_at in the future is a
    forged/corrupt clock. Naive stamps read as UTC (engine
    convention). One day of clock skew is tolerated."""
    import datetime as _dt

    import pandas as _pd

    parsed = {}
    for key, value in (("trained_through", trained_through),
                       ("trained_at", trained_at)):
        if isinstance(value, (bool, np.bool_, int, float,
                              np.integer, np.floating)):
            return f"{key} is not a timestamp"
        plain = stored_str(value)
        try:
            stamp = _pd.Timestamp(
                plain if plain is not None else value)
        except Exception:  # noqa: BLE001 — named by caller
            return f"{key} unparseable"
        if _pd.isna(stamp):
            return f"{key} missing/NaT"
        if stamp.tzinfo is None:
            stamp = stamp.tz_localize("UTC")
        parsed[key] = stamp
    floor = _pd.Timestamp("2000-01-01", tz="UTC")
    for key in ("trained_through", "trained_at"):
        if parsed[key] < floor:
            return f"{key} is implausibly ancient"
    now = _pd.Timestamp(_dt.datetime.now(_dt.timezone.utc))
    skew = _pd.Timedelta(days=1)
    if parsed["trained_at"] > now + skew:
        return "trained_at is in the future"
    if parsed["trained_through"] > parsed["trained_at"] + skew:
        return "trained_through after trained_at"
    return None


def proba_ok(proba, classes, expected_classes=(0, 1)) -> bool:
    """A predict_proba matrix is a distribution or it is absent:
    exact expected class set (no bool/duplicate/extra class),
    finite entries in [0, 1], every row summing to ~1. A row
    [0.99, 0.99] or a lone class-[1] column at 0.99 stated a
    probability no distribution ever made."""
    cls = class_labels(classes)
    if cls is None \
            or len(cls) != len(expected_classes) \
            or set(cls) != set(expected_classes):
        return False
    arr = np.asarray(proba)
    if arr.dtype.kind not in "fiu" or arr.ndim != 2 \
            or arr.shape[1] != len(cls) or arr.shape[0] == 0:
        return False
    vals = arr.astype(float)
    return bool(np.isfinite(vals).all()
                and (vals >= 0.0).all() and (vals <= 1.0).all()
                and np.allclose(vals.sum(axis=1), 1.0,
                                atol=0.01, rtol=0.0))


def check_output_path(path, *, refuse_parent_symlink=False):
    """Refuse an output path that writes through something else:
    a symlink (final component), a directory, or a non-regular
    file (FIFO/device — opening one blocks or writes to a
    device). Returns the Path; raises ValueError."""
    out = Path(path)
    if out.is_symlink() or out.is_dir():
        raise ValueError(f"output {out} is a symlink/directory")
    if refuse_parent_symlink and out.parent.is_symlink():
        raise ValueError(f"output {out} is under a symlinked directory")
    try:
        mode = out.lstat().st_mode
    except FileNotFoundError:
        return out
    if not stat.S_ISREG(mode):
        raise ValueError(f"output {out} is not a regular file")
    return out


def atomic_write(path, writer, *, refuse_parent_symlink=False):
    """Write via a fresh mkstemp temp in the same directory, then
    rename over the target. A predictable ``name.tmp`` temp was a
    write-through: a pre-planted symlink there redirected the
    dump onto its target before the rename. On failure the old
    target stays untouched."""
    out = check_output_path(
        path, refuse_parent_symlink=refuse_parent_symlink)
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(out.parent), prefix=out.name + ".", suffix=".tmp")
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        writer(tmp)
        os.replace(tmp, out)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return out


def atomic_write_text(path, text, *, refuse_parent_symlink=False):
    return atomic_write(
        path, lambda tmp: tmp.write_text(text, encoding="utf-8"),
        refuse_parent_symlink=refuse_parent_symlink)
