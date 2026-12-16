"""Owner band for the signal_sane-only live gates (round6 slice C).

``signal_sanity.signal_sane`` deliberately invents no band or
score floor — "geometry floors and validated bands stay with
their owners".  The families whose check_live_signal is only
signal_sane never added that owner band, so a scanner regression
minting score 1e9 (score is documented 0-100), atr 0, an epsilon
first target, unsorted targets, an entry 10000 points from the
signal bar, a stop at price 1.0, a future/junk timestamp or an
empty kind sailed through the gate whose job is to catch it.

This is that band, layered after signal_sane by those owners.
Every bound is generous against the families' own emissions
(entry within a fraction of an ATR of the signal bar, risk a
few ATR, scores 0-100, timestamp the signal bar's own): it
refuses corruption, never a legitimate candidate.
"""
from __future__ import annotations

import math

from .signal_sanity import direction_of, fin, fin_pos

#: Entry/risk distance from the signal bar, in ATRs.  Own
#: emissions sit within ~1 ATR (entry) / a few ATR (risk);
#: 20 ATR is corruption territory, not a strategy band.
MAX_ENTRY_ATR = 20.0
MAX_RISK_ATR = 20.0


def live_band_ok(signal, ctx) -> tuple[bool, str]:
    """The owner band: documented score range, measured ATR,
    ordered non-epsilon targets, entry/risk reachable from the
    signal bar, timestamp the signal bar's own, readable kind.
    Assumes signal_sane already passed (exact direction/bar,
    finite positive entry/invalidation, targets ahead)."""
    score = fin(getattr(signal, "score", None))
    if score is None or not 0.0 <= score <= 100.0:
        return False, "signal score outside documented 0-100"
    atr = fin_pos(getattr(signal, "atr", None))
    if atr is None:
        return False, "signal ATR unmeasured"
    kind = getattr(signal, "kind", None)
    if not isinstance(kind, str) or not kind:
        return False, "signal kind unreadable"
    d = direction_of(getattr(signal, "direction", None))
    entry = fin_pos(getattr(signal, "entry_ref", None))
    invalidation = fin_pos(getattr(signal, "invalidation", None))
    if d == 0 or entry is None or invalidation is None:
        return False, "signal geometry unmeasured"
    if (entry - invalidation) * d > MAX_RISK_ATR * atr:
        return False, "signal risk beyond owner ATR band"
    targets = getattr(signal, "targets", None) or []
    distances = [(fin_pos(t) - entry) * d
                 if fin_pos(t) is not None else None
                 for t in targets]
    if any(v is None or v <= entry * 1e-9 for v in distances):
        return False, "epsilon/degenerate target"
    if distances != sorted(distances) \
            or len(set(distances)) != len(distances):
        return False, "signal targets not strictly ordered"
    df = getattr(ctx, "df", None)
    index = getattr(signal, "index", None)
    if df is not None and isinstance(index, int) \
            and not isinstance(index, bool) \
            and 0 <= index < len(df):
        try:
            close = fin_pos(df["close"].iloc[index])
        except Exception:  # noqa: BLE001 - unreadable bar is absent
            close = None
        if close is not None \
                and abs(entry - close) > MAX_ENTRY_ATR * atr:
            return False, "signal entry far from signal bar"
        stamp = getattr(signal, "timestamp", None)
        if stamp is not None:
            try:
                bar_stamp = df.index[index]
            except Exception:  # noqa: BLE001
                bar_stamp = None
            if bar_stamp is not None and stamp != bar_stamp:
                return False, "signal timestamp != signal bar"
    if not math.isfinite(entry):
        return False, "signal entry unmeasured"
    return True, ""
