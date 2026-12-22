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

_STR_ONLY = frozenset((str,))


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
    # Stored containers only (round7): a flipping iterable /
    # __array__ claim / masked array stated classes nothing
    # stored.  sklearn's classes_ is an ndarray; plain
    # list/tuple are the journaled shapes.
    if isinstance(classes, np.ma.MaskedArray):
        return None
    snap = stored_list(classes)
    if snap is None and isinstance(classes, np.ndarray):
        if classes.ndim != 1:
            return None
        snap = list(np.asarray(classes, dtype=object))
    if snap is None:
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
    if type(value) is str:
        return value
    if isinstance(value, str):
        return str.__str__(value)
    return None


def stored_dict(value: Any) -> dict | None:
    """Plain-dict snapshot of a dict's STORED items, else None.

    A dict subclass whose ``.get`` claims passing measurements
    over failing stored ones minted live verdicts the journal
    contradicts.  Keys normalize to plain stored text; a
    collision after normalization is ambiguous evidence and
    refuses (None) rather than picking a winner.

    Foreign keys refuse the whole snapshot (round8): a custom
    key object hashing as ``auc_up`` while never equalling it
    sat beside the stated measurement as a second, failing
    statement no respelling check read (its ``metric_norm``
    is None), and inserting it ran its lying hash/eq.  Tuple/
    bytes/frozenset keys are the same dress.  Honest evidence
    keys are plain str/int/float (horizon and standalone
    shapes); anything else is not a statement of record."""
    if not isinstance(value, dict):
        return None
    # perf21c: exact dict with exact str keys normalizes to
    # itself — no key can collide after normalization.
    if type(value) is dict and \
            {type(key) for key in value} <= _STR_ONLY:
        return dict(value)
    out: dict = {}
    for key, item in dict.items(value):
        plain = stored_str(key)
        if plain is not None:
            norm = plain
        elif isinstance(key, bool):
            norm = key
        elif isinstance(key, int):
            # An int-subclass key storing 1 beside plain 1 is
            # one key stated twice (round7).
            norm = int.__int__(key)
        elif isinstance(key, float):
            norm = float.__float__(key)
            if math.isnan(norm):
                # A NaN key is unfindable evidence: two NaN
                # keys coexist and no lookup states which.
                # An inf key is findable and unambiguous — it
                # stays in the snapshot and canonical-key
                # consumers skip it (fore3: an inf horizon key
                # beside a valid 24 must not void the 24).
                return None
        elif isinstance(key, np.integer):
            norm = int(np.asarray(key).item())
        elif isinstance(key, np.floating):
            norm = float(np.asarray(key).item())
            if math.isnan(norm):
                return None
        elif type(key) in (Decimal, Fraction):
            norm = fin(key)
            if norm is None:
                return None
        elif key is None:
            norm = None
        else:
            return None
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


def metric_norm(key, _depth=0) -> str | None:
    """A key's metric identity with every respelling stripped
    (round7): NFKC, casefold, then alphanumerics only — tab/
    dot/trailing-space/double-underscore/variation-selector/
    soft-hyphen/camelCase/bytes/tuple spellings of ``auc_up``
    all normalize to ``aucup``.  Round6's normalization
    (Cf-strip, hyphen/space to underscore) let those siblings
    sit beside the stated measurement, never read."""
    import unicodedata as _ud
    if isinstance(key, (bytes, bytearray)):
        key = bytes(key).decode("utf-8", errors="replace")
    elif isinstance(key, tuple):
        # Nested tuples respell too (round8):
        # (("auc",), "_up") normalized to None and hid.
        if _depth > 8:
            return None
        parts = [metric_norm(p, _depth + 1) for p in key]
        if any(p is None for p in parts):
            return None
        return "".join(parts)
    plain = stored_str(key)
    if plain is None:
        return None
    norm = _ud.normalize("NFKC", plain).casefold()
    return "".join(ch for ch in norm if ch.isalnum())


def fin(value: Any) -> float | None:
    """Finite float or None. Bool/str/None/non-finite = absent.

    Stored-value reads only (round6): ``float(evil)`` calls a
    lying ``__float__`` — a float subclass storing AUC 0.10
    claimed 0.99, an int subclass storing label 0 claimed 1,
    and a bare claim object with only ``__float__`` stated a
    measurement nothing stored.  Exact Decimal/Fraction are
    real stored numerics; their subclasses are not read."""
    # perf21c exact-type fast path (dress/subclasses below).
    if type(value) is float:
        return value if math.isfinite(value) else None
    if type(value) is int:
        try:
            out = float(value)
        except OverflowError:
            return None
        return out if math.isfinite(out) else None
    if isinstance(value, (bool, np.bool_)) or value is None \
            or isinstance(value, (str, bytes, bytearray)):
        return None
    if isinstance(value, np.ndarray):
        if value.ndim > 0 or value.dtype.kind not in "fiu":
            # 0-d bool/string/complex array: float() coerced
            # np.array(True)->1.0 and np.array("0.9")->0.9.
            return None
        if isinstance(value, np.ma.MaskedArray) \
                and np.ma.getmaskarray(value).any():
            # Masked is absent (round7): the hidden stored
            # value under the mask is not a measurement.
            return None
        if value.dtype == np.longdouble and np.longdouble(
                float(np.asarray(value).item())) \
                != np.asarray(value).item():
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
        # Foreign precision (round10): a longdouble a hair
        # under a gate rounded up to it in float64.  A
        # value float64 cannot state exactly is absent,
        # never rounded across a threshold.
        if isinstance(value, np.longdouble) and \
                np.longdouble(float(np.asarray(value).item())) \
                != value:
            return None
        out = float(np.asarray(value).item())
    elif type(value) in (Decimal, Fraction):
        # Huge-exponent/coefficient dress (round12):
        # Decimal('1e999999') / a Fraction with million-bit
        # parts is not a measurement float can state; absent
        # without materialising the conversion.
        if type(value) is Decimal and (
                not value.is_finite()
                or abs(value.adjusted()) > 400
                or len(value.as_tuple().digits) > 400):
            return None
        if type(value) is Fraction and (
                value.numerator.bit_length() > 4096
                or value.denominator.bit_length() > 4096):
            return None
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
    # perf21c exact-type fast path.
    if type(value) is int:
        return value if value in (0, 1) else None
    if type(value) is float:
        return int(value) if value in (0.0, 1.0) else None
    if isinstance(value, (bool, np.bool_)):
        return None
    v = fin(value)
    if v is None or v not in (0.0, 1.0):
        return None
    return int(v)


def _object_floats(raw: np.ndarray) -> np.ndarray:
    flat = raw.ravel()
    out = np.full(flat.shape, np.nan)
    for i, v in enumerate(flat):
        fv = fin(v)
        if fv is not None:
            out[i] = fv
    return out.reshape(raw.shape)


def _list_shape(snap: list, _depth=0):
    """(shape, flat stored items) for a rectangular nested
    list/tuple, else None.  Ragged nesting is absent."""
    if _depth > 8:
        return None
    if not snap:
        return (0,), []
    if all(isinstance(v, (list, tuple)) for v in snap):
        parts = []
        for v in snap:
            inner = _list_shape(stored_list(v), _depth + 1)
            if inner is None:
                return None
            parts.append(inner)
        if len({shape for shape, _flat in parts}) != 1:
            return None
        flat = [item for _shape, items in parts
                for item in items]
        return (len(snap),) + parts[0][0], flat
    if any(isinstance(v, (list, tuple)) for v in snap):
        return None
    return (len(snap),), list(snap)


def _numeric_array(values) -> np.ndarray:
    """Float array, corrupt elements absent (NaN). Bool/str/
    bytes elements are not measurements — np.asarray(dtype=
    float) coerced True->1.0 and "0.9"->0.9, fabricating
    probabilities and labels the scalar guard refuses.
    Scalars/None/overflow are absent (empty), never a crash.

    Stored elements only (round7): ``np.asarray`` on a plain
    list of float/int subclasses calls their lying
    ``__float__``/``__int__`` (stored 0.10 claimed 0.99
    inside an honest list), a masked array's hidden values
    read as measurements, and a bare ``__array__`` claim
    fabricated a probability vector nothing stored.  Lists
    read elementwise through :func:`fin`; masked cells are
    NaN; claim/flipping iterables are absent.  Exact pandas
    Series/Index (the producers' shape) read their stored
    buffer; subclasses do not."""
    if values is None or isinstance(
            values, (str, bytes, bytearray, dict)):
        return np.full(0, np.nan)
    if isinstance(values, np.ma.MaskedArray):
        if values.ndim == 0:
            return np.full(0, np.nan)
        mask = np.ma.getmaskarray(values)
        data = np.asarray(values.data)
        if data.dtype.kind in "fiu":
            out = data.astype(float)
        else:
            out = _object_floats(
                np.asarray(values.data, dtype=object))
        out = out.copy()
        out[mask] = np.nan
        return out
    if isinstance(values, np.ndarray):
        # asarray strips an ndarray subclass to its stored
        # buffer; object elements still read through fin.
        direct = np.asarray(values)
        if direct.ndim == 0:
            return np.full(0, np.nan)
        if direct.dtype.kind in "fiu":
            return direct.astype(float)
        return _object_floats(
            np.asarray(values, dtype=object))
    snap = stored_list(values)
    if snap is not None:
        shaped = _list_shape(snap)
        if shaped is None:
            return np.full(0, np.nan)
        shape, flat = shaped
        out = np.full(len(flat), np.nan)
        for i, v in enumerate(flat):
            fv = fin(v)
            if fv is not None:
                out[i] = fv
        return out.reshape(shape)
    cls = type(values)
    # Exact pandas identity (round8): __module__/__name__ are
    # assignable, so a claim class wearing
    # "pandas.core.series"/"Series" stated a stored buffer
    # nothing stored.  Identity cannot be assigned.
    import pandas as _pd
    if cls in (_pd.Series, _pd.Index, _pd.RangeIndex,
               _pd.DatetimeIndex):
        try:
            raw = values.to_numpy()
        except Exception:  # noqa: BLE001 — absent
            return np.full(0, np.nan)
        if isinstance(raw, np.ndarray) and raw.ndim > 0:
            if raw.dtype.kind in "fiu":
                return raw.astype(float)
            return _object_floats(
                np.asarray(raw, dtype=object))
        return np.full(0, np.nan)
    if isinstance(values, range):
        # A forged range is an allocation attack, not a
        # probability vector (round12).
        if len(values) > 10_000_000:
            return np.full(0, np.nan)
        return np.asarray(list(values), dtype=float)
    from array import array as _array_type
    if isinstance(values, _array_type) \
            and values.typecode in "fdilqILQ":
        return np.asarray(values, dtype=float)
    return np.full(0, np.nan)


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
    # Exact frame only (round7): a DataFrame subclass whose
    # columns/index/to_numpy properties flip between the
    # checks below and the reads is a claim, not a frame.
    # Identity, not module/name text (round8): both are
    # assignable on a claim class.
    import pandas as _pd
    if type(df) is not _pd.DataFrame:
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


def _sklearn_available_if(attr, name: str) -> bool:
    """sklearn's own ``available_if`` descriptor, honestly
    shaped: ``Pipeline.predict_proba``/``predict`` are not
    plain functions — sklearn wraps them in
    ``_AvailableIfDescriptor`` (the method exists only when
    the final estimator has it), so the round7 descriptor
    refusal read the trainer's OWN logreg/extratrees
    pipelines as forged claims and every trained bundle
    failed validation ("bundle lacks up/dn models").
    The honest shape is narrow: the exact sklearn
    descriptor type, wrapping a plain function defined in
    sklearn under the same attribute name.  The wrapped
    function is fixed at class definition — unlike a
    flipping property it cannot state one callable to the
    guard and another to the caller; the availability
    check can only withhold it (AttributeError), which
    every caller already reads as absent.  A descriptor
    wrapping anything else stays a claim."""
    import types as _types
    # Exact descriptor identity (round8): a claim descriptor
    # wearing sklearn's module/name text flipped between the
    # guard and the caller.  Identity cannot be assigned.
    try:
        from sklearn.utils._available_if import _AvailableIfDescriptor
    except Exception:  # noqa: BLE001 — no sklearn, no pass
        return False
    if type(attr) is not _AvailableIfDescriptor:
        return False
    stored = getattr(attr, "__dict__", None)
    if not isinstance(stored, dict):
        return False
    fn = stored.get("fn")
    return type(fn) is _types.FunctionType \
        and stored.get("attribute_name") == name \
        and fn.__name__ == name \
        and fn.__module__.split(".")[0] == "sklearn"


def descriptor_claim(obj, name: str) -> bool:
    """True when ``name`` is supplied by a property/custom
    descriptor on the type rather than stored state or a
    plain method (round7 TOCTOU): a flipping property
    stated a callable/classes_/timestamp to the guard and
    a different one to the caller.  Stored instance state,
    plain class data (a class-level ``classes_`` list/tuple
    is stored state, not a claim — battery47: it read as
    forged and every honest calibrator stated NaN) and
    plain functions are the honest shapes; only an object
    implementing the descriptor protocol can flip — and
    sklearn's ``available_if`` wrapper around its own plain
    method is honest too (see ``_sklearn_available_if``)."""
    # Flipping attribute protocols (round8): an overridden
    # __getattribute__ states one attribute to the guard and
    # another to the caller however the name is stored, and
    # __getattr__ supplies a name nothing stored, flipping
    # per access.  Read the instance dict past any override.
    for klass in type(obj).__mro__:
        if klass is not object \
                and "__getattribute__" in klass.__dict__:
            return True
    try:
        inst = object.__getattribute__(obj, "__dict__")
    except Exception:  # noqa: BLE001 — no stored state
        inst = None
    if isinstance(inst, dict) and name in inst:
        return False
    import types as _types
    for klass in type(obj).__mro__:
        if name in klass.__dict__:
            attr = klass.__dict__[name]
            if isinstance(attr, (
                    _types.FunctionType,
                    _types.BuiltinFunctionType,
                    classmethod, staticmethod)):
                return False
            return (hasattr(type(attr), "__get__")
                    and not _sklearn_available_if(attr, name))
    return any("__getattr__" in klass.__dict__
               for klass in type(obj).__mro__)


def model_ok(obj, method: str = "predict_proba") -> bool:
    """A fitted model carries a callable prediction method; a
    junk string/dict in a bundle's model slot is not a model —
    validation that only checks truthiness waves it through to
    a crash (or a silent no-score) at scoring time."""
    if descriptor_claim(obj, method):
        return False
    try:
        return callable(getattr(obj, method, None))
    except Exception:  # noqa: BLE001 — a raising descriptor
        return False   # states no method; absent, never a crash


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
        if plain is None and type(value) not in (
                _dt.datetime, _dt.date, _pd.Timestamp,
                np.datetime64):
            # A datetime/Timestamp subclass with a flipping
            # tzinfo is a claim, not a stamp (round7).
            return f"{key} is not a timestamp"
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
    # Stored elements only (round7): evil-element rows,
    # masked rows and __array__ claims read through the
    # numeric seam, where they are absent, not distributions.
    vals = _numeric_array(proba)
    if vals.ndim != 2 \
            or vals.shape[1] != len(cls) or vals.shape[0] == 0:
        return False
    return bool(np.isfinite(vals).all()
                and (vals >= 0.0).all() and (vals <= 1.0).all()
                and np.allclose(vals.sum(axis=1), 1.0,
                                atol=0.01, rtol=0.0))


def check_output_path(path, *, refuse_parent_symlink=False):
    """Refuse an output path that writes through something else:
    a symlink (final component), a directory, or a non-regular
    file (FIFO/device — opening one blocks or writes to a
    device). Returns the Path; raises ValueError."""
    plain = stored_str(path)
    if plain is None and not isinstance(path, Path):
        raise ValueError("output path is not a path")
    out = Path(plain if plain is not None else path)
    if out.is_symlink() or out.is_dir():
        raise ValueError(f"output {out} is a symlink/directory")
    if refuse_parent_symlink:
        # Every existing ancestor, not just the immediate
        # parent (round8): link/sub/out.txt wrote through
        # the grandparent link the parent check never saw.
        for ancestor in out.parents:
            if ancestor.is_symlink():
                raise ValueError(
                    f"output {out} is under a symlinked directory")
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


def snapshot_modules(names):
    """Shallow snapshot of module globals + mutable vocab
    containers (round12): an external callback (fit_predict /
    predict_proba) that clears or rebinds a module vocabulary
    mid-call must not change the verdict stated after it.
    Containers copy one level; tuples of dicts copy their
    dicts; objects with a stored __dict__ (the GateSet) copy
    it.  Restore puts the exact pre-call state back."""
    import sys as _sys

    def _copy(value):
        if type(value) is dict:
            return {k: _copy(v) for k, v in value.items()}
        if type(value) in (set, frozenset):
            return type(value)(value)
        if type(value) is list:
            return [_copy(v) for v in value]
        if type(value) is tuple:
            return tuple(_copy(v) for v in value)
        return value

    snap = {}
    for name in names:
        mod = _sys.modules.get(name)
        if mod is None:
            continue
        state = {}
        for key, value in vars(mod).items():
            state[key] = _copy(value)
            stored = getattr(value, "__dict__", None)
            if type(stored) is dict and not isinstance(
                    value, type):
                state[key] = (value, dict(stored))
        snap[name] = state
    return snap


def restore_modules(snap) -> None:
    import sys as _sys
    for name, state in snap.items():
        mod = _sys.modules.get(name)
        if mod is None:
            continue
        restored = {}
        for key, value in state.items():
            if type(value) is tuple and len(value) == 2 \
                    and type(value[1]) is dict \
                    and not isinstance(value[0], type) \
                    and hasattr(value[0], "__dict__"):
                obj, stored = value
                try:
                    object.__getattribute__(
                        obj, "__dict__").clear()
                    object.__getattribute__(
                        obj, "__dict__").update(stored)
                except Exception:  # noqa: BLE001,S110 — best effort
                    pass
                restored[key] = obj
            else:
                restored[key] = value
        vars(mod).clear()
        vars(mod).update(restored)
