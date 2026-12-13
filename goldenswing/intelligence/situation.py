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

from .data import TF_MINUTES, feed_snapshot_id, sound_bars, to_utc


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
    for tf, frame in (frames or {}).items():
        frame = sound_bars(frame)
        minutes = TF_MINUTES.get(tf)
        if minutes is not None and len(frame):
            frame = frame[frame.index
                          + pd.Timedelta(minutes=minutes) <= as_of]
        series = atr_series(frame).dropna()  # Wilder, current + baseline (one ruler)
        baseline = (float(series.tail(100).median())
                    if len(series) else 0.0)
        atr = float(series.iloc[-1]) if len(series) else 0.0
        atr_state = None
        ratio = None
        if baseline > 0:
            verdict = atr_regime(atr, baseline)
            ratio = verdict.get("ratio")
            if ratio is not None and ratio < ATR_CONTRACTING:
                atr_state = "contracting"
            else:
                atr_state = (str(verdict.get("regime") or "").lower()
                             or None)
        try:
            phase = classify_regime(frame).structure
        except Exception:  # noqa: BLE001 - absent read, not a crash
            phase = None
        per_tf[tf] = {
            "volatility": {"atr": atr, "atr_ratio": ratio,
                           "atr_state": atr_state},
            "structure_phase": phase,
        }
    return {"situation_id": feed_snapshot_id(as_of),
            "created_at": as_of.isoformat(), "per_tf": per_tf}
