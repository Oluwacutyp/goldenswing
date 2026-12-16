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

import math
from dataclasses import dataclass, replace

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
    if not _frame_sound(df):
        return np.zeros(len(df) if isinstance(df, pd.DataFrame)
                        else 0)
    return _canonical_atr_series(df["high"], df["low"], df["close"], n)


def _frame_sound(df) -> bool:
    """A real OHLC frame: no duplicate columns (a respelled /
    doubled ``low`` is not a price series), numeric dtypes only
    (string/bool prices are corrupt reads, never coerced), and a
    monotonic timestamp index when one is claimed (a reversed
    index reads row order as time backwards; exact duplicate
    rows in real exports keep position identity)."""
    if not isinstance(df, pd.DataFrame) \
            or df.columns.has_duplicates \
            or not {"high", "low", "close"} <= set(df.columns):
        return False
    if isinstance(df.index, pd.DatetimeIndex) \
            and not df.index.is_monotonic_increasing:
        return False
    return all(df[name].dtype.kind in "fiu"
               for name in ("high", "low", "close"))


def _exact_int(v) -> int | None:
    if isinstance(v, bool) or not isinstance(
            v, (int, np.integer)):
        return None
    return int(v)


def _exact_price(v) -> float | None:
    if isinstance(v, bool) or not isinstance(
            v, (int, float, np.integer, np.floating)):
        return None
    f = float(v)            # captured once
    return f if math.isfinite(f) and f > 0 else None


def detect_h4_supports(h4_df: pd.DataFrame,
                       swing_n: int = SWING_N,
                       touch_tol_atr: float = TOUCH_TOL_ATR) -> list[SupportLevel]:
    """All confirmed H4 support levels in the frame, in bar order.

    A level is a confirmed swing low (lowest low of ``swing_n``
    bars on each side).  ``tests`` counts later H4 bars whose low
    came within ``touch_tol_atr`` of the level and closed above it
    (a respected level).  Pure: no I/O, no state.
    """
    swing_n = _exact_int(swing_n)
    if swing_n is None or not 1 <= swing_n <= 10 ** 6 \
            or not _frame_sound(h4_df) \
            or len(h4_df) < 2 * swing_n + 1:
        return []
    lows = np.asarray(h4_df["low"], dtype=float)
    closes = np.asarray(h4_df["close"], dtype=float)
    highs = np.asarray(h4_df["high"], dtype=float)
    # Corrupt bars are no evidence: a NaN/inf/non-positive or
    # geometrically impossible price (high below low, close
    # outside its own bar) must never mint a support level.
    if not (np.isfinite(lows).all() and np.isfinite(closes).all()
            and np.isfinite(highs).all()
            and (lows > 0).all() and (closes > 0).all()
            and (highs > 0).all() and (highs >= lows).all()
            and (closes <= highs).all()
            and (closes >= lows).all()):
        return []
    tol_param = 0.0 if isinstance(touch_tol_atr, (int, float)) \
        and not isinstance(touch_tol_atr, bool) \
        and touch_tol_atr == 0 else _exact_price(touch_tol_atr)
    # An absurd tolerance counts every later bar as a test:
    # absent measurement (0), exactly as NaN already read.
    touch_tol_atr = tol_param if tol_param is not None \
        and tol_param <= 1.0 else 0.0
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
            if np.isfinite(atr_vals[i]) and atr_vals[i] > 0 else 0.0
        if not math.isfinite(tol):
            tol = 0.0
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
        # Own the frame: a caller mutating theirs afterwards
        # must not rewrite the bars these levels were read from.
        self.frame = h4_df.copy(deep=True) \
            if isinstance(h4_df, pd.DataFrame) else h4_df
        self.levels = detect_h4_supports(self.frame,
                                         swing_n=swing_n)
        self._atr_vals = atr(self.frame) if self.levels else None

    def _causal(self, level: SupportLevel,
                f_idx: int) -> SupportLevel:
        """A copy of ``level`` as knowable at ``f_idx``: tests
        count only bars closed by then (the stored count runs
        to the frame end — future knowledge in a replay), and
        mutating the answer cannot corrupt the prepared read."""
        tests, last = 0, -1
        if self._atr_vals is not None:
            lows = np.asarray(self.frame["low"], dtype=float)
            closes = np.asarray(self.frame["close"], dtype=float)
            a = self._atr_vals[level.bar_idx] \
                if level.bar_idx < len(self._atr_vals) else 0.0
            tol = TOUCH_TOL_ATR * a \
                if np.isfinite(a) and a > 0 else 0.0
            for j in range(level.first_seen,
                           min(f_idx, len(lows) - 1) + 1):
                if lows[j] <= level.price + tol \
                        and closes[j] > level.price:
                    tests += 1
                    last = j
        return replace(level, tests=tests, last_test_idx=last)

    def support_at_or_below(self, price: float,
                            f_idx: int) -> SupportLevel | None:
        """The nearest support at or below ``price`` that was usable
        by H4 bar ``f_idx`` (its pivot confirmed: first_seen <=
        f_idx).  None when no level qualifies."""
        price, f_idx = _exact_price(price), _exact_int(f_idx)
        if price is None or f_idx is None or f_idx < 0:
            return None
        best: SupportLevel | None = None
        for level in self.levels:
            if level.first_seen > f_idx:
                continue
            if level.price > price:
                continue
            if best is None or level.price > best.price:
                best = level
        return self._causal(best, f_idx) if best else None

    def nearest_support(self, price: float,
                        f_idx: int) -> SupportLevel | None:
        """The nearest support to ``price`` (either side) that was
        usable by H4 bar ``f_idx``.  None when no level qualifies."""
        price, f_idx = _exact_price(price), _exact_int(f_idx)
        if price is None or f_idx is None or f_idx < 0:
            return None
        best: SupportLevel | None = None
        for level in self.levels:
            if level.first_seen > f_idx:
                continue
            if best is None or abs(level.price - price) < \
                    abs(best.price - price):
                best = level
        return self._causal(best, f_idx) if best else None
