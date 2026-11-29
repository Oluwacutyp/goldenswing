"""Regime classification (D1 bias + H1 stack + H1 trend).

Reads the regime: STRONG_BULL / BULL_LEAN / STRONG_BEAR / BEAR_LEAN /
CHOP. The router that used to live here — the regime table, the
signal gate, the strict post-filter — was removed (survey finding
3.3): zero callers anywhere in the package, no import of this module
at all, so the table (including its CHOP min_score=100.0 "impossible"
stand-aside) gated nothing. What remains is the classification
itself, kept as a spare; the live path's regime brain is the bedrock
classifier in goldenswing/live/regime.py.
"""
from __future__ import annotations

from enum import Enum

from ..reader.state import MarketState


class Regime(Enum):
    """Market regime from HTF + H1 alignment."""
    STRONG_BULL = "strong_bull"    # D1 bull + H1 bull stack: longs, aggressive
    BULL_LEAN = "bull_lean"        # leaning bull: longs, selective
    STRONG_BEAR = "strong_bear"    # D1 bear + H1 bear stack: shorts, aggressive
    BEAR_LEAN = "bear_lean"        # leaning bear: shorts, selective
    CHOP = "chop"                  # no edge: stand aside


def classify_regime(s: MarketState) -> Regime:
    """Classify the market regime from HTF bias and H1 structure.

    Strong trend needs alignment: D1 bias + H1 EMA stack + H1 trend
    all pointing the same way. Anything less is a lean or chop.
    """
    d1 = s.daily_bias  # 1 bull, -1 bear, 0 neutral
    stack = s.ema_stack  # 1 bull stack, -1 bear stack, 0 mixed
    trend = s.trend  # "up", "down", "range"

    # strong bull: everything aligned
    if d1 == 1 and stack == 1 and trend == "up":
        return Regime.STRONG_BULL
    # strong bear: everything aligned
    if d1 == -1 and stack == -1 and trend == "down":
        return Regime.STRONG_BEAR

    # bull lean: D1 bull + (stack or trend bullish)
    if d1 == 1 and (stack == 1 or trend == "up"):
        return Regime.BULL_LEAN
    # bear lean: D1 bear + (stack or trend bearish)
    if d1 == -1 and (stack == -1 or trend == "down"):
        return Regime.BEAR_LEAN

    # H1-only trends without D1 support are leans
    if stack == 1 and trend == "up":
        return Regime.BULL_LEAN
    if stack == -1 and trend == "down":
        return Regime.BEAR_LEAN

    return Regime.CHOP
