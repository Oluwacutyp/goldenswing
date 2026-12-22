"""The slice's MarketSituation, built from its own independent frames.

The vol family is defined on multi-timeframe corroboration: a coil
becomes a hypothesis only when ANOTHER timeframe's ATR state also
reads contracting (``live/situation.py``'s rule).  The slice has no
runner and no MarketSituation snapshot, but it HAS the independent
nine-timeframe frames — so this module builds the situation-shaped
dict the vol playbook reads (``set_situation``) from those frames,
using the situation's OWN definitions:

- ``volatility.atr_state``: ATR14 series (``live/atr_regime``),
  baseline = median of the last 100, ratio = current / baseline,
  "contracting" iff ratio < 0.75 (``ATR_CONTRACTING``); otherwise the
  verdict's regime, lowercased — exactly ``live/situation.py``'s
  rule, including its baseline > 0 guard.
- ``structure_phase``: the bedrock structure read,
  ``live/regime.classify_regime(frame).structure`` — the same read
  the situation uses for the formation timeframe's phase.

Nothing here is a new definition: the rule is the situation's, the
inputs are the slice's own closed-bars-only frames, and a missing
read is an honest None, never another timeframe's value.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from .data import (
    closed_bars,
    dropped_closed,
    exact_frame,
    feed_snapshot_id,
    finite_number,
    grid_defects,
    is_stale,
    plain_dict,
    plain_str,
    plain_tf,
    symbol_scale_ok,
    tape_coherent,
    to_utc,
)


def situation_from_slice(states: dict, frames: dict[str, pd.DataFrame],
                         as_of: pd.Timestamp) -> dict:
    """The situation-shaped dict for the slice's as_of, built from
    the slice's own frames.  ``states`` is accepted for signature
    parity with the evaluation (the per-TF reads come from the
    frames, the same source the situation's bedrock reads use)."""
    # Live modules are imported here, not at module import time:
    # the intelligence package must not pull the live package's
    # import graph into every reader import.
    from ..live.atr_regime import atr_regime
    from ..live.atr_regime import wilder_atr_series as atr_series
    from ..live.regime import ATR_CONTRACTING, classify_regime

    as_of = to_utc(as_of)
    per_tf: dict[str, dict] = {}
    frames = plain_dict(frames) or {}
    # Identical frame object under two clocks is one sample:
    # it cannot corroborate itself across timeframes
    # (intel8b aliased agreement).
    aliased = set()
    seen_ids = {}
    seen_content = []
    for tf_key, raw_frame in frames.items():
        plain_key = plain_tf(tf_key)
        if plain_key is None:
            continue
        if id(raw_frame) in seen_ids:
            aliased.add(plain_key)
            aliased.add(seen_ids[id(raw_frame)])
        else:
            seen_ids[id(raw_frame)] = plain_key
        # Identical content (a copy) under two clocks is the
        # same one sample (intel9b): genuine clocks never
        # carry byte-identical bars on identical stamps.
        if exact_frame(raw_frame) and len(raw_frame):
            for other_tf, other in seen_content:
                try:
                    same = raw_frame.equals(other)
                    if not same and len(raw_frame) == len(other) \
                            and raw_frame.index.equals(
                                other.index):
                        # Epsilon-perturbed copy: the same
                        # bars wearing 1e-9 of noise are one
                        # sample, never corroboration
                        # (reader11c).
                        cols = ["open", "high", "low", "close"]
                        if all(c in raw_frame.columns
                               and c in other.columns
                               for c in cols):
                            same = bool(np.allclose(
                                raw_frame[cols].to_numpy(
                                    dtype=float),
                                other[cols].to_numpy(dtype=float),
                                rtol=0, atol=1e-6,
                                equal_nan=False))
                except Exception:  # noqa: BLE001 - junk absent
                    same = False
                if same:
                    aliased.add(plain_key)
                    aliased.add(other_tf)
            seen_content.append((plain_key, raw_frame))
    for tf, raw in frames.items():
        # Unknown TF is absent — it never disables the closed-bar
        # filter and reads future bars.
        tf = plain_tf(tf)
        if tf is None:
            continue
        frame = closed_bars(raw, tf, as_of)
        absent = {"volatility": {"atr": 0.0, "atr_ratio": None,
                                 "atr_state": None},
                  "structure_phase": None}
        if tf in aliased:
            per_tf[tf] = {**absent, "data_quality": "gap"}
            continue
        if not len(frame):
            per_tf[tf] = {**absent, "data_quality": "missing"}
            continue
        if is_stale(frame.index[-1], tf, as_of):
            per_tf[tf] = {**absent, "data_quality": "stale"}
            continue
        _dropped, corrupt_recent = dropped_closed(
            raw, frame, tf, as_of)
        foreign = any(
            not symbol_scale_ok("XAUUSD", v)
            for c in ("open", "high", "low", "close")
            for v in frame[c].tolist()) \
            or not tape_coherent(frame, "XAUUSD")
        if len(frame) < 30 or grid_defects(frame, tf) \
                or corrupt_recent or foreign:
            # Too few bars, bars off/sparse on this clock's
            # grid, or a corrupt bar dropped in the recent
            # window (time compressed — a "contracting" read
            # across the drop is fabricated): absent, never
            # an "ok" read with a fabricated atr_state.  The
            # snapshot and playbook health already named this
            # gap; the situation must not dress it ok.
            per_tf[tf] = {**absent, "data_quality": "gap"}
            continue
        try:
            series = atr_series(frame).dropna()
            # Inf ATR (huge finite ranges) is absent, never
            # "contracting" via an inf/inf ratio.
            series = series[series.map(
                lambda v: finite_number(v) is not None)]
            baseline = (finite_number(series.tail(100).median())
                        if len(series) else None)
            atr = finite_number(series.iloc[-1]) if len(series) else None
        except Exception:  # noqa: BLE001
            # A reader exception is a gap, never an ok read
            # with absent fields dressed fresh (intel8b).
            per_tf[tf] = {**absent, "data_quality": "gap"}
            continue
        atr_state = None
        ratio = None
        if baseline is not None and baseline > 0 \
                and atr is not None and atr >= 0:
            verdict = atr_regime(atr, baseline)
            # The ratio is atr/baseline arithmetic, never the
            # verdict's claim: a forged/flipping verdict ratio
            # (-5, inf) minted "contracting" from nothing, and
            # an arbitrary regime string serialized as a state
            # (intel7a).  The verdict only names the regime
            # band, from its exact vocabulary; its unmeasured
            # shape (ratio None) stays absent.
            claimed = finite_number(verdict.get("ratio")) \
                if isinstance(verdict, dict) else None
            if claimed is not None:
                ratio = finite_number(atr / baseline)
            if ratio is not None and ratio < ATR_CONTRACTING:
                atr_state = "contracting"
            elif ratio is not None:
                regime = plain_str(verdict.get("regime")) \
                    if isinstance(verdict, dict) else None
                regime = regime.lower() if regime else None
                atr_state = regime if regime in (
                    "normal", "elevated", "high", "extreme") else None
                if atr_state is None:
                    ratio = None
                    atr = None
            else:
                atr = None
        try:
            # Plain underlying: a lying str claiming another
            # phase serializes as what it is (intel7a).
            phase = plain_str(classify_regime(frame).structure)
        except Exception:  # noqa: BLE001
            per_tf[tf] = {**absent, "data_quality": "gap"}
            continue
        if phase not in ("uptrend", "downtrend", "range", "unclear"):
            phase = None
        per_tf[tf] = {
            "volatility": {"atr": atr if atr is not None else 0.0,
                           "atr_ratio": ratio,
                           "atr_state": atr_state},
            "structure_phase": phase,
            "data_quality": "ok",
        }
    return {"situation_id": feed_snapshot_id(as_of),
            "created_at": as_of.isoformat(), "per_tf": per_tf}
