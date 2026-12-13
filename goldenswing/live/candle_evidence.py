"""Candlestick patterns as conviction evidence, per timeframe.

Measured 2026-12-12 on the real MT5 export (scripts/
candles_replay.py, record ~/workspace/gs-candles-verify/
LANE_RECORD.md).  Blanket candlestick confirmation is dead;
pattern value is sequence/context-specific AND timeframe-
specific — the same name earns on one clock and inverts on
another (tweezer_top earns M5/M15, inverts H1; hanging_man
earns M15, inverts H1).  Weights below are the measured
verdicts only: earners positive, inverts negative (the
pattern aligned with a setup argues AGAINST it), everything
else exactly absent — noise carries no weight.

Bias-context weights (HTF-bias decision bars, unified exits,
spread charged, non-overlap; earn = n>=30, delta>=+0.08R vs
baseline, both halves positive, aligned beats against):

- M5: three_white_soldiers +0.174R delta (n=78),
  tweezer_top +0.093 (n=532); inverts dark_cloud_cover
  -0.121, morning_star -0.118, tweezer_bottom -0.084,
  marubozu_bullish -0.080.
- M15: bearish_engulfing +0.300 (n=216), tweezer_top +0.221
  (n=175), hanging_man +0.160 (n=184); inverts
  tweezer_bottom -0.127, dragonfly_doji -0.093.
- H1: nothing earns; inverts bearish_harami -0.252,
  hanging_man -0.238, spinning_top_bullish -0.194,
  hammer -0.185, tweezer_top -0.131, doji -0.086.
- H4/D1: sample too thin on this export (baseline n=28/6) —
  no weights claimed.  Honest seam, not a verdict.

QM-touch weights (pattern completing at the touch bar vs all
touches, live exits): hammer +0.567R delta M5 (n=94) /
+0.818 M15 (n=21), shooting_star +0.733/+0.230, engulfing
aligned large-delta small-n (capped), harami aligned +0.36
M5; marubozu against the level -0.71/-0.58 exp (displacement
through the quasi level argues against the reversal).
"""
from __future__ import annotations

#: Signed evidence weight when the pattern aligns with the
#: setup direction, per entry timeframe.  Against-pattern
#: contributes -0.5x (asymmetry measured: against reads are
#: weaker than aligned reads).
BIAS_WEIGHTS: dict[str, dict[str, float]] = {
    "M5": {
        "three_white_soldiers": 0.35,
        "tweezer_top": 0.25,
        "dark_cloud_cover": -0.30,
        "morning_star": -0.30,
        "tweezer_bottom": -0.25,
        "marubozu_bullish": -0.20,
    },
    "M15": {
        "bearish_engulfing": 0.60,
        "tweezer_top": 0.45,
        "hanging_man": 0.30,
        "tweezer_bottom": -0.30,
        "dragonfly_doji": -0.25,
    },
    "H1": {
        "bearish_harami": -0.40,
        "hanging_man": -0.40,
        "spinning_top_bullish": -0.35,
        "hammer": -0.35,
        "tweezer_top": -0.25,
        "doji": -0.20,
    },
}

#: QM touch-bar weights (conviction units, checklist scale).
QM_WEIGHTS: dict[str, float] = {
    "hammer": 0.75,
    "shooting_star": 0.60,
    "bullish_engulfing": 0.75,
    "bearish_engulfing": 0.75,
    "bullish_harami": 0.40,
    "bearish_harami": 0.40,
    "dragonfly_doji": 0.40,
    "gravestone_doji": 0.30,
    "marubozu_bullish": -0.60,
    "marubozu_bearish": -0.60,
}


def candle_value(tf: str, patterns, direction: int):
    """(value, detail) in [-1, +1] for patterns completing on
    the current bar of timeframe ``tf`` vs a setup in
    ``direction``.  (0.0, "") when nothing measured speaks."""
    table = BIAS_WEIGHTS.get(str(tf).upper()) or {}
    if not table or not direction:
        return 0.0, ""
    total = 0.0
    parts = []
    for name, pdir in patterns:
        w = table.get(name)
        if w is None:
            continue
        if pdir == direction:
            total += w
            parts.append(f"{name} {w:+.2f}")
        elif pdir == -direction:
            total += -0.5 * w
            parts.append(f"{name} against {-0.5 * w:+.2f}")
        else:  # indecision read (doji): weight argues as-is
            total += w
            parts.append(f"{name} {w:+.2f}")
    if not parts:
        return 0.0, ""
    from ..finite import clamp_finite
    return clamp_finite(total, -1.0, 1.0, 0.0), ", ".join(parts)


def qm_candle_evidence(patterns, direction: int) -> dict:
    """Checklist-scale evidence dict for QM touch-bar patterns."""
    ev: dict[str, float] = {}
    for name, pdir in patterns:
        w = QM_WEIGHTS.get(name)
        if w is None:
            continue
        if pdir == direction:
            ev[f"candle:{name}"] = w
        elif pdir == -direction:
            # A measured-positive pattern against the trade, or
            # displacement (marubozu) through the level: both
            # argue against, at half / full weight resp.
            ev[f"candle:{name}:against"] = -0.5 * abs(w) \
                if w > 0 else w
    return ev
