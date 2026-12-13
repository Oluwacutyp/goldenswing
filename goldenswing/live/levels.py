"""H4 support levels — the formation half of the reference bot's
"Levels H4 SUP Buy M15" strategy (one of the six strategies of
GOLDHUNTER API | BLACK LABEL), built by the consolidated-desk lane
(owner order 2026-12-11).

A support level is a CONFIRMED H4 swing low (a fractal pivot: the
bar's low is the lowest of ``swing_n`` bars on each side — the same
confirmed-swing geometry the situation engine uses on the
formation clock, swing_n=3) that has since been respected: later H4
bars dipped to it and closed above it.

Causality: a level only EXISTS once its pivot is confirmed, i.e.
from ``bar_idx + swing_n`` onward.  ``PreparedLevels`` answers
only from H4 bars that had closed when the asking bar closed — a
level never appears before the market could have known it.

The M15 entry half lives in
:mod:`goldenswing.playbooks.levels_h4` (touch + close-above hold
on M15); this module is the pure H4 level read, no trading logic.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

#: Confirmed-swing geometry on the formation clock (the situation
#: engine's own swing_n).
SWING_N = 3
#: A later bar "tests" a level when its low comes within this
#: fraction of one H4 ATR(14) of the level and it closes above it.
TOUCH_TOL_ATR = 0.05
#: ATR length for the touch tolerance.
ATR_N = 14


@dataclass
class SupportLevel:
    """One confirmed H4 support level."""
    price: float
    bar_idx: int          # H4 index of the swing-low bar
    first_seen: int       # first H4 index the level was usable
    # (bar_idx + SWING_N, once the pivot is confirmed)
    tests: int = 0        # later H4 bars that touched and held
    last_test_idx: int = -1


def atr(df: pd.DataFrame, n: int = ATR_N) -> np.ndarray:
    """Wilder ATR(n) over the frame's high/low/close.

    Canonical: ``goldenswing.live.atr.atr_series`` (textbook seeding).
    The old EWM-seeded loop converged to it (< 3e-3 after bar 100);
    the canonical is kept so every consumer reads one ruler.
    """
    from .atr import atr_series as _canonical_atr_series
    return _canonical_atr_series(df["high"], df["low"], df["close"], n)


def detect_h4_supports(h4_df: pd.DataFrame,
                       swing_n: int = SWING_N,
                       touch_tol_atr: float = TOUCH_TOL_ATR) -> list[SupportLevel]:
    """All confirmed H4 support levels in the frame, in bar order.

    A level is a confirmed swing low (lowest low of ``swing_n``
    bars on each side).  ``tests`` counts later H4 bars whose low
    came within ``touch_tol_atr`` of the level and closed above it
    (a respected level).  Pure: no I/O, no state.
    """
    if h4_df is None or swing_n is None or swing_n < 1 \
            or len(h4_df) < 2 * swing_n + 1:
        return []
    if not {"high", "low", "close"} <= set(h4_df.columns):
        return []
    lows = np.asarray(h4_df["low"], dtype=float)
    closes = np.asarray(h4_df["close"], dtype=float)
    highs = np.asarray(h4_df["high"], dtype=float)
    # Corrupt bars are no evidence: a NaN/inf/non-positive price
    # must never mint a support level.
    if not (np.isfinite(lows).all() and np.isfinite(closes).all()
            and np.isfinite(highs).all()
            and (lows > 0).all() and (closes > 0).all()):
        return []
    if touch_tol_atr is None or not np.isfinite(touch_tol_atr) \
            or touch_tol_atr < 0:
        touch_tol_atr = 0.0
    atr_vals = atr(h4_df)
    levels: list[SupportLevel] = []
    for i in range(swing_n, len(lows) - swing_n):
        if lows[i] != np.min(lows[i - swing_n:i + swing_n + 1]):
            continue
        # Equal lows: keep only the FIRST bar of the equal run (an
        # equal low to the left means this bar is a repeat).
        if lows[i] == np.min(lows[i - swing_n:i]):
            continue
        level = SupportLevel(price=float(lows[i]), bar_idx=i,
                             first_seen=i + swing_n)
        tol = touch_tol_atr * atr_vals[i] \
            if atr_vals[i] > 0 else 0.0
        for j in range(i + swing_n, len(lows)):
            if lows[j] <= level.price + tol and closes[j] > level.price:
                level.tests += 1
                level.last_test_idx = j
        levels.append(level)
    return levels


class PreparedLevels:
    """The H4 level read for one scan: the frame + its levels,
    answered causally (only levels whose pivot had confirmed by
    the asking H4 bar)."""

    def __init__(self, h4_df: pd.DataFrame,
                 swing_n: int = SWING_N) -> None:
        self.frame = h4_df
        self.levels = detect_h4_supports(h4_df, swing_n=swing_n)

    def support_at_or_below(self, price: float,
                            f_idx: int) -> SupportLevel | None:
        """The nearest support at or below ``price`` that was usable
        by H4 bar ``f_idx`` (its pivot confirmed: first_seen <=
        f_idx).  None when no level qualifies."""
        if price is None or not np.isfinite(price) \
                or f_idx is None or not np.isfinite(f_idx):
            return None
        best: SupportLevel | None = None
        for level in self.levels:
            if level.first_seen > f_idx:
                continue
            if level.price > price:
                continue
            if best is None or level.price > best.price:
                best = level
        return best

    def nearest_support(self, price: float,
                        f_idx: int) -> SupportLevel | None:
        """The nearest support to ``price`` (either side) that was
        usable by H4 bar ``f_idx``.  None when no level qualifies."""
        if price is None or not np.isfinite(price) \
                or f_idx is None or not np.isfinite(f_idx):
            return None
        best: SupportLevel | None = None
        for level in self.levels:
            if level.first_seen > f_idx:
                continue
            if best is None or abs(level.price - price) < \
                    abs(best.price - price):
                best = level
        return best
