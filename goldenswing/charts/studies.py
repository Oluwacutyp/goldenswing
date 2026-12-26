"""Study mathematics for the chart renderers (SPEC §8.4).

The matplotlib and TradingView renderers both draw declared
studies from the signal-model registry; the calculations live
here, once, so the two mediums cannot disagree about what a
study IS.  A study is computed on ITS OWN clock's frame (the
frame named by its resolved ``clock_tf``) and aligned onto a
panel by as-of join: each panel bar takes the study's last value
at or before its own timestamp — never a value from the future,
never a re-computation on the wrong clock.
"""

from __future__ import annotations

import re
import time
import unicodedata

import numpy as np
import pandas as pd

from ._mpl import dissent15 as _dissent12
from ._mpl import dissent15 as _dissent15
from ._mpl import twin_column12 as _twin_column12
from .safe_json import exact_number


def _fin(x):
    if isinstance(x, (bool, str, bytes)) or x is None:
        return None
    return exact_number(x)


def _get(mapping, key, default=None):
    return dict.get(mapping, key, default) \
        if isinstance(mapping, dict) else default


def _period(x, default):
    if isinstance(x, (bool, str, bytes)):
        return default
    v = exact_number(x)
    if v is None or v != int(v):
        return default
    return int(v) if 1 <= int(v) <= 5000 else default


def _mult(x, default):
    v = _fin(x)
    return v if v is not None and 0 < v <= 100.0 else default


def _numeric_dtype(series) -> bool:
    """Genuinely numeric column: string/boolean/category/
    complex/datetime dtypes are type-dressed prices, however
    eagerly to_numeric coerces them (chart8a: a string-dtype
    close computed an EMA at the parsed numbers)."""
    try:
        return bool(pd.api.types.is_numeric_dtype(series.dtype)
                    and not pd.api.types.is_bool_dtype(series.dtype)
                    and not pd.api.types.is_complex_dtype(
                        series.dtype))
    except (TypeError, ValueError, AttributeError):
        return False


def _clean_series(frame, col):
    """Numeric series with corrupt bars absent (NaN): non-finite,
    non-positive, string/bool prices and duplicate columns never
    compute."""
    if list(frame.columns).count(col) != 1:
        return None
    series = frame[col]
    if not _numeric_dtype(series):
        return pd.Series(np.nan, index=frame.index, dtype=float)
    v = pd.to_numeric(series, errors="coerce").astype(float)
    return v.where(np.isfinite(v) & (v > 0) & (v < 1e15))


def _sound_mask(frame):
    """Bars that could have traded, from the OHLC present.

    An impossible bar (high below the close, low above it) is
    absent from EVERY study component. A missing open column
    used to disable the mask entirely, so high<close bars
    computed ATR/VWAP as sound; high/low/close alone judge it.
    None only when high/low/close themselves are absent."""
    cols = list(frame.columns)
    if any(cols.count(c) != 1 for c in ("high", "low", "close")):
        return None
    h, l, c = (_clean_series(frame, k)
               for k in ("high", "low", "close"))
    mask = (h.notna() & l.notna() & c.notna()
            & (h >= l) & (h >= c) & (l <= c))
    if cols.count("open") == 1:
        o = _clean_series(frame, "open")
        mask = mask & o.notna() & (h >= o) & (l <= o)
    return mask


def asof_align(src_index, values, panel_index) -> np.ndarray:
    """Last source value at or before each panel timestamp.

    NaN where the panel bar predates the source series. The
    source clock is sorted and deduped (last read wins) first:
    searchsorted on an unsorted clock read a LATER bar's value
    into an earlier panel bar. NaT stamps are absent on both
    sides — NaT's asi8 is int64-min, which read as "ancient"
    and handed its value to every panel bar."""
    try:
        n_panel = len(panel_index)
    except TypeError:
        return np.full(0, np.nan)
    out = np.full(n_panel, np.nan)
    if isinstance(values, (str, bytes, dict)):
        return out
    if isinstance(values, np.ma.MaskedArray):
        # Masked values are absent data: asarray dropped the
        # mask and handed the hidden value to the panel.
        values = np.ma.filled(values.astype(float), np.nan)
    try:
        raw = np.asarray(values)
        if raw.dtype == object or raw.dtype == bool \
                or np.issubdtype(raw.dtype, np.str_) \
                or np.issubdtype(raw.dtype, np.complexfloating) \
                or np.issubdtype(raw.dtype, np.datetime64) \
                or np.issubdtype(raw.dtype, np.timedelta64):
            # complex values cast to real silently discarded
            # the imaginary part into a drawn study (chart9a)
            return out
        vals = raw.astype(float)
        vals = np.where(np.isfinite(vals) & (np.abs(vals) < 1e15),
                        vals, np.nan)
        src_ns = np.asarray(src_index.asi8, dtype=np.int64)
        panel_ns = np.asarray(panel_index.asi8, dtype=np.int64)
    except Exception:
        return out
    if vals.ndim != 1 or len(vals) != len(src_ns) or n_panel == 0:
        return out
    keep = src_ns != np.iinfo(np.int64).min
    src_ns, vals = src_ns[keep], vals[keep]
    if len(src_ns) == 0:
        return out
    order = np.argsort(src_ns, kind="stable")
    src_ns, vals = src_ns[order], vals[order]
    # conflicting duplicates at one stamp are ambiguous
    # evidence: the stamp is absent, never whichever copy a
    # sort left last (chart9a; identical re-delivery dedupes)
    keep = np.ones(len(src_ns), dtype=bool)
    i = 0
    while i < len(src_ns):
        j = i
        while j + 1 < len(src_ns) and src_ns[j + 1] == src_ns[i]:
            j += 1
        if j > i:
            group = vals[i:j + 1]
            finite = group[np.isfinite(group)]
            if len(finite) and not np.all(finite == finite[0]):
                keep[i:j + 1] = False
            else:
                keep[i:j] = False
        i = j + 1
    src_ns, vals = src_ns[keep], vals[keep]
    if len(src_ns) == 0:
        return out
    pos = np.searchsorted(src_ns, panel_ns, side="right") - 1
    ok = (pos >= 0) & (panel_ns != np.iinfo(np.int64).min)
    if ok.any():
        # a weeks-stale source value carried onto a current
        # panel is not a current study: carry is bounded by
        # the source clock's own interval (weekend-tolerant)
        if len(src_ns) > 1:
            gaps = np.diff(src_ns) / 1e9
            gaps = gaps[gaps > 0]
            interval = float(np.median(gaps)) if len(gaps) \
                else 3600.0
        else:
            interval = 3600.0
        max_age = max(10.0 * interval, 4 * 86400.0) * 1e9
        age = panel_ns[ok] - src_ns[pos[ok]]
        fresh = age <= max_age
        idx_ok = np.where(ok)[0][fresh]
        out[idx_ok] = vals[pos[idx_ok]]
    return out


def _sma(values: pd.Series, window: int) -> pd.Series:
    # Full period or absent: a partial-window mean dressed as
    # the study is a fabricated warmup value.
    return values.rolling(window, min_periods=window).mean()


def _study_series_impl(frame, kind: str, params: dict | None = None
                 ) -> dict | None:
    """Full-frame component series for one price/sub study kind.

    Returns {component: np.ndarray} aligned to ``frame``'s index,
    or None when the frame cannot support the study (too short,
    no volume for VWAP).  Kinds: ``bollinger`` (mid/upper/lower),
    ``atr_band`` (upper/lower), ``vwap`` (vwap), ``ao`` (ao),
    ``ema_pair`` (fast/slow)."""
    kind = str.__str__(kind) if isinstance(kind, str) else ""
    if frame is None or not isinstance(frame, pd.DataFrame) \
            or len(frame) == 0 or "close" not in frame:
        return None
    if not isinstance(params, dict):
        params = {}
    else:
        # Snapshot once: a flipping get() changed the period
        # between the warmup check and the computation.
        params = {k: _get(params, k) for k in (
            "period", "mult", "fast", "slow", "levels")}
    close = _clean_series(frame, "close")
    if close is None:
        return None
    sound = _sound_mask(frame)
    if sound is not None:
        close = close.where(sound)
    if close.notna().sum() == 0:
        return None
    if kind == "bollinger":
        period = _period(_get(params, "period", 20), 20)
        if period < 2:
            return None  # one bar has no band width to draw
        mult = _mult(_get(params, "mult", 2.0), 2.0)
        mid = _sma(close, period)
        # Slice S3 (VOL audit §1/§2 (j)): the detector measures
        # the squeeze with ddof=1 (goldenswing/features/common.py
        # rolling_std), so the chart draws the same bands — the
        # chart used ddof=0 and drew narrower bands than the
        # squeeze the detector measured.
        sd = close.rolling(period, min_periods=period).std(ddof=1)
        return {"mid": mid.to_numpy(dtype=float),
                "upper": (mid + mult * sd).to_numpy(dtype=float),
                "lower": (mid - mult * sd).to_numpy(dtype=float)}
    if kind == "atr_band":
        period = _period(_get(params, "period", 14), 14)
        mult = _mult(_get(params, "mult", 1.0), 1.0)
        if "high" not in frame or "low" not in frame:
            return None
        high = _clean_series(frame, "high")
        low = _clean_series(frame, "low")
        if high is None or low is None:
            return None
        if sound is not None:
            high, low = high.where(sound), low.where(sound)
        prev = close.shift(1)
        tr = pd.concat([(high - low), (high - prev).abs(),
                        (low - prev).abs()], axis=1).max(axis=1)
        atr = tr.ewm(span=period, adjust=False,
                     min_periods=period).mean()
        return {"upper": (close + mult * atr).to_numpy(dtype=float),
                "lower": (close - mult * atr).to_numpy(dtype=float)}
    if kind == "vwap":
        vol_col = next((c for c in ("tick_volume", "volume",
                                    "real_volume")
                        if c in frame), None)
        if vol_col is None or "high" not in frame \
                or "low" not in frame:
            return None
        high = _clean_series(frame, "high")
        low = _clean_series(frame, "low")
        if high is None or low is None \
                or list(frame.columns).count(vol_col) != 1:
            return None
        if sound is not None:
            high, low = high.where(sound), low.where(sound)
        if not _numeric_dtype(frame[vol_col]):
            vol = pd.Series(np.nan, index=frame.index, dtype=float)
        else:
            vol = pd.to_numeric(frame[vol_col], errors="coerce") \
                .astype(float)
        # Corrupt volume (negative / non-finite) is absent, never
        # a negative weight minting a fabricated VWAP.
        vol = vol.where(np.isfinite(vol) & (vol >= 0)
                        & (vol < 1e15))
        typical = (high + low + close) / 3.0
        traded = typical.notna() & vol.notna()
        weighted = (typical * vol).where(traded)
        # Volume on a bar with no readable price never enters
        # the denominator — it would dilute the VWAP of the
        # bars that actually traded.
        cum_vol = vol.where(traded).fillna(0.0).cumsum()
        vwap = weighted.fillna(0.0).cumsum() / cum_vol.where(
            cum_vol > 0)
        vwap = vwap.where(typical.notna())
        return {"vwap": vwap.to_numpy(dtype=float)}
    if kind == "ao":
        if "high" not in frame or "low" not in frame:
            return None
        high = _clean_series(frame, "high")
        low = _clean_series(frame, "low")
        if high is None or low is None:
            return None
        if sound is not None:
            high, low = high.where(sound), low.where(sound)
        median = (high + low) / 2.0
        ao = _sma(median, 5) - _sma(median, 34)
        return {"ao": ao.to_numpy(dtype=float)}
    if kind == "trend_geometry":
        # Slice S4 (audit §3(j)/§4(j)): the trend family's
        # own geometry — the impulse origin/extreme,
        # defended swing and turn swing (pullback) / the
        # broken swing and origin (acceleration).  The
        # levels ride the spec's params (injected by
        # charts/engine.py:build_entry_study from the
        # signal's live_context); the study draws them as
        # flat lines over the formation frame.  No levels
        # means no geometry to draw — uncomputable, never
        # invented (a level read from the wrong signal
        # would be a lie on the chart).
        levels = _get(params, "levels")
        if not isinstance(levels, dict) or not levels:
            return None
        _sound = _sound_mask(frame)
        _close = _clean_series(frame, "close")
        if _sound is not None and _close is not None:
            _vals = _close.where(_sound).dropna()
        elif _close is not None:
            _vals = _close.dropna()
        else:
            _vals = None
        _lo = float(_vals.min()) * 0.5 if _vals is not None \
            and len(_vals) else None
        _hi = float(_vals.max()) * 2.0 if _vals is not None \
            and len(_vals) else None
        out = {}
        _seen = {}
        _poisoned = set()
        for name, price in list(dict.items(levels))[:64]:
            p = _fin(price)
            if p is None or not 0 < p <= 1e7 \
                    or not isinstance(name, str) \
                    or (_lo is not None
                        and not _lo <= p <= _hi):
                # a foreign-scale level (EURUSD 1.08 or
                # 9,999,999 on a gold frame) is not this
                # trade's geometry (chart9a)
                continue
            # Label is a level name, not a secret/verdict
            # channel; respelled duplicates are one level.
            label = unicodedata.normalize(
                "NFKC", str.__str__(name)).strip()
            folded = label.casefold()
            # The trend family's own level names only: a
            # verdict/secret label drawn as a level name is a
            # claim the study never measured (chart8a).
            if folded not in (
                    "origin", "extreme", "impulse origin",
                    "impulse extreme", "defended swing",
                    "turn swing", "broken swing"):
                continue
            if folded in _seen:
                if _seen[folded] != p:
                    # respelled duplicate twin at another
                    # price: neither stands (chart11a)
                    _poisoned.add(folded)
                continue
            _seen[folded] = p
            out[label] = np.full(len(frame), p)
        out = {k: v for k, v in out.items()
               if k.casefold() not in _poisoned}
        return out or None
    if kind == "ema_pair":
        fp = _period(_get(params, "fast", 9), 9)
        sp = _period(_get(params, "slow", 21), 21)
        if fp >= sp:
            return None  # inverted pair is not an EMA pair
        fast = close.ewm(span=fp, adjust=False,
                         min_periods=fp).mean()
        slow = close.ewm(span=sp, adjust=False,
                         min_periods=sp).mean()
        return {"fast": fast.to_numpy(dtype=float),
                "slow": slow.to_numpy(dtype=float)}
    return None


def study_levels(frame, kind: str) -> dict | None:
    """Horizontal level studies: {name: price} or None.

    ``volume_profile`` reads the developing value area of the
    frame (causal, per-bar — the Pass 7c organ): POC / VAH / VAL
    of the frame's final state, volume basis tick_volume as the
    organ itself names it."""
    if frame is None or not isinstance(frame, pd.DataFrame) \
            or len(frame) == 0:
        return None
    if any(list(frame.columns).count(c) > 1
           for c in ("open", "high", "low", "close",
                     "tick_volume", "volume", "real_volume")):
        return None
    if kind == "volume_profile":
        try:
            from ..live.developing_value import current_developing
            state = current_developing(frame)
        except Exception:
            return None
        if not state:
            return None
        out = {}
        for name, key in (("POC", "poc"), ("VAH", "vah"),
                          ("VAL", "val")):
            value = _fin(_get(state, key))
            if value is not None and 0 < value <= 1e7:
                out[name] = value
        # Value area must contain its POC: an inverted / outside
        # profile is corrupt, never drawn as measured levels.
        if "VAH" in out and "VAL" in out and out["VAH"] < out["VAL"]:
            return None
        if {"POC", "VAH", "VAL"} <= set(out) and not (
                out["VAL"] <= out["POC"] <= out["VAH"]):
            return None
        if set(out) == {"POC", "VAH", "VAL"}:
            if not out["VAH"] > out["VAL"]:
                return None  # zero-width value area is absent
            _close = _clean_series(frame, "close")
            _vals = _close.dropna() if _close is not None \
                else None
            if _vals is not None and len(_vals) and not (
                    float(_vals.min()) * 0.5 <= out["VAL"]
                    and out["VAH"] <= float(_vals.max()) * 2.0):
                return None  # foreign-scale profile
        if set(out) != {"POC", "VAH", "VAL"}:
            return None  # partial profile is not a value area
        return out or None
    return None


# The trend family's honest level names (the allowlist the
# trend_geometry impl draws).  A junk verdict/secret LABEL beside
# them ("TAKE LIVE PASS", "t0ken") is dropped by that allowlist
# and the honest levels stand (chart8a); only a twin OF an honest
# name -- affix/currency/digit/respelled, origin_usd / extreme2 /
# usd_origin / defended_swing_usd (chart12a) -- is a contradictory
# claim about the same level and refuses the whole study.  The
# generic dissent12 scan refused on any twin stem anywhere in a
# label ("live" in "TAKE LIVE PASS"), killing honest geometry.
_LEVEL_NAMES = ("origin", "extreme", "impulse origin",
                "impulse extreme", "defended swing",
                "turn swing", "broken swing")
_LEVEL_SEQS = tuple(tuple(name.split()) for name in _LEVEL_NAMES)
_LEVEL_COMPACT = frozenset(name.replace(" ", "")
                           for name in _LEVEL_NAMES)
_LEVEL_AFFIX = ("xauusd", "usd", "xau", "eur", "gbp", "jpy",
                "aud", "cad", "chf", "nzd", "cny", "price")
_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a",
                       "5": "s", "7": "t", "8": "b"})


def _level_token_variants(token: str) -> set:
    variants = {token, token.strip("0123456789"),
                token.translate(_LEET)}
    for _ in range(3):  # chained affixes: usdxauorigin
        added = set()
        for base in variants:
            for affix in _LEVEL_AFFIX:
                if base.startswith(affix) \
                        and len(base) > len(affix):
                    added.add(base[len(affix):])
                if base.endswith(affix) \
                        and len(base) > len(affix):
                    added.add(base[:-len(affix)])
        if added <= variants:
            break
        variants |= added
    variants.discard("")
    return variants


def _level_twin(levels: dict) -> bool:
    """True iff a levels key is a twin of an honest level name
    (or unreadable/flood beside the claim).  Honest names and
    plain junk labels are not twins: junk is the impl
    allowlist's to drop."""
    if len(levels) > 1024:
        return True  # flood: a twin must not hide past a cap
    for key in levels:
        if type(key) is not str or len(key) > 4096:
            return True  # unreadable key beside the claim
        label = unicodedata.normalize(
            "NFKC", str.__str__(key)).strip().casefold()
        if label in _LEVEL_NAMES:
            continue
        folded = unicodedata.normalize("NFKD", label).encode(
            "ascii", "ignore").decode("ascii")
        tokens = re.findall(r"[a-z0-9]+", folded)
        if not tokens:
            continue
        variants = [_level_token_variants(t) for t in tokens]
        # compact/respelled form, alone or with affix tokens:
        # impulseorigin, defendedswingusd, usd impulseorigin
        if any(v & _LEVEL_COMPACT for v in variants):
            return True
        # honest token sequence present but not the exact honest
        # label: extra affix tokens, digit/leet/currency dress,
        # or a separator respelling (impulse_origin)
        for seq in _LEVEL_SEQS:
            for i in range(len(tokens) - len(seq) + 1):
                if all(seq[j] in variants[i + j]
                       for j in range(len(seq))):
                    return True
    return False


def study_series(frame, kind: str, params: dict | None = None
                 ) -> dict | None:
    """study_series with impossible bars absent from the OUTPUT:
    an EMA that carries its last value across a corrupt bar still
    draws a point on that bar, so components are masked there."""
    # A descending/duplicated clock computes future bars into
    # the past (lookahead dressed as a study): absent.
    try:
        _attrs = frame.attrs if type(
            getattr(frame, "attrs", None)) is dict else {}
        if _dissent12(_attrs, ("gs_positions",), budget=1024) \
                or any(_twin_column12(str(c))
                       for c in list(frame.columns)[:64]):
            return None
        idx = frame.index
        if len(idx) > 1 and (not idx.is_monotonic_increasing
                             or idx.has_duplicates
                             or bool(idx.isna().any())):
            return None
        if isinstance(idx, pd.DatetimeIndex) and len(idx) \
                and idx[-1].timestamp() > time.time() + 2 * 86400:
            return None  # future bars are not a live study
    except Exception:  # noqa: BLE001
        return None
    if params is not None and _dissent15(
            params, ("period", "mult", "fast", "slow",
                     "levels"), budget=4096):
        return None  # dissent/twin beside the study claim
    if type(params).__name__ in ("mappingproxy", "ChainMap"):
        # container stored params: plain snapshot of the
        # stored layers (shadowed dissent already refused)
        layers = [dict(params)] if type(
            params).__name__ == "mappingproxy" else [
                dict(layer) for layer in
                vars(params).get("maps", [])
                if isinstance(layer, dict)]
        params = {}
        for layer in layers:
            for _k, _v in layer.items():
                params.setdefault(_k, _v)
    if type(params) is dict and type(
            params.get("levels")) is dict and _level_twin(
            params["levels"]):
        return None  # twin of an honest level name (chart12a);
        # junk labels are dropped by the impl allowlist (chart8a)
    out = _study_series_impl(frame, kind, params)
    if not out or not isinstance(frame, pd.DataFrame):
        return out
    if all(not np.isfinite(np.asarray(v, dtype=float)).any()
           for v in out.values()):
        # an all-NaN component set claimed a drawn study
        # that never computed (warmup longer than the frame)
        return None
    sound = _sound_mask(frame)
    if sound is None:
        return out
    mask = sound.to_numpy(dtype=bool)
    if mask.all():
        return out
    return {k: np.where(mask, np.asarray(v, dtype=float), np.nan)
            for k, v in out.items()}
