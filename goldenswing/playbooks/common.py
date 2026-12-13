"""Shared exit discipline + validation summary for the new playbooks.

The new setups (V-reversal, retracement trap, inversion, order block,
killzone open) differ in ENTRY only.  Their exits are held constant,
exactly the exit discipline the FVG-limit A/B validation measured
(``scripts/test_fvg_entry_ab.py``): the entry variable is isolated, the
exit policy is not re-invented per setup.

- Stop: structural invalidation level +/- 0.25 ATR buffer.
- Target: 1.5R fixed.
- Invalidation: a close through the structural level exits
  immediately at that close (before the buffered stop — the
  invalidation level sits inside the stop, as in fvg_limit).
- Max hold: 48 H1 bars; unresolved trades are dropped, never booked.

Promotion doctrine (owner directive 2026-10-22 — this supersedes
the former backtest gate): backtests MAP where a setup historically
worked; they are evidence, never a binary kill/adopt gate.  A
playbook executes on the live DEMO when the owner says it executes,
and forward live-demo performance is the verdict.  The historical
bar below (full-window PF >= 1.10 AND total R > 0 AND >= 30 trades,
measured by ``scripts/validate_new_playbooks.py``) stays recorded
as the map's reference line: a playbook measured under it carries
that reading in its own file, honestly — failures included, never
relabeled.  The reading informs the owner; it does not gate the
``live`` flag.
"""
from __future__ import annotations

import numpy as np

#: Fixed target, in R (fvg_limit's validated exit).
TARGET_R = 1.5
#: Catastrophic backstop buffer beyond the structural level.
STOP_BUFFER_ATR = 0.25
#: Maximum hold after entry (dropped, as in the fvg_limit validation).
MAX_HOLD_BARS = 48
#: Wilder ATR window (canonical: ``goldenswing.live.atr``).
ATR_N = 14
#: Historical bar: profit factor reference line for validation maps.
MIN_PF = 1.10
#: Historical bar: minimum trade count (enough sample to mean anything).
MIN_TRADES = 30


def atr(high, low, close, i: int, n: int = ATR_N) -> float:
    """Wilder ATR(n) at closed bar ``i`` (0.0 when ``i < n - 1``).

    Canonical: ``goldenswing.live.atr.atr_at``.  Convenience only —
    O(i) per call; the engines hold a :class:`FrameAtr` instead.
    """
    from ..live.atr import atr_at as _atr_canonical
    return _atr_canonical(high, low, close, i, n)


def avg_body(close, open_, i: int, n: int = 20) -> float:
    """Mean absolute body over the n bars ending at i (exclusive of i)."""
    if i < 1:
        return 0.0
    c = np.asarray(close, dtype=float)
    o = np.asarray(open_, dtype=float)
    lo = max(0, i - n)
    return float(np.abs(c[lo:i] - o[lo:i]).mean()) if i > lo else 0.0


#: Median live spread, XAUUSDm (measured; scripts' SPREAD).
#: Bars are bid: entry pays ask, exit receives bid, so every
#: replayed outcome carries SPREAD/risk — live parity.
SPREAD = 0.24


def simulate_exit(direction: int, entry: float, stop: float,
                  invalidation: float, target: float,
                  o, h, l, c, start_idx: int,
                  max_hold: int = MAX_HOLD_BARS,
                  spread: float = SPREAD) -> tuple | None:
    """Walk-forward exit machine (fvg_limit semantics).

    From the bar AFTER ``start_idx``, in time order within
    each bar: intrabar stop/target first (stop wins a
    same-bar stop+target; a gap through either fills at the
    open), then the invalidation close (known only at bar
    end, so it never pre-empts an intrabar exit).  Every
    outcome is charged ``spread``/risk.  Returns
    ``(r_multiple, exit_idx, reason)`` or None when the
    trade is unresolved after ``max_hold`` bars (dropped,
    never booked).
    """
    if direction not in (1, -1):
        return None
    if not all(np.isfinite(v) for v in
               (entry, stop, invalidation, target, spread)):
        return None
    if spread < 0 or (target - entry) * direction <= 0:
        return None
    risk = (entry - stop) * direction
    if not np.isfinite(risk) or risk <= 0:
        return None
    cost_r = spread / risk
    n = len(c)
    for k in range(start_idx + 1, min(start_idx + max_hold + 1, n)):
        if direction == 1:
            if l[k] <= stop:
                fill = min(float(o[k]), stop)
                return (fill - entry) / risk - cost_r, k, "stop"
            if h[k] >= target:
                fill = max(float(o[k]), target)
                return (fill - entry) / risk - cost_r, k, "target"
            if c[k] < invalidation:
                return (c[k] - entry) / risk - cost_r, k, \
                    "invalidation"
        else:
            if h[k] >= stop:
                fill = max(float(o[k]), stop)
                return (entry - fill) / risk - cost_r, k, "stop"
            if l[k] <= target:
                fill = min(float(o[k]), target)
                return (entry - fill) / risk - cost_r, k, "target"
            if c[k] > invalidation:
                return (entry - c[k]) / risk - cost_r, k, \
                    "invalidation"
    return None


def summarize(r_multiples: list[float]) -> dict:
    """Backtest summary over a list of per-trade R multiples."""
    rs = [float(r) for r in r_multiples]
    n = len(rs)
    wins = [r for r in rs if r > 0]
    losses = [r for r in rs if r <= 0]
    gross_win = sum(wins)
    gross_loss = abs(sum(losses))
    pf = gross_win / gross_loss if gross_loss > 0 else float("inf")
    # Max drawdown in R (running-peak-to-trough on the equity curve).
    peak = 0.0
    dd = 0.0
    running = 0.0
    for r in rs:
        running += r
        peak = max(peak, running)
        dd = min(dd, running - peak)
    return {
        "trades": n,
        "wins": len(wins),
        "win_rate": len(wins) / n if n else 0.0,
        "total_r": sum(rs),
        "avg_r": sum(rs) / n if n else 0.0,
        "pf": pf,
        "max_dd_r": dd,
        "best_r": max(rs) if rs else 0.0,
        "worst_r": min(rs) if rs else 0.0,
    }


def confirmed_swings(high, low, up_to: int, n: int = 3,
                     lookback: int = 200
                     ) -> tuple[list[tuple[int, float]],
                                list[tuple[int, float]]]:
    """Confirmed fractal swings with last bar index <= ``up_to``.

    A bar ``i`` is a swing high iff ``high[i]`` is strictly greater
    than every other bar in ``[i-n, i+n]``; swing low is the mirror.
    A swing is CONFIRMED only once ``i + n`` bars have closed, so the
    caller passes ``up_to`` = the last bar that may contain a
    confirmed swing (``t - n`` for a live bar ``t``).  Pure function
    of closed bars — no state, no repainting: a confirmed swing never
    moves.  Returns ``(highs, lows)`` as ``(index, price)`` pairs.

    Only the last ``lookback`` bars are scanned: callers (trap, OB)
    only ever need recent swings, and a full rescan from bar 0 on
    every call would be O(n^2) over a 2-year frame.
    """
    if isinstance(n, bool) or isinstance(lookback, bool) \
            or isinstance(up_to, bool):
        return [], []
    try:
        n = int(n)
        lookback = int(lookback)
        up_to = int(up_to)
        h = np.asarray(high, dtype=float)
        l = np.asarray(low, dtype=float)
    except (TypeError, ValueError, OverflowError):
        return [], []
    if h.ndim != 1 or l.ndim != 1 or len(h) != len(l) \
            or n < 1 or lookback < 0:
        return [], []
    lo = max(n, up_to - lookback)
    hi = min(up_to, len(h) - n - 1)
    if hi < lo:
        return [], []
    # Vectorized (perf lane 2026-12-12): the same strict
    # comparisons against each of the n bars either side, as
    # shifted-array masks — exact float compares, identical set.
    # Degenerate bars mint nothing: centre finite positive, every
    # confirmation-window bar finite positive.
    core_h = h[lo:hi + 1]
    core_l = l[lo:hi + 1]
    hi_ok = np.isfinite(core_h) & (core_h > 0)
    lo_ok = np.isfinite(core_l) & (core_l > 0)
    for k in range(1, n + 1):
        hi_ok &= core_h > h[lo - k:hi + 1 - k]
        hi_ok &= core_h > h[lo + k:hi + 1 + k]
        hi_ok &= np.isfinite(h[lo - k:hi + 1 - k]) \
            & (h[lo - k:hi + 1 - k] > 0)
        hi_ok &= np.isfinite(h[lo + k:hi + 1 + k]) \
            & (h[lo + k:hi + 1 + k] > 0)
        lo_ok &= core_l < l[lo - k:hi + 1 - k]
        lo_ok &= core_l < l[lo + k:hi + 1 + k]
        lo_ok &= np.isfinite(l[lo - k:hi + 1 - k]) \
            & (l[lo - k:hi + 1 - k] > 0)
        lo_ok &= np.isfinite(l[lo + k:hi + 1 + k]) \
            & (l[lo + k:hi + 1 + k] > 0)
    highs = [(int(i + lo), float(h[i + lo]))
             for i in np.flatnonzero(hi_ok)]
    lows = [(int(i + lo), float(l[i + lo]))
            for i in np.flatnonzero(lo_ok)]
    return highs, lows


def promotion_verdict(summary: dict) -> tuple[bool, str]:
    """Historical-bar reading of a validation summary: does the
    measured window clear the reference bar (PF >= 1.10 AND total
    R > 0 AND >= 30 trades)?  A MAP reading, not a promotion gate —
    under the owner directive of 2026-10-22 the verdict on a
    playbook is its forward live-demo performance, decided by the
    owner; this function only reports where the historical
    measurement sits against the bar."""
    if summary["trades"] < MIN_TRADES:
        return False, (f"only {summary['trades']} trades "
                       f"(historical bar >= {MIN_TRADES})")
    if summary["total_r"] <= 0:
        return False, f"total R {summary['total_r']:+.1f} (bar > 0)"
    if summary["pf"] < MIN_PF:
        return False, f"PF {summary['pf']:.2f} (bar >= {MIN_PF})"
    return True, "clears the historical bar"


#: Geometry-floor legs (execution/geometry_floor.py — measured,
#: fail-closed, NOT loosened by producer-side repair): a setup
#: whose invalidation sits inside 0.50x ATR or whose first
#: target sits inside 1.00x ATR never becomes a TAKE.
FLOOR_MIN_INVALIDATION_ATR = 0.50
FLOOR_MIN_TARGET_ATR = 1.00
#: Farthest structural invalidation a floor repair may select,
#: in ATR.  Measured 2026-12-12 (scripts/floor_repair_replay.py,
#: real MT5 export, $0.24 spread, halves): cap 1.50 beats cap
#: 2.00 on expectancy for both wired producers (killzone_open
#: +0.395R n=189 vs +0.385R n=195; inversion +0.177R n=529 vs
#: +0.172R n=579) at a small total-R cost — the nearer
#: structural level is the thesis, the farther one is a
#: different trade.
STRUCTURAL_INVALIDATION_CAP_ATR = 1.50


def floor_aware_invalidation(high, low, entry: float,
                             direction: int, atr: float,
                             entry_bar: int,
                             extra_levels=()) -> float | None:
    """Nearest structural level behind ``entry`` that clears
    the geometry floor's invalidation leg.

    The candidate pool is confirmed fractal swings on the
    adverse side (confirmed by ``entry_bar`` — causal, no
    repainting) plus any playbook-structural ``extra_levels``
    (e.g. killzone's pre-range midpoint / opposite edge).
    Returns the nearest level whose distance sits in
    [0.50, 1.50]x ATR, or None when no structural level
    qualifies — the producer then abstains instead of emitting
    geometry the desk floor will refuse.  This selects among
    real levels; it never invents a price at the floor.
    """
    def _price(v):
        if isinstance(v, (bool, str, bytes)):
            return None
        try:
            out_v = float(v)
        except (TypeError, ValueError, OverflowError):
            return None
        return out_v if np.isfinite(out_v) and out_v > 0 else None

    entry_f = _price(entry)
    atr_f = _price(atr)
    d = direction if (not isinstance(direction, bool)
                      and isinstance(direction, (int, float))
                      and direction in (1, -1)) else 0
    if entry_f is None or atr_f is None or d == 0:
        return None
    if isinstance(entry_bar, bool) \
            or not isinstance(entry_bar, (int, float)) \
            or not np.isfinite(entry_bar) \
            or int(entry_bar) != entry_bar or entry_bar < 0:
        return None
    entry, atr, direction = entry_f, atr_f, int(d)
    highs, lows = confirmed_swings(high, low, int(entry_bar) - 3)
    if direction > 0:
        pool = [p for _i, p in lows if p < entry]
    else:
        pool = [p for _i, p in highs if p > entry]
    extra = extra_levels if isinstance(
        extra_levels, (list, tuple)) else []
    pool += [p for p in (_price(v) for v in extra)
             if p is not None and (entry - p) * direction > 0]
    for level in sorted(set(pool),
                        key=lambda p: (entry - p) * direction):
        dist_atr = (entry - level) * direction / atr
        if FLOOR_MIN_INVALIDATION_ATR <= dist_atr \
                <= STRUCTURAL_INVALIDATION_CAP_ATR:
            return float(level)
    return None
