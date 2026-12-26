"""Big-move labels for the forecaster — horizon-general (Phase 6.5).

Definition (per bar ``t``, reference = close[t], scale = ATR(t)):

- ``y_up[t] = 1`` iff, within bars ``t+1 .. t+horizon``, the running
  favourable excursion (high - close[t]) reaches ``fav_mult`` x ATR
  BEFORE the running adverse excursion (close[t] - low) reaches
  ``adv_mult`` x ATR.
- ``y_dn[t]`` is the mirror image.
- If neither barrier resolves inside the window, both labels are 0
  ("no clean big move").
- If both barriers are touched in the SAME bar, the ADVERSE barrier
  wins (the same conservative convention as the backtest harness:
  "stop wins ties") — so a bar whose range spans both levels resolves
  to 0 for that direction.
- ``y_up`` and ``y_dn`` are mutually exclusive by construction: the
  first of the two adverse barriers to be touched kills the opposite
  direction's label.
- Bars without a FULL window ahead of them (``t + horizon > n - 1``)
  or with a non-positive/non-finite ATR get NaN labels — unknown,
  never silently 0.

The label at ``t`` uses only bars ``> t`` for the OUTCOME and only
ATR(t) (known at ``t``) for the scale.  Training folds purge any
sample whose label window overlaps the test window (see
walkforward.py) — that embargo is what keeps the future outcome of a
training row from leaking into a test bar's past.

Horizons (Phase 6.5 — the owner's "not limited to 3 days"): the
Phase-6 definition is the 72-bar row of ``HORIZON_SPECS`` and is
reproduced EXACTLY by the defaults below (``HORIZON`` / ``FAV_MULT``
/ ``ADV_MULT`` are kept as the legacy names other modules import).
Barrier multiples grow with the horizon: a longer window gives price
more time to wander, so a "big move" on a 2-week clock must clear a
wider favourable barrier (and is allowed a wider adverse excursion
before it counts as killed) than one on a half-day clock.  The
fav:adv ratio stays 2:1 at every horizon — the house geometry.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from ._guard import (
    _numeric_array,
    bare_secret15,
    decoded_forms15,
    fin,
    forged_dissent15,
    forged_key15,
    frame_arrays,
    metric_norm,
    pos_int,
)

HORIZON = 72          # bars (~3 trading days of H1) — Phase-6 default
FAV_MULT = 2.0        # favourable excursion, in ATRs
ADV_MULT = 1.0        # adverse excursion, in ATRs


@dataclass(frozen=True)
class HorizonSpec:
    """One forecast horizon: window length + barrier geometry."""
    horizon: int        # bars ahead the label looks
    fav_mult: float     # favourable barrier, in ATRs
    adv_mult: float     # adverse barrier, in ATRs
    tag: str            # short label for alerts ("12h", "1d", ...)
    name: str           # human name ("half-day", "1 day", ...)


#: Every horizon the multi-horizon forecaster evaluates on H1.
#: fav/adv in ATRs — see the module docstring for the scaling logic.
HORIZON_SPECS: dict[int, HorizonSpec] = {
    12: HorizonSpec(12, 1.5, 0.75, "12h", "half-day"),
    24: HorizonSpec(24, 2.0, 1.0, "1d", "1 day"),
    72: HorizonSpec(72, 2.0, 1.0, "3d", "3 days"),
    168: HorizonSpec(168, 3.0, 1.5, "1w", "1 week"),
    360: HorizonSpec(360, 4.0, 2.0, "2w", "2 weeks"),
}

#: Horizons evaluated, shortest first.
HORIZONS: tuple[int, ...] = tuple(sorted(HORIZON_SPECS))

_FROZEN_SPECS = dict(HORIZON_SPECS)


def _splice_mask(close: np.ndarray, sound: np.ndarray) -> np.ndarray:
    """Foreign-scale splice segment bars (round11): gold never
    jumps 1.5x between adjacent H1 bars; a jump that size
    splits the tape and every segment but the longest is a
    foreign instrument spliced in, minting label wins."""
    mask = np.zeros(len(close), dtype=bool)
    ok = sound & np.isfinite(close) & (close > 0)
    idx = np.flatnonzero(ok)
    if len(idx) < 3:
        return mask
    vals = close[idx]
    ratio = vals[1:] / vals[:-1]
    jumps = np.flatnonzero((ratio > 1.5) | (ratio < 2.0 / 3.0))
    if not len(jumps):
        return mask
    bounds = np.concatenate([[0], jumps + 1, [len(idx)]])
    sizes = np.diff(bounds)
    home = int(np.argmax(sizes))
    for seg in range(len(sizes)):
        if seg != home:
            mask[idx[bounds[seg]:bounds[seg + 1]]] = True
    return mask


def spec_for(horizon: int) -> HorizonSpec:
    """The registered spec for ``horizon`` bars (KeyError if the
    horizon was never registered — unregistered horizons have no
    agreed barrier geometry and must not be labelled ad hoc).
    A bool/float/str horizon is unregistered, not truncated."""
    h = pos_int(horizon)
    if h is None or h not in _FROZEN_SPECS \
            or HORIZON_SPECS != _FROZEN_SPECS:
        # Never carry a huge-int/Decimal horizon in the
        # exception: str(exc) crashed on the digit limit
        # instead of naming the refusal (round12).  A
        # mutated spec table (round14 TOCTOU) is not the
        # registered geometry: loosened barriers minted
        # label wins no horizon ever stated.
        raise KeyError("unregistered horizon")
    return _FROZEN_SPECS[h]


def build_labels(df: pd.DataFrame, atr: np.ndarray,
                 horizon: int = HORIZON, fav_mult: float = FAV_MULT,
                 adv_mult: float = ADV_MULT) -> pd.DataFrame:
    """Return a frame indexed like ``df`` with float columns
    ``y_up`` / ``y_dn`` in {0.0, 1.0, NaN}.

    Degenerate geometry (non-positive horizon/multiples, an ATR
    array that does not align with the frame) labels NOTHING:
    every row is NaN-unknown, never a fabricated 0. A corrupt
    bar (non-finite / non-positive / inverted / body outside
    range) inside the outcome window makes the label unknown —
    an inf high must not mint a win and a NaN window must not
    mint a loss. The reference bar itself must be sound."""
    index = df.index if df is not None else pd.RangeIndex(0)
    n = len(index)
    y_up = np.full(n, np.nan)
    y_dn = np.full(n, np.nan)
    out = pd.DataFrame({"y_up": y_up, "y_dn": y_dn}, index=index)
    h = pos_int(horizon)

    def _fin_exact(value):
        # Fraction/Decimal hair (round14): a barrier a hair
        # past 2.0 rounded down to it in float64 and minted
        # the win at exactly 2 ATR.  One ulp toward the
        # exact value keeps the barrier honest.
        import math as _math
        from decimal import Decimal as _Dec
        from fractions import Fraction as _Frac
        got = fin(value)
        if got is not None and type(value) in (_Dec, _Frac):
            exact = _Frac(value)
            if exact > _Frac(got):
                return _math.nextafter(got, _math.inf)
            if exact < _Frac(got):
                return _math.nextafter(got, -_math.inf)
        return got

    fav, adv = _fin_exact(fav_mult), _fin_exact(adv_mult)
    from decimal import Decimal as _Dec2
    from fractions import Fraction as _Frac2
    fav_exact = _Frac2(fav_mult) if type(fav_mult) in (
        _Dec2, _Frac2) and fav is not None else None
    adv_exact = _Frac2(adv_mult) if type(adv_mult) in (
        _Dec2, _Frac2) and adv is not None else None
    # Geometry floors: registered specs run fav 1.5-4.0 /
    # adv 0.75-1.5 at the house 2:1.  An epsilon favourable
    # barrier against a huge adverse one minted a win on any
    # tick — a loosened label definition, not a big move.
    if h is None or fav is None or adv is None \
            or not 0.25 <= adv <= 4.0 \
            or not 0.5 <= fav <= 8.0 or fav <= adv:
        return out
    if type(df) is not pd.DataFrame:
        # Exact frame only (round7): a subclass flipping
        # index/columns between checks and reads labels a
        # different frame than it stated.
        return out
    # Dissent columns (round14): a future_close /
    # closing_price / bias column beside the exact OHLC is
    # a second statement of the bar/outcome the label read
    # dropped.  Honest volume/session/atr columns survive.
    for column in df.columns:
        if column in ("open", "high", "low", "close"):
            continue
        norm = metric_norm(column) or ""
        tokens = set()
        if type(column) is str:
            import re as _re
            tokens = set(_re.split(
                r"[^a-z0-9]+", column.lower())) - {""}
        _decoded_norms = {
            metric_norm(_d) or ""
            for _d in decoded_forms15(column)} \
            if type(column) is str else set()
        if norm in ("open", "high", "low", "close",
                    "closingprice", "closeprice", "bias",
                    "direction", "lean", "side", "signal",
                    "long", "short", "down", "up", "dn",
                    "bullish", "bearish") or tokens & {
                "future", "label", "target", "outcome"} or \
                forged_key15(column) or \
                bare_secret15(column) or _decoded_norms & {
                    "open", "high", "low", "close", "bias",
                    "direction", "down", "up", "future",
                    "label", "target", "outcome"}:
            return out
    for _ak, _av in getattr(df, "attrs", {}).items():
        if forged_dissent15(str(_ak), _av) or \
                bare_secret15(f"{_ak}={_av}"):
            return out
    # Unsorted/duplicate timestamps label from the past: the
    # window t+1..t+h is only forward if time is.  A numeric
    # index is a chronology claim too (round7): reversed
    # positions label from the past exactly as reversed
    # timestamps do.
    if isinstance(index, pd.DatetimeIndex) and (
            index.hasnans or not index.is_monotonic_increasing
            or not index.is_unique):
        return out
    if isinstance(index, pd.DatetimeIndex) and len(index) > 2:
        # Dense-copy tape (round9): the registered horizons
        # are H1-bar counts ("24" is the 1-day big move).
        # A 31-minute tape, an alternating tape whose median
        # dresses as H1 while a third of its bars are
        # 1-minute copies, and a monthly tape all mint
        # labels on a clock the horizon never named.
        gaps = np.diff(index.as_unit('ns').asi8) / 1e9
        median = float(np.median(gaps))
        if median < 3300.0 or median > 4 * 3600.0 \
                or float(np.mean(gaps < 3300.0)) > 0.02:
            return out
    if not isinstance(index, pd.DatetimeIndex) \
            and not (pd.api.types.is_numeric_dtype(
                index.dtype)
                and not pd.api.types.is_bool_dtype(
                    index.dtype)):
        # String/period/timedelta indexes (round10) state
        # no verifiable H1 chronology: reversed string
        # stamps labelled from the past.
        return out
    if pd.api.types.is_numeric_dtype(index.dtype) \
            and not pd.api.types.is_bool_dtype(index.dtype) \
            and len(index) > 1:
        vals = index.to_numpy(dtype=float)
        if not np.all(np.isfinite(vals)) \
                or not np.all(np.diff(vals) > 0):
            return out
    arrays, sound = frame_arrays(df)
    if arrays is None:
        return out
    # Bool/string ATR coerced under dtype=float (True->1.0,
    # "5"->5.0) and minted labels at a fabricated scale.
    # A stamped ATR series grades by its stamps (round9):
    # reversed stamps read positionally scaled every bar
    # by another bar's volatility.
    if type(atr) is pd.Series and not atr.index.equals(index):
        return out
    atr_arr = _numeric_array(atr)
    if atr_arr.shape != (n,):
        return out
    high, low, close = arrays["high"], arrays["low"], arrays["close"]
    _finite_close = close[np.isfinite(close)]
    if len(_finite_close):
        _med_close = float(np.median(_finite_close))
        if not 50.0 <= _med_close <= 20000.0:
            # Foreign-scale tape (EUR 1.08 / BTC 97000) under
            # gold identity minted label wins (round13).
            return out
    sound = sound & ~_splice_mask(close, sound)
    # Prefix count of corrupt bars: window (t, t+h] sound iff 0.
    corrupt = np.concatenate([[0], np.cumsum(~sound)])
    _future_cap = None
    if isinstance(index, pd.DatetimeIndex) and len(index):
        import datetime as _dt
        _future_cap = pd.Timestamp(
            _dt.datetime.now(_dt.timezone.utc)) \
            + pd.Timedelta(days=1)
    for t in range(n):
        if t + h > n - 1:
            break                      # no full window ahead: unknown
        if _future_cap is not None:
            _end = index[t + h]
            _end = _end if _end.tzinfo is not None \
                else _end.tz_localize("UTC")
            if _end > _future_cap:
                # Future tape (round10): the outcome window
                # has not happened; label unknown.
                continue
        a = atr_arr[t]
        if not np.isfinite(a) or a <= 0 or not sound[t]:
            continue
        # Epsilon/huge ATR (round7): a denormal ATR puts
        # both barriers on the reference tick and mints a
        # win on any uptick; an ATR dwarfing the price puts
        # barriers no bar can reach and fabricates 0/0
        # no-move.  Real H1 gold ATR is ~1e-3 of price;
        # outside [1e-7, 10] x reference the scale is
        # corrupt and the label is unknown.
        if a < close[t] * 1e-7 or a > close[t] * 10.0:
            continue
        if corrupt[t + h + 1] - corrupt[t + 1] > 0:
            continue                   # corrupt bar in window: unknown
        ref = close[t]
        up_fav = ref + fav * a
        up_adv = ref - adv * a
        dn_fav = ref - fav * a
        dn_adv = ref + adv * a
        if not all(np.isfinite(v) for v in
                   (up_fav, up_adv, dn_fav, dn_adv)):
            continue  # overflow barriers fabricate 0/0
        up: float | None = None
        dn: float | None = None
        for k in range(t + 1, t + h + 1):
            hh, ll = high[k], low[k]
            if fav_exact is not None or adv_exact is not None:
                # Exact excursion vs exact barrier: float
                # barrier arithmetic rounded the hair away.
                from fractions import Fraction as _F
                up_exc = _F(float(hh)) - _F(float(ref))
                dn_exc = _F(float(ref)) - _F(float(ll))
                scale = _F(float(a))
                fav_hit_up = up_exc >= (
                    fav_exact * scale if fav_exact is not None
                    else _F(fav) * scale)
                adv_hit_up = dn_exc >= (
                    adv_exact * scale if adv_exact is not None
                    else _F(adv) * scale)
                fav_hit_dn = dn_exc >= (
                    fav_exact * scale if fav_exact is not None
                    else _F(fav) * scale)
                adv_hit_dn = up_exc >= (
                    adv_exact * scale if adv_exact is not None
                    else _F(adv) * scale)
            else:
                fav_hit_up, adv_hit_up = hh >= up_fav, ll <= up_adv
                fav_hit_dn, adv_hit_dn = ll <= dn_fav, hh >= dn_adv
            if up is None:
                if adv_hit_up:
                    up = 0.0
                elif fav_hit_up:
                    up = 1.0
            if dn is None:
                if adv_hit_dn:
                    dn = 0.0
                elif fav_hit_dn:
                    dn = 1.0
            if up is not None and dn is not None:
                break
        y_up[t] = 0.0 if up is None else up
        y_dn[t] = 0.0 if dn is None else dn
    out["y_up"], out["y_dn"] = y_up, y_dn
    return out


def build_labels_for_horizon(df: pd.DataFrame, atr: np.ndarray,
                             horizon: int) -> pd.DataFrame:
    """Labels under the registered geometry for ``horizon`` bars."""
    spec = spec_for(horizon)
    return build_labels(df, atr, horizon=spec.horizon,
                        fav_mult=spec.fav_mult, adv_mult=spec.adv_mult)
