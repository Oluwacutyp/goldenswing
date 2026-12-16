"""Volume features from MT5 bars — the old bots' usage, not new logic.

The owner's previous bots used bar ``volume`` (MT5 ``tick_volume``)
three ways, and this module implements exactly those three:

- ``volume_ratio`` — last bar's volume / 20-bar mean volume
  (``rolling(20).mean().iloc[-1]``, mean INCLUDING the last bar,
  the way the old bots computed it).  ``last < avg`` read as weak
  confirmation; ``last > 2 * avg`` read as a volume surge.
- ``vol_z`` — ``(last - mean20) / std20`` of the same 20-bar window.
- ``vwap`` / ``obv`` — volume-weighted average price and on-balance
  volume over the window (``cumsum(close*volume)/cumsum(volume)`` and
  ``cumsum(sign(close.diff) * volume)``).

Volume is CONFIRMATION CONTEXT, never a gate: the features ride on
the hierarchy verdict as ``verdict["volume"]``, and
:func:`volume_bonus` turns the ratio into the old bots' bounded
confirmation score (``clip((ratio - 1) / 2, -0.5, 0.5)``) for the
confluence scorer.  Nothing here blocks a signal — hard veto stays
OFF, and a missing/zero volume column degrades to "no volume
information", never to a fake block.

``real_volume`` (MT5's actual traded volume) is reported alongside
when the terminal provides it — for most metals symbols it is 0,
and ``real_volume_available`` says so plainly instead of letting a
caller mistake tick volume for real volume.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

#: Baseline window the old bots used for the volume mean / z-score.
VOLUME_BASELINE_BARS = 20

#: Ratio at/above which the old bots read a volume surge.
VOLUME_SURGE_RATIO = 2.0


def volume_features(frame: pd.DataFrame, *,
                    window: int = VOLUME_BASELINE_BARS) -> dict:
    """Volume features of the LAST (closed) bar of ``frame``.

    ``frame`` needs a ``volume`` column (MT5 ``tick_volume``) and may
    carry ``real_volume``.  Returns a JSON-safe dict; when the frame
    is too short or has no usable volume, ``volume_ratio`` is None
    and ``status`` says why — never a fabricated number.  A corrupt
    last bar (non-finite/negative volume) reads no volume, never
    the previous bar dressed as the last; corrupt bars inside the
    window void the read rather than silently dropping out of the
    mean (which would re-date every feature)."""
    out: dict = {
        "volume": None, "real_volume": None,
        "real_volume_available": False,
        "volume_mean20": None, "volume_ratio": None, "vol_z": None,
        "vwap": None, "obv": None,
        "volume_confirms": False, "volume_surge": False,
        "status": "no_volume",
    }
    if not isinstance(window, (int, np.integer)) \
            or isinstance(window, bool) or int(window) <= 0:
        return out
    if not isinstance(frame, pd.DataFrame) or len(frame) == 0 \
            or "volume" not in frame.columns \
            or frame.columns.duplicated().any() \
            or frame["volume"].dtype.kind not in "fiu":
        # String/bool volume is a corrupt read, never coerced
        # ("1000" fabricated a surge, True read as volume 1).
        return out
    if isinstance(frame.index, pd.DatetimeIndex):
        # Chronological, duplicate-free (keep-last): a reversed
        # frame's positional tail is its OLDEST bar, and a
        # re-delivered bar double-counted in the mean.  NaT
        # has no honest order — absent, as in volume_profile.
        if frame.index.hasnans:
            return out
        if not frame.index.is_monotonic_increasing:
            frame = frame.sort_index(kind="stable")
        if not frame.index.is_unique:
            frame = frame[~frame.index.duplicated(keep="last")]
        if len(frame) == 0:
            return out
    sub = frame.tail(int(window))
    try:
        volumes = sub["volume"].to_numpy(dtype=float)
    except (TypeError, ValueError):
        return out
    if volumes.ndim != 1 or len(volumes) == 0 \
            or not np.isfinite(volumes).all() \
            or (volumes < 0).any() \
            or float(volumes[-1]) <= 0:
        return out
    last = float(volumes[-1])
    mean = float(np.mean(volumes))
    std = float(np.std(volumes)) if len(volumes) > 1 else 0.0
    if not (math.isfinite(mean) and math.isfinite(std)) \
            or mean <= 0:
        return out
    out["volume"] = last
    out["volume_mean20"] = mean
    out["volume_ratio"] = last / mean
    out["vol_z"] = (last - mean) / std if std > 0 else 0.0
    if "close" in sub.columns \
            and sub["close"].dtype.kind in "fiu":
        try:
            closes = sub["close"].to_numpy(dtype=float)
        except (TypeError, ValueError):
            closes = np.zeros(0)
        if closes.ndim == 1 and len(closes) == len(volumes) \
                and np.isfinite(closes).all() \
                and (closes > 0).all() \
                and float(np.sum(volumes)) > 0:
            vwap = float(np.sum(closes * volumes)
                         / np.sum(volumes))
            diffs = np.diff(closes, prepend=closes[0])
            obv = float(np.sum(np.sign(diffs) * volumes))
            out["vwap"] = vwap if math.isfinite(vwap) else None
            out["obv"] = obv if math.isfinite(obv) else None
    if "real_volume" in sub.columns \
            and sub["real_volume"].dtype.kind in "fiu":
        try:
            real = sub["real_volume"].to_numpy(dtype=float)
        except (TypeError, ValueError):
            real = np.zeros(0)
        if real.ndim == 1 and len(real) == len(volumes) \
                and np.isfinite(real).all() \
                and (real >= 0).all() \
                and float(np.max(real)) > 0 \
                and float(real[-1]) >= 0:
            # The LAST bar's real volume, honestly: a corrupt
            # or absent last read is unavailable, not stale.
            out["real_volume_available"] = True
            out["real_volume"] = float(real[-1])
    ratio = out["volume_ratio"]
    if ratio is not None and math.isfinite(ratio):
        out["volume_confirms"] = ratio >= 1.0
        out["volume_surge"] = ratio >= VOLUME_SURGE_RATIO
        out["status"] = "ok"
    else:
        out["volume_ratio"] = None
    return out


def volume_bonus(volume: dict | None) -> tuple[float, str]:
    """Old bots' bounded volume confirmation score.

    ``clip((volume_ratio - 1) / 2, -0.5, 0.5)`` — at-average volume
    contributes 0, double-average volume contributes +0.5, zero
    volume contributes -0.5.  Returns ``(bonus, note)``; missing
    or corrupt volume returns ``(0.0, "")`` — no information, no
    penalty, and never a NaN bonus into the confluence score."""
    if not isinstance(volume, dict) or not volume:
        return 0.0, ""
    ratio = volume.get("volume_ratio")
    if isinstance(ratio, bool) or not isinstance(
            ratio, (int, float, np.integer, np.floating)):
        return 0.0, ""
    try:
        ratio = float(ratio)
    except (TypeError, ValueError, OverflowError):
        return 0.0, ""
    if not math.isfinite(ratio) or ratio < 0:
        return 0.0, ""
    bonus = float(np.clip((ratio - 1.0) / 2.0, -0.5, 0.5))
    return bonus, f"volume_ratio={ratio:.2f}"
