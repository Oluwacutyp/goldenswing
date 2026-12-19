"""Causal indicator helpers (rolling, past-only windows)."""
from __future__ import annotations

import numpy as np
import pandas as pd


def _price_value(v) -> float:
    """One object-dtype price: real numbers and numeric strings
    parse; bool/complex/bytes/date/timedelta junk is absent —
    float()/to_numeric would fabricate 1.0 from True, discard a
    complex imaginary part, and parse b"2600" as a price."""
    import datetime as _dt
    import decimal as _dec
    import fractions as _frac
    import math

    if v is np.ma.masked or isinstance(
            v, (bool, np.bool_, complex, np.complexfloating,
                bytes, bytearray, _dt.date, _dt.timedelta)):
        return float("nan")
    try:
        # Int stored value wins over a lying __int__/__float__
        # claim; float subclasses canonicalize to their claimed
        # plain float (round6 contract), never the lying object.
        if isinstance(v, int):
            fv = float(int.__int__(v))
        elif isinstance(v, np.integer):
            fv = float(np.integer.__int__(v))
        elif isinstance(v, _dec.Decimal):
            # Stored ratio wins over a lying __float__ claim.
            num, den = _dec.Decimal.as_integer_ratio(v)
            fv = num / den
        elif isinstance(v, _frac.Fraction):
            fv = (_frac.Fraction.numerator.__get__(v)
                  / _frac.Fraction.denominator.__get__(v))
        elif isinstance(v, str):
            # ASCII numeric strings only: unicode-digit /
            # underscore respellings and inf/nan are absent.
            s = str.__str__(v).strip()
            if not s.isascii() or "_" in s:
                return float("nan")
            fv = float(s)
        else:
            fv = float(v)
    except Exception:  # noqa: BLE001
        return float("nan")
    return fv if math.isfinite(fv) else float("nan")


def _plain_series(col):
    """Plain Series over the stored manager: a subclass lying
    about dtype/array/iteration must not fabricate prices."""
    if type(col) is pd.Series:
        return col
    try:
        # Stored instance dict wins: a subclass _mgr property
        # claiming another series' manager must not fabricate
        # its prices (object.__getattribute__ would invoke that
        # property; _from_mgr alone drops _name on this pandas
        # and the column coerced to all-NaN).
        plain = object.__new__(pd.Series)
        object.__getattribute__(plain, "__dict__").update(
            object.__getattribute__(col, "__dict__"))
        if "_mgr" not in object.__getattribute__(plain, "__dict__"):
            return None
        return plain
    except Exception:  # noqa: BLE001
        return None


def _plain_frame(df):
    """Plain DataFrame over the stored manager (lying
    __getitem__/columns claims never reach the indicators)."""
    if type(df) is pd.DataFrame:
        return df
    try:
        plain = object.__new__(pd.DataFrame)
        object.__getattribute__(plain, "__dict__").update(
            object.__getattribute__(df, "__dict__"))
        if "_mgr" not in object.__getattribute__(plain, "__dict__"):
            return None
        return plain
    except Exception:  # noqa: BLE001
        return None


def _finite_copy(arr) -> np.ndarray:
    """Writeable plain float copy, non-finite absent (NaN):
    inf / longdouble-overflow prices are junk, never evidence,
    and the caller's buffer is never aliased or mutated."""
    out = np.array(arr, dtype=float, copy=True)
    if not np.isfinite(out).all():
        out[~np.isfinite(out)] = np.nan
    return out


def coerce_price_array(col: pd.Series) -> np.ndarray:
    """Column as float array with object-junk rejected (above)."""
    if isinstance(col, pd.Series):
        col = _plain_series(col)
        if col is None:
            return np.full(0, np.nan)
    if not isinstance(col, pd.Series):
        # A bare list/tuple/array of values coerces elementwise;
        # anything else (scalar/str/dict) is absent, never a crash.
        if isinstance(col, (list, tuple, np.ndarray)):
            return _float_array(col)
        return np.full(0, np.nan)
    try:
        kind = col.dtype.kind
        n = len(col)
        # Masked extension array: to_numeric drops the mask and
        # leaks the hidden value as a price — masked is absent.
        _under = getattr(col.array, "_ndarray", None)
        if np.ma.isMaskedArray(_under):
            return _float_array(_under)
    except Exception:  # noqa: BLE001
        return np.full(0, np.nan)
    if kind in "bcmM":
        # bool/complex/timedelta/datetime prices are absent —
        # to_numeric fabricated 1.0 / the real part / seconds.
        return np.full(n, np.nan)
    if kind == "O":
        try:
            return np.array([_price_value(v) for v in col], dtype=float)
        except Exception:  # noqa: BLE001
            return np.full(n, np.nan)
    try:
        return _finite_copy(pd.to_numeric(col, errors="coerce")
                            .to_numpy(dtype=float, na_value=np.nan,
                                      copy=True))
    except Exception:  # noqa: BLE001
        try:
            return _finite_copy(pd.to_numeric(col, errors="coerce")
                                .to_numpy(dtype=float, copy=True))
        except Exception:  # noqa: BLE001
            return np.full(n, np.nan)


def _float_array(values) -> np.ndarray:
    """1-D float array with junk absent (NaN), never fabricated.

    ``np.asarray(values, dtype=float)`` cast True -> 1.0, discarded
    a complex imaginary part, read datetime64 as epoch-ns and
    timedelta64 as seconds, and parsed b"3700" as a price.  Clean
    numeric arrays pass through; object/string entries parse via
    :func:`_price_value` (numeric strings still parse).  A scalar /
    matrix / generator is absent (empty)."""
    if isinstance(values, pd.Series):
        return coerce_price_array(values)
    if np.ma.isMaskedArray(values):
        # Masked entries are absent (NaN); np.asarray drops the
        # mask and leaks the hidden value as evidence.
        if values.ndim != 1:
            return np.full(0, np.nan)
        if values.dtype.kind in "bcmMS":
            return np.full(len(values), np.nan)
        if values.dtype.kind in "OU":
            mask = np.ma.getmaskarray(values)
            return np.array(
                [np.nan if m else _price_value(v)
                 for v, m in zip(values.data, mask)], dtype=float)
        try:
            out = _finite_copy(
                np.asarray(values.data).view(np.ndarray))
        except Exception:  # noqa: BLE001
            return np.full(len(values), np.nan)
        out[np.ma.getmaskarray(values)] = np.nan
        return out
    if isinstance(values, (list, tuple)):
        try:
            # Stored items win: a subclass __iter__ claiming
            # other values (or never ending) is ignored.
            seq = list.__iter__(values) if isinstance(values, list) \
                else tuple.__iter__(values)
            values = list(seq)
        except Exception:  # noqa: BLE001
            return np.full(0, np.nan)
        if any(isinstance(v, (list, tuple, dict, set, np.ndarray))
               for v in values):
            return np.full(0, np.nan)  # matrix is absent
        return np.array([_price_value(v) for v in values], dtype=float)
    try:
        arr = np.asarray(values)
    except Exception:  # noqa: BLE001
        return np.full(0, np.nan)
    if arr.ndim != 1:
        return np.full(0, np.nan)
    if arr.dtype.kind in "bcmMSV":
        # Structured (V) dress fabricated its first field as a
        # price; bytes/bool/complex/datetime likewise absent.
        return np.full(len(arr), np.nan)
    if arr.dtype.kind in "OU":
        return np.array([_price_value(v) for v in arr], dtype=float)
    try:
        # Plain writeable copy, non-finite absent: returning
        # the caller's buffer let downstream masking mutate
        # it / crash read-only, and inf/longdouble-overflow
        # passed as price evidence.
        return _finite_copy(arr.view(np.ndarray))
    except (TypeError, ValueError, OverflowError):
        return np.full(len(arr), np.nan)


def _column(df, name: str) -> pd.Series:
    """One column as float; missing/non-numeric is absent (all-NaN),
    never a crash in the live path."""
    if isinstance(df, pd.DataFrame):
        df = _plain_frame(df)
    try:
        if not isinstance(df, pd.DataFrame) or name not in df.columns:
            idx = df.index if isinstance(df, pd.DataFrame) else None
            return pd.Series(np.nan, index=idx, dtype=float)
        col = df[name]
        if isinstance(col, pd.Series):
            col = _plain_series(col)
    except Exception:  # noqa: BLE001
        return pd.Series(np.nan, dtype=float)
    # Duplicate column (ambiguous) / bool / complex / timedelta /
    # datetime dtype is absent — to_numeric would crash on the
    # duplicate and fabricate prices from the rest (True -> 1.0,
    # complex discards its imaginary part, timedelta -> seconds).
    try:
        if not isinstance(col, pd.Series) \
                or col.dtype.kind in "bcmM":
            return pd.Series(np.nan, index=df.index, dtype=float)
        return pd.Series(coerce_price_array(col), index=df.index,
                         dtype=float)
    except Exception:  # noqa: BLE001
        return pd.Series(np.nan, dtype=float)


def _period(period, default: int) -> int:
    # Stored value wins; a string / fractional period is
    # degenerate (default), never parsed/truncated into a window.
    import decimal
    import fractions
    import math
    import numbers

    if isinstance(period, (bool, np.bool_)):
        return default
    try:
        if isinstance(period, int):
            p = int.__int__(period)
        elif isinstance(period, np.integer):
            p = int(np.integer.__int__(period))
        elif isinstance(period, decimal.Decimal):
            # Decimal is not numbers.Real, so an honest
            # Decimal(14) config silently became the default
            # window.  Stored ratio wins over subclass claims.
            num, den = decimal.Decimal.as_integer_ratio(period)
            if den != 1:
                return default
            p = num
        elif isinstance(period, fractions.Fraction):
            if fractions.Fraction.denominator.__get__(period) != 1:
                return default
            p = fractions.Fraction.numerator.__get__(period)
        elif isinstance(period, numbers.Real):
            # Stored float wins over a lying __float__ claim.
            fv = float.__float__(period) \
                if isinstance(period, float) else float(period)
            if not math.isfinite(fv) or fv != int(fv):
                return default
            p = int(fv)
        else:
            return default
    except Exception:  # noqa: BLE001
        return default
    # Cap: ema alpha=1/period overflowed on a huge period and a
    # huge ATR period is past any real frame (config caps alike).
    return min(p, 1_000_000) if p >= 1 else default


def true_range(df: pd.DataFrame) -> pd.Series:
    high, low, close = _column(df, "high"), _column(df, "low"), _column(df, "close")
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            high - low,
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    # A corrupt bar (non-finite / non-positive / inverted, or a
    # corrupt previous close) has no true range — NaN, absent,
    # never inf/negative evidence.  Clean frames are identical.
    # Absolute price guard too: 1e308/1e-308 bars are unit
    # corruption — their true range overflowed to inf evidence.
    prev_high, prev_low = high.shift(1), low.shift(1)
    sound = (
        np.isfinite(high) & np.isfinite(low) & np.isfinite(close)
        & (high <= 1e12) & (low >= 1e-12) & (close >= 1e-12)
        & (close <= 1e12) & (high >= low)
        # Geometry: a close outside [low, high] is a corrupt bar
        # (it minted a ~2373 range on honest 3.0 bars); the same
        # for the previous close this bar's range is measured
        # against.  First bar has no previous bar to check.
        & (close >= low) & (close <= high)
        & (prev_close.isna() | (np.isfinite(prev_close)
                                & (prev_close >= 1e-12)
                                & (prev_close <= 1e12)
                                & (prev_close >= prev_low)
                                & (prev_close <= prev_high)))
    )
    return tr.where(sound)


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    """Wilder ATR, textbook seeding.

    Canonical: ``goldenswing.live.atr.atr_series`` (matches ``ta``
    exactly).  The old causal-EWM seed converged to it; the canonical
    is kept so every consumer reads one ruler.
    """
    from ..live.atr import atr_series as _canonical_atr_series
    if isinstance(df, pd.DataFrame):
        df = _plain_frame(df)
    if not isinstance(df, pd.DataFrame):
        return pd.Series(dtype=float)

    def _guarded(name):
        col = _column(df, name)
        return col.where(np.isfinite(col) & (col >= 1e-12)
                         & (col <= 1e12))

    high, low, close = _guarded("high"), _guarded("low"), \
        _guarded("close")
    # Incoherent geometry (inverted, or close outside
    # [low, high]) is a corrupt bar: mask it whole so the
    # canonical recursion skips it (and the next bar, whose
    # previous close is now absent) instead of minting a giant
    # ATR from a close the bar never contained.
    sound = (high >= low) & (close >= low) & (close <= high)
    return pd.Series(
        _canonical_atr_series(high.where(sound), low.where(sound),
                              close.where(sound), _period(period, 14)),
        index=df.index)


def ema(values: np.ndarray, period: int) -> np.ndarray:
    """Causal EWM (alpha = 1/period, adjust=False) matching pandas."""
    values = _float_array(values)
    n = len(values)
    out = np.full(n, np.nan)
    if n == 0:
        return out
    alpha = 1.0 / _period(period, 50)
    acc = None
    for i in range(n):
        v = values[i]
        if not np.isfinite(v):
            out[i] = acc if acc is not None else np.nan
            continue
        acc = v if acc is None else alpha * v + (1.0 - alpha) * acc
        out[i] = acc
    return out


def rolling_percentile(values: np.ndarray, window: int) -> np.ndarray:
    """Percentile (0..100) of each value within its trailing window,
    including itself.  Warm-up bars use whatever history exists."""
    # perf19 exact-shape path: pandas rolling rank (method
    # "max", pct) is counts/denom over the finite window
    # values — the identical ratio the chunked matrix below
    # computes (small-integer counts, same division).  Gated
    # to exact float64 1-D, exact int window, finite-or-NaN
    # (inf would take _float_array's absent verdict); every
    # other shape keeps the canonical coercion below.
    if type(values) is np.ndarray and values.ndim == 1 \
            and values.dtype == np.float64 \
            and type(window) is int and window >= 1 \
            and not np.isinf(values).any():
        n = len(values)
        if n == 0:
            return np.full(0, 50.0)
        w = min(window, 1_000_000, max(n, 1))
        rank = pd.Series(values).rolling(
            w, min_periods=1).rank(
                method="max", pct=True).to_numpy()
        return np.where(np.isfinite(values),
                        100.0 * rank, 50.0)
    values = _float_array(values)
    n = len(values)
    # Window past the frame is exactly window == n (trailing
    # all-history); clamping also stops a huge configured
    # window allocating window-sized padding (OOM).
    window = min(_period(window, 252), max(n, 1))
    out = np.full(n, 50.0)
    if n == 0:
        return out
    # Chunked window matrix (perf3): count of finite window
    # values <= the bar's own, over the finite count — the same
    # ratio the per-bar mean computed (counts are small integers,
    # exact in float; the division is the identical operation).
    padded = np.concatenate(
        (np.full(window - 1, np.nan), values))
    windows = np.lib.stride_tricks.sliding_window_view(
        padded, window)
    finite_v = np.isfinite(values)
    chunk = max(1, (1 << 22) // window)
    for start in range(0, n, chunk):
        block = windows[start:start + chunk]
        finite_w = np.isfinite(block)
        denom = finite_w.sum(axis=1)
        counts = (finite_w
                  & (block <= values[start:start + chunk, None])
                  ).sum(axis=1)
        ok = finite_v[start:start + chunk] & (denom > 0)
        out[start:start + chunk] = np.where(
            ok, 100.0 * (counts / np.maximum(denom, 1)), 50.0)
    return out


def body_ratio(df: pd.DataFrame, atr_s: pd.Series) -> np.ndarray:
    """Signed candle body in ATR units: (close-open)/ATR."""
    close = _column(df, "close").to_numpy(dtype=float)
    open_ = _column(df, "open").to_numpy(dtype=float)
    # Price-scale guard, as in true_range/atr: foreign-scale or
    # non-positive prices are unit corruption — 1e308/1e308
    # minted a clean 1.0 body ratio, negative prices a 50x one.
    def _sound_price(v):
        return np.where(np.isfinite(v) & (v >= 1e-12)
                        & (v <= 1e12), v, np.nan)

    body = _sound_price(close) - _sound_price(open_)
    a = _float_array(atr_s)
    if len(a) != len(body):
        return np.full(len(body), np.nan)
    a = np.where(np.isfinite(a) & (a > 0) & (a <= 1e12), a, np.nan)
    with np.errstate(invalid="ignore", divide="ignore"):
        out = body / a
    return np.where(np.isfinite(out), out, np.nan)
