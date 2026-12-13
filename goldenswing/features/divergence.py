"""RSI divergence detection — a new detector-level feature family.

Mined claim (TradingLab scalping video, user-mined 2026-10-11): RSI
divergence (price makes a new extreme, RSI doesn't) is an early sign of
a new move.  Regular divergence = reversal; hidden divergence =
continuation.  The video uses RSI(9) with auto-labelling; the reader
had RSI-based features (relstr) but NO divergence detection, so this
is a genuinely new family.

Strictly causal — every rule uses bars <= t only:

- RSI(period) is Wilder's, seeded on the first ``period`` deltas;
  rsi[t] uses closes <= t.  Warmup bars read 50.0 (neutral).
- Swing pivots are fractals with left=3, right=2: a pivot at bar i is
  CONFIRMED at bar i+2.  Nothing at bar t may use a pivot whose
  confirmation bar is > t.
- A divergence is complete when its second pivot confirms; it stays
  "active" for ``div_max_age`` bars after confirmation, then expires.

Four types (consecutive confirmed pivots of the same side):

  bull_reg  regular bullish:  price lower low,  RSI higher low   -> reversal up
  bear_reg  regular bearish:  price higher high, RSI lower high  -> reversal down
  bull_hid  hidden bullish:   price higher low,  RSI lower low   -> continuation up
  bear_hid  hidden bearish:   price lower high,  RSI higher high -> continuation down

Pre-committed rule set (not fitted): pivot separation 5..120 bars,
|dRSI| >= 2.0 points, max age 30 bars.  A sensitivity note on the dRSI
threshold lives in experiments/DIVERGENCE.md.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from .config import FeatureConfig


# ------------------------------------------------------------------ RSI

def rsi_wilder(close: np.ndarray, period: int) -> np.ndarray:
    """Wilder's RSI.  rsi[t] depends on closes <= t only; the first
    ``period`` bars read 50.0 (neutral warmup, never a signal)."""
    n = len(close)
    out = np.full(n, 50.0)
    if n <= period or period < 2:
        return out
    close = np.asarray(close, dtype=float)
    delta = np.diff(close)
    # a corrupt close is no evidence: its delta (and the next bar's,
    # measured off the corrupt print) contributes 0 instead of
    # NaN-poisoning the Wilder recursion for the rest of the series
    ok = np.isfinite(close) & (close > 0)
    delta = np.where(ok[1:] & ok[:-1], delta, 0.0)
    gain = np.clip(delta, 0.0, None)
    loss = np.clip(-delta, 0.0, None)
    ag = float(gain[:period].mean())
    al = float(loss[:period].mean())
    for t in range(period, n):
        if t > period:
            ag = (ag * (period - 1) + gain[t - 1]) / period
            al = (al * (period - 1) + loss[t - 1]) / period
        if al <= 0:
            rs = np.inf if ag > 0 else 1.0
        else:
            rs = ag / al
        out[t] = 100.0 - 100.0 / (1.0 + rs)
    return out


# ---------------------------------------------------------------- pivots

def fractal_pivots(high: np.ndarray, low: np.ndarray,
                   left: int = 3, right: int = 2
                   ) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """Fractal swing highs / lows as (pivot_index, confirmed_at) pairs.

    A swing high at i needs high[i] strictly above the ``left`` bars
    before it and at-or-above the ``right`` bars after it (ties break
    to the earlier bar, so equal highs never double-count).  The pivot
    is CONFIRMED at bar i + right — the first bar whose data completes
    the fractal.  Strictly causal by construction.
    """
    n = len(high)
    # negative confirmation lag would label a pivot known BEFORE it
    # printed — clamp, never look ahead
    left = max(0, int(left))
    right = max(0, int(right))
    highs: list[tuple[int, int]] = []
    lows: list[tuple[int, int]] = []
    if n - right <= left:
        return highs, lows
    high = np.asarray(high, dtype=float)
    low = np.asarray(low, dtype=float)
    # Vectorised window reads (perf3): the same comparisons the
    # per-bar loop made — centre strictly beyond every left bar,
    # at-or-beyond every right bar, whole window finite positive.
    # Max/min/comparison are exact; no float arithmetic is added.
    def _side_max(arr: np.ndarray, width: int, after: bool):
        """Per-centre extreme of the ``width`` bars on one side;
        -inf/+inf sentinel where the side is empty (vacuous)."""
        fill = -np.inf
        out = np.full(n, fill)
        if width == 0 or n < width:
            return out
        win = np.lib.stride_tricks.sliding_window_view(
            arr, width).max(axis=1)
        if after:      # centre i reads bars i+1..i+width
            out[:len(win) - 1] = win[1:]
        else:          # centre i reads bars i-width..i-1
            out[width:] = win[:-1] if len(win) > 1 else win[:0]
        return out

    def _side_min(arr: np.ndarray, width: int, after: bool):
        out = np.full(n, np.inf)
        if width == 0 or n < width:
            return out
        win = np.lib.stride_tricks.sliding_window_view(
            arr, width).min(axis=1)
        if after:
            out[:len(win) - 1] = win[1:]
        else:
            out[width:] = win[:-1] if len(win) > 1 else win[:0]
        return out

    # Whole-window soundness via prefix counts of sound bars.
    sound = (np.isfinite(high) & (high > 0)
             & np.isfinite(low) & (low > 0)).astype(np.int64)
    prefix = np.concatenate(([0], np.cumsum(sound)))
    centres = np.arange(left, n - right)
    width = left + right + 1
    ok = (prefix[centres + right + 1]
          - prefix[centres - left]) == width
    seg = slice(left, n - right)
    is_high = ok & (high[seg] > _side_max(high, left, False)[seg]) \
        & (high[seg] >= _side_max(high, right, True)[seg])
    is_low = ok & (low[seg] < _side_min(low, left, False)[seg]) \
        & (low[seg] <= _side_min(low, right, True)[seg])
    highs = [(int(i), int(i) + right) for i in centres[is_high]]
    lows = [(int(i), int(i) + right) for i in centres[is_low]]
    return highs, lows


# ------------------------------------------------------------- divergence

@dataclass(frozen=True)
class Divergence:
    """One completed divergence.  Everything about it was known no
    later than ``confirmed_at``."""
    kind: str              # bull_reg | bear_reg | bull_hid | bear_hid
    pivot_a: int
    pivot_b: int
    confirmed_at: int      # confirmation bar of the second pivot
    price_a: float
    price_b: float
    rsi_a: float
    rsi_b: float
    rsi_period: int

    @property
    def direction(self) -> int:
        return 1 if self.kind.startswith("bull") else -1

    @property
    def is_regular(self) -> bool:
        return self.kind.endswith("_reg")


@dataclass(frozen=True)
class DivergenceState:
    """Divergences active at one bar (confirmed, not yet expired),
    newest first."""
    divergences: tuple = field(default_factory=tuple)
    rsi_period: int = 14

    def of_kind(self, kind: str) -> "Divergence | None":
        for dv in self.divergences:
            if dv.kind == kind:
                return dv
        return None

    def aligned(self, d: int) -> "Divergence | None":
        """Newest active divergence pointing in direction d."""
        for dv in self.divergences:
            if dv.direction == d:
                return dv
        return None

    def opposing(self, d: int) -> "Divergence | None":
        for dv in self.divergences:
            if dv.direction == -d:
                return dv
        return None


def detect_divergences(high: np.ndarray, low: np.ndarray, rsi: np.ndarray,
                       rsi_period: int, left: int = 3, right: int = 2,
                       min_sep: int = 5, max_sep: int = 120,
                       min_drsi: float = 2.0) -> list[Divergence]:
    """All completed divergences on the series, sorted by confirmation
    bar.  Causal: a divergence appears only at its second pivot's
    confirmation bar."""
    if not np.isfinite(min_drsi) or min_drsi < 0:
        min_drsi = 2.0
    swing_highs, swing_lows = fractal_pivots(high, low, left, right)
    out: list[Divergence] = []
    for pivots, is_high in ((swing_highs, True), (swing_lows, False)):
        for (ia, _ca), (ib, cb) in zip(pivots, pivots[1:]):
            sep = ib - ia
            if sep < min_sep or sep > max_sep:
                continue
            pa = high[ia] if is_high else low[ia]
            pb = high[ib] if is_high else low[ib]
            ra, rb = float(rsi[ia]), float(rsi[ib])
            if not (np.isfinite(ra) and np.isfinite(rb)
                    and np.isfinite(pa) and pa > 0
                    and np.isfinite(pb) and pb > 0):
                continue
            if abs(rb - ra) < min_drsi:
                continue
            if is_high:
                if pb > pa and rb < ra:
                    kind = "bear_reg"
                elif pb < pa and rb > ra:
                    kind = "bear_hid"
                else:
                    continue
            else:
                if pb < pa and rb > ra:
                    kind = "bull_reg"
                elif pb > pa and rb < ra:
                    kind = "bull_hid"
                else:
                    continue
            out.append(Divergence(kind=kind, pivot_a=ia, pivot_b=ib,
                                  confirmed_at=cb, price_a=float(pa),
                                  price_b=float(pb), rsi_a=ra, rsi_b=rb,
                                  rsi_period=rsi_period))
    out.sort(key=lambda d: (d.confirmed_at, d.pivot_b))
    return out


def compute(df: pd.DataFrame, states, cfg: FeatureConfig,
            rsi_override: np.ndarray | None = None
            ) -> list[DivergenceState]:
    """Per-bar divergence state.  Pure function of bars <= t at every t.

    ``rsi_override`` is a TEST-ONLY injection point: a precomputed RSI
    array (same length as df) used instead of deriving RSI from closes,
    so fixtures can pin exact RSI values at pivot bars.  Production
    callers never pass it.
    """
    n = len(df)
    if len(states) != n:
        raise ValueError("states must align 1:1 with df bars")
    period = cfg.div_rsi_period
    if rsi_override is not None:
        rsi = np.asarray(rsi_override, dtype=float)
        if len(rsi) != n:
            raise ValueError("rsi_override must align 1:1 with df bars")
    from .common import ohlcv_arrays
    a = ohlcv_arrays(df)
    if rsi_override is None:
        rsi = rsi_wilder(a["close"], period)
    divs = detect_divergences(
        a["high"], a["low"],
        rsi, period, left=cfg.div_pivot_left, right=cfg.div_pivot_right,
        min_sep=cfg.div_min_sep, max_sep=cfg.div_max_sep,
        min_drsi=cfg.div_min_drsi)
    active: list[list[Divergence]] = [[] for _ in range(n)]
    for dv in divs:
        end = min(n, dv.confirmed_at + cfg.div_max_age + 1)
        for t in range(dv.confirmed_at, end):
            active[t].append(dv)
    return [DivergenceState(divergences=tuple(reversed(a)),
                            rsi_period=period)
            for a in active]
