"""Volume character: relative volume, climax, dry-up, session VWAP.

GC=F volume is real COMEX futures volume for most bars; where the feed
has zeros/NaNs the features degrade — RVOL becomes NaN and
``available`` drops — rather than inventing numbers.  A series counts
as usable when at least half its bars carry positive finite volume.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from ..reader.session_timeframes import trading_day_ids
from .common import ohlcv_arrays, rolling_max, rolling_min
from .config import FeatureConfig
from .state import VolumeState


def _clock_state(df):
    """(superseded_mask, clock_ok): a re-delivered bar's
    earlier copy is superseded by its replacement
    (keep-last); an unsorted/NaT datetime clock has no
    honest order, so the read is absent, never positional
    history-as-current.  Undated frames keep the legacy
    positional read."""
    n = len(df)
    superseded = np.zeros(n, dtype=bool)
    if not isinstance(df.index, pd.DatetimeIndex):
        return superseded, True
    if df.index.hasnans or not df.index.is_monotonic_increasing:
        return superseded, False
    if not df.index.is_unique:
        superseded = df.index.duplicated(keep="last")
    return superseded, True


def volume_arrays(df: pd.DataFrame, cfg: FeatureConfig):
    """Return (rvol, vwap, available) arrays aligned to df.

    Shared with the footprints family (institutional climax checks and
    CTA VWAP-side persistence read the same series)."""
    if not isinstance(df, pd.DataFrame):
        return (np.full(0, np.nan), np.full(0, np.nan), False)
    a = ohlcv_arrays(df)
    vol = a["volume"]
    n = len(df)
    superseded, clock_ok = _clock_state(df)
    if not clock_ok:
        return (np.full(n, np.nan), np.full(n, np.nan), False)
    # cfg mutated past __post_init__ (window="20" crashed the
    # rolling mean) falls back to the field default.
    vol_window = getattr(cfg, "vol_window", 20)
    if isinstance(vol_window, bool) \
            or not isinstance(vol_window, int) \
            or not 1 <= vol_window <= 10 ** 7:
        vol_window = 20
    # Compute over the KEPT sequence and scatter back:
    # a superseded copy left in the rolling window would
    # shrink it by one real bar (duplicate-delivery
    # invariance is exact, not approximate).
    kept_mask = ~superseded
    vol = vol[kept_mask]
    finite_pos = np.isfinite(vol) & (vol > 0)
    kept = len(vol)
    available = bool(kept > 0
                     and finite_pos.sum() / kept >= 0.5)
    if not available:
        return (np.full(n, np.nan), np.full(n, np.nan), False)

    clean = np.where(finite_pos, vol, np.nan)
    mean_vol = pd.Series(clean).rolling(
        vol_window, min_periods=1).mean().to_numpy(dtype=float)
    with np.errstate(invalid="ignore", divide="ignore"):
        rvol = np.where(finite_pos & (mean_vol > 0), vol / mean_vol, np.nan)

    # Session VWAP on typical price, resetting at the 18:00 ET
    # trading-day reopen (UTC-midnight reset split the session
    # and flipped the VWAP side on 337/6,123 export bars);
    # zero-volume bars carried at the running VWAP (or the close
    # before any volume prints).
    tp = ((a["high"] + a["low"] + a["close"]) / 3.0)[kept_mask]
    close = a["close"][kept_mask]
    if isinstance(df.index, pd.DatetimeIndex):
        index = df.index[kept_mask]
    else:
        try:
            index = pd.to_datetime(df.index, utc=True,
                                   errors="coerce",
                                   format="mixed")
        except (TypeError, ValueError, OverflowError):
            index = None
        if index is not None and index.hasnans:
            index = None
    # A garbage clock is one undated session, never a crash
    # in the live scan (the engine fail-closes undated frames
    # upstream; direct callers get the same total contract).
    days = trading_day_ids(index) if index is not None \
        else np.zeros(kept, dtype=int)
    if len(days) != kept:
        days = np.zeros(kept, dtype=int)
    vwap = np.full(kept, np.nan)
    cum_pv = cum_v = 0.0
    cur_day = None
    last = float("nan")
    for t in range(kept):
        if days[t] != cur_day:
            cur_day = days[t]
            cum_pv = cum_v = 0.0
            last = float("nan")
        # a corrupt bar contributes nothing: tp NaN/inf used to
        # poison cum_pv for the rest of the session
        v = vol[t] if finite_pos[t] and np.isfinite(tp[t]) else 0.0
        cum_pv += tp[t] * v if v else 0.0
        cum_v += v
        if cum_v > 0:
            last = cum_pv / cum_v
        vwap[t] = last if np.isfinite(last) else close[t]
    if superseded.any():
        # Scatter back; the superseded copy is absent.
        rvol_full = np.full(n, np.nan)
        vwap_full = np.full(n, np.nan)
        rvol_full[kept_mask] = rvol
        vwap_full[kept_mask] = vwap
        return rvol_full, vwap_full, True
    return rvol, vwap, True


def compute(df: pd.DataFrame, states, cfg: FeatureConfig) -> list[VolumeState]:
    if not isinstance(df, pd.DataFrame):
        return []
    # Mutated/forged thresholds: a non-positive climax gate
    # (``rv >= 0``) made EVERY bar a climax; invalid reads
    # fall back to the defaults.  The dry gate at 0 is the
    # opposite shape (never dry), so it stays admissible.
    def _threshold(name, default, *, positive=False):
        v = getattr(cfg, name, default)
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return default
        v = float.__float__(v) if isinstance(v, float) \
            else float(int.__int__(v))
        ok = v > 0 if positive else v >= 0
        return v if math.isfinite(v) and ok else default

    climax_rvol = _threshold("vol_climax_rvol", 2.0,
                             positive=True)
    dry_rvol = _threshold("vol_dry_rvol", 0.6)
    a = ohlcv_arrays(df)
    high, low, close, open_ = a["high"], a["low"], a["close"], a["open"]
    n = len(df)
    rvol, vwap, available = volume_arrays(df, cfg)
    hi10 = rolling_max(high, 10)
    lo10 = rolling_min(low, 10)

    out: list[VolumeState] = []
    for t in range(n):
        if not a["valid"][t]:
            out.append(VolumeState(available=available))
            continue
        rv = float(rvol[t]) if np.isfinite(rvol[t]) else float("nan")
        climax = bool(available and np.isfinite(rv) and rv >= climax_rvol)
        reversal = 0
        if climax:
            rng = high[t] - low[t]
            pos = (close[t] - low[t]) / rng if rng > 0 else 0.5
            if low[t] <= lo10[t] and pos >= 0.6 and close[t] > open_[t]:
                reversal = 1        # climax low, buyers took the close
            elif high[t] >= hi10[t] and pos <= 0.4 and close[t] < open_[t]:
                reversal = -1
        out.append(VolumeState(
            available=available,
            rvol=rv,
            climax=climax,
            climax_reversal=reversal,
            dry_up=bool(available and np.isfinite(rv)
                        and rv <= dry_rvol),
            vwap=float(vwap[t]) if np.isfinite(vwap[t]) else float("nan"),
        ))
    return out
