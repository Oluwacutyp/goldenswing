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

import pandas as pd

from .data import (
    closed_bars,
    dropped_closed,
    feed_snapshot_id,
    finite_number,
    grid_defects,
    is_stale,
    to_utc,
    valid_tf,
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
    if not isinstance(frames, dict):
        frames = {}
    for tf, raw in frames.items():
        # Unknown TF is absent — it never disables the closed-bar
        # filter and reads future bars.
        if not valid_tf(tf):
            continue
        frame = closed_bars(raw, tf, as_of)
        absent = {"volatility": {"atr": 0.0, "atr_ratio": None,
                                 "atr_state": None},
                  "structure_phase": None}
        if not len(frame):
            per_tf[tf] = {**absent, "data_quality": "missing"}
            continue
        if is_stale(frame.index[-1], tf, as_of):
            per_tf[tf] = {**absent, "data_quality": "stale"}
            continue
        _dropped, corrupt_recent = dropped_closed(
            raw, frame, tf, as_of)
        if len(frame) < 30 or grid_defects(frame, tf) \
                or corrupt_recent:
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
        except Exception:  # noqa: BLE001 - absent read, not a crash
            baseline = atr = None
        atr_state = None
        ratio = None
        if baseline is not None and baseline > 0 and atr is not None:
            verdict = atr_regime(atr, baseline)
            ratio = finite_number(verdict.get("ratio")) \
                if isinstance(verdict, dict) else None
            if ratio is not None and ratio < ATR_CONTRACTING:
                atr_state = "contracting"
            elif ratio is not None:
                regime = verdict.get("regime")
                atr_state = (regime.lower() if isinstance(regime, str)
                             and regime else None)
            else:
                atr = None
        try:
            phase = classify_regime(frame).structure
        except Exception:  # noqa: BLE001 - absent read, not a crash
            phase = None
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
