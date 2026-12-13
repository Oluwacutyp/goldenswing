"""Imbalance (FVG) deep mining — Phase B measurements on 2y GC=F H1.

Mined claims under test (see experiments/IMBALANCE.md, Phase A):
  1. MAGNET: unfilled FVGs get revisited ("price returns to fill inefficiency").
  2. CE: on return, the 50% midline (consequent encroachment) holds better
     than the gap edge (IOFED).
  3. IFVG: a body-close through the gap inverts it; continuation follows in
     the inversion direction.
  4. STACKING: legs with 2+ stacked FVGs make stronger entry zones.

All geometry is recomputed causally from bars.  FVG rule (repo's):
bullish FVG is known at the close of bar t when low[t] > high[t-2];
the gap is (high[t-2], low[t]).  Bearish mirrors.
Mitigation (reader's rule): bullish dies on any low[j] <= bottom for
j in (created_at, upto].  Inversion: close[j] < bottom (body close
through) — a strict subset of mitigations.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from ..backtest.data import load_gold_h1
from ..backtest.harness import COST_PER_OZ
from ._guard import bar_finite, clean_rs, dir_ok, fin, idx_ok, pos

STOP_BUFFER_ATR = 0.25
MIN_RISK_ATR = 0.25
MAX_RISK_ATR = 4.0
TRADE_HORIZON = 72


@dataclass
class Gap:
    """One 3-candle imbalance, fully described for causal replays."""

    direction: int          # +1 bullish (BISI) | -1 bearish (SIBI)
    top: float
    bottom: float
    created_at: int         # index of candle t (the third candle)
    size: float             # top - bottom
    atr_at: float
    disp_body_ratio: float  # body/range of the displacement candle (t-1)
    disp_vol_pct: float     # tick-volume percentile of candle t-1 (0-1)
    daily_bias: int         # completed-D1 bias sign at creation (+1/-1/0)

    @property
    def mid(self) -> float:
        return 0.5 * (self.top + self.bottom)


@dataclass
class GapLife:
    """What happened to a gap after creation (all bars > created_at)."""

    gap: Gap
    end_index: int | None        # first bar ending the gap's active life
    end_kind: str | None         # 'wick' | 'inversion' | None (survived)
    first_touch_index: int | None  # first bar touching the gap zone


def detect_gaps(df: pd.DataFrame) -> list[Gap]:
    """Every 3-candle FVG on the series, with context.  Causal by
    construction: gap at t uses only bars <= t."""
    try:
        o = df["open"].to_numpy(dtype=float)
        h = df["high"].to_numpy(dtype=float)
        l = df["low"].to_numpy(dtype=float)
        c = df["close"].to_numpy(dtype=float)
        v = (df["volume"].to_numpy(dtype=float)
             if "volume" in df.columns else np.zeros(len(df)))
    except (KeyError, TypeError, ValueError):
        return []
    n = len(df)
    atr = _atr(h, l, c, 14)
    # rolling volume percentile of the displacement candle: rank of v[t-1]
    # within the trailing 100 bars.
    gaps: list[Gap] = []
    for t in range(2, n):
        if not all(pos(o[k]) is not None and pos(h[k]) is not None
                   and pos(l[k]) is not None and pos(c[k]) is not None
                   and h[k] >= l[k] for k in (t - 2, t - 1, t)):
            continue
        bull = l[t] > h[t - 2] and l[t] > l[t - 1]
        bear = h[t] < l[t - 2] and h[t] < h[t - 1]
        if not (bull or bear):
            continue
        d = 1 if bull else -1
        if d == 1:
            top, bottom = l[t], h[t - 2]
        else:
            top, bottom = l[t - 2], h[t]
        if top <= bottom:
            continue
        size = top - bottom
        body = abs(c[t - 1] - o[t - 1])
        rng = h[t - 1] - l[t - 1]
        body_ratio = body / rng if rng > 0 else 0.0
        lo = max(0, t - 100)
        win = v[lo:t]
        win = win[np.isfinite(win) & (win >= 0)]
        if fin(v[t - 1]) is None or v[t - 1] < 0 or len(win) == 0:
            vol_pct = float("nan")
        else:
            vol_pct = float(np.searchsorted(np.sort(win), v[t - 1])
                            / len(win))
        gaps.append(Gap(direction=d, top=top, bottom=bottom, created_at=t,
                        size=size, atr_at=atr[t],
                        disp_body_ratio=body_ratio, disp_vol_pct=vol_pct,
                        daily_bias=_daily_bias(c, t)))
    return gaps


def replay_lives(df: pd.DataFrame, gaps: list[Gap],
                 max_age: int = 240) -> list[GapLife]:
    """For each gap, find first touch, and the first bar ending its life
    (wick touch vs body-close inversion), within max_age bars."""
    try:
        o = df["open"].to_numpy(dtype=float)
        h = df["high"].to_numpy(dtype=float)
        l = df["low"].to_numpy(dtype=float)
        c = df["close"].to_numpy(dtype=float)
    except (KeyError, TypeError, ValueError):
        return []
    n = len(df)
    if fin(max_age) is None or max_age < 0:
        max_age = 0
    lives: list[GapLife] = []
    for g in gaps:
        if not dir_ok(g.direction) or pos(g.top) is None \
                or pos(g.bottom) is None or g.top <= g.bottom \
                or not idx_ok(g.created_at, n):
            lives.append(GapLife(gap=g, end_index=None, end_kind=None,
                                 first_touch_index=None))
            continue
        first_touch = None
        end_index = None
        end_kind = None
        stop = min(n - 1, g.created_at + max_age)
        for j in range(g.created_at + 1, stop + 1):
            if not bar_finite(o, h, l, c, j):
                continue
            touched = (l[j] <= g.bottom) if g.direction == 1 else (h[j] >= g.top)
            if touched and first_touch is None:
                first_touch = j
                inverted = (c[j] < g.bottom) if g.direction == 1 else (c[j] > g.top)
                end_index = j
                end_kind = "inversion" if inverted else "wick"
                break
        lives.append(GapLife(gap=g, end_index=end_index, end_kind=end_kind,
                             first_touch_index=first_touch))
    return lives


# ------------------------------------------------------------ test 1: magnet
def magnet_stats(lives: list[GapLife]) -> dict:
    """Fill (revisit) rate by age, size, and leg context."""
    out: dict = {}
    ages = [12, 24, 48, 72, 168]
    for a in ages:
        hit = sum(1 for lf in lives
                  if lf.first_touch_index is not None
                  and lf.first_touch_index - lf.gap.created_at <= a)
        out[f"fill_within_{a}"] = (hit, len(lives), hit / len(lives) if lives else 0.0)
    # size terciles (gap / ATR)
    ratios = np.array([
        lf.gap.size / lf.gap.atr_at
        if pos(lf.gap.size) is not None and pos(lf.gap.atr_at) is not None
        else np.nan for lf in lives], dtype=float)
    finite_ratios = ratios[np.isfinite(ratios)]
    if len(finite_ratios):
        q1, q2 = np.quantile(finite_ratios, [1 / 3, 2 / 3])
        for name, sel in (("small", ratios <= q1),
                          ("mid", (ratios > q1) & (ratios <= q2)),
                          ("large", ratios > q2)):
            sub = [lf for lf, s in zip(lives, sel) if s]
            hit = sum(1 for lf in sub if lf.first_touch_index is not None)
            out[f"size_{name}"] = (hit, len(sub), hit / len(sub) if sub else 0.0)
    # leg context: gap direction vs daily bias
    for name, pred in (("with_bias", lambda g: g.daily_bias == g.direction),
                       ("against_bias", lambda g: g.daily_bias == -g.direction),
                       ("no_bias", lambda g: g.daily_bias == 0)):
        sub = [lf for lf in lives if dir_ok(lf.gap.direction)
               and lf.gap.daily_bias in (-1, 0, 1) and pred(lf.gap)]
        hit = sum(1 for lf in sub if lf.first_touch_index is not None)
        out[f"ctx_{name}"] = (hit, len(sub), hit / len(sub) if sub else 0.0)
    return out


def placebo_stats(df: pd.DataFrame, gaps: list[Gap], seed: int = 7) -> dict:
    """Control: same-size zones placed at random bars AT THE SAME DISTANCE
    from price as the real gaps (a gap sits away from price after
    displacement — a zone centered on the close would touch trivially).
    For each real gap we record its signed distance from the close to the
    near edge; the placebo replays that distance at a random bar."""
    rng = np.random.default_rng(seed)
    try:
        o = df["open"].to_numpy(dtype=float)
        h = df["high"].to_numpy(dtype=float)
        l = df["low"].to_numpy(dtype=float)
        c = df["close"].to_numpy(dtype=float)
    except (KeyError, TypeError, ValueError):
        return {f"placebo_fill_within_{a}": (0, 0, float("nan"))
                for a in (24, 72, 168)}
    n = len(df)
    out: dict = {}
    for a in (24, 72, 168):
        hit = 0
        m = 0
        for g in gaps:
            if n - a - 1 <= 2 or not dir_ok(g.direction) \
                    or pos(g.top) is None or pos(g.bottom) is None \
                    or pos(g.size) is None \
                    or not idx_ok(g.created_at, n) \
                    or pos(c[g.created_at]) is None:
                continue
            t = int(rng.integers(2, n - a - 1))
            if pos(c[t]) is None:
                continue
            # real gap's signed distance from close to near edge
            near = g.bottom if g.direction == 1 else g.top
            dist = near - c[g.created_at]
            half = g.size / 2
            center = c[t] + dist
            lo, hi = center - half, center + half
            seg_l = l[t + 1:t + 1 + a]
            seg_h = h[t + 1:t + 1 + a]
            seg_l = seg_l[np.isfinite(seg_l) & (seg_l > 0)]
            seg_h = seg_h[np.isfinite(seg_h) & (seg_h > 0)]
            touched = (np.any(seg_l <= lo) if g.direction == 1
                       else np.any(seg_h >= hi))
            hit += int(touched)
            m += 1
        out[f"placebo_fill_within_{a}"] = (
            hit, m, hit / m if m else float("nan"))
    return out


# ------------------------------------------------- test 2: CE vs edge entry
@dataclass
class EntryResult:
    entry_kind: str       # 'mid' | 'edge'
    direction: int
    r_mult: float
    won: bool
    bounced_1r: bool      # reached +1R before -1R


def ce_vs_edge(df: pd.DataFrame, lives: list[GapLife],
               atr: np.ndarray) -> list[EntryResult]:
    """At the FIRST touch of an unfilled gap, enter at midline vs edge.
    Stop beyond the far edge + 0.25 ATR buffer; fixed 2R target; stop
    wins ties; $0.45/oz cost.  Only gaps whose first touch is a wick
    touch (not an inversion) qualify — an inversion is a different
    trade (test 3)."""
    try:
        o = df["open"].to_numpy(dtype=float)
        h = df["high"].to_numpy(dtype=float)
        l = df["low"].to_numpy(dtype=float)
        c = df["close"].to_numpy(dtype=float)
    except (KeyError, TypeError, ValueError):
        return []
    n = len(df)
    results: list[EntryResult] = []
    for lf in lives:
        g = lf.gap
        if lf.end_kind != "wick" or lf.first_touch_index is None:
            continue
        t = lf.first_touch_index
        if not dir_ok(g.direction) or pos(g.top) is None \
                or pos(g.bottom) is None or g.top <= g.bottom \
                or not idx_ok(t, min(n, len(atr))) \
                or pos(atr[t]) is None:
            continue
        buf = STOP_BUFFER_ATR * atr[t]
        if g.direction == 1:
            entries = {"mid": g.mid, "edge": g.bottom}
            # far edge for a long pullback entry is BELOW the gap;
            # g.top + buf sat above entry and clamped every trade
            # to an instant -1R.
            stop = g.bottom - buf
        else:
            entries = {"mid": g.mid, "edge": g.top}
            stop = g.top + buf
        for kind, entry in entries.items():
            risk = (entry - stop) * g.direction
            if fin(risk) is None or risk <= 0 or not (
                    MIN_RISK_ATR * atr[t] <= risk
                    <= MAX_RISK_ATR * atr[t]):
                continue
            tp = entry + 2 * risk * g.direction
            res = _walk_trade(o, h, l, t, entry, stop, tp, g.direction,
                              risk, c=c)
            if fin(res[0]) is None:
                continue
            results.append(EntryResult(entry_kind=kind, direction=g.direction,
                                       r_mult=res[0], won=res[0] > 0,
                                       bounced_1r=res[1]))
    return results


def _walk_trade(o, h, l, t, entry, stop, tp, direction, risk, c=None):
    """Walk bars t+1.. for first touch of stop/tp.  Returns (R, hit_1r).

    Degenerate geometry refuses as (nan, False) — never a clamped
    stop fabricating -1R.  Timeout marks at the last valid close.
    """
    if not dir_ok(direction) or pos(entry) is None or pos(stop) is None \
            or pos(tp) is None or pos(risk) is None \
            or not idx_ok(t, min(len(o), len(h), len(l))) \
            or (entry - stop) * direction <= 0 \
            or (tp - entry) * direction <= 0:
        return float("nan"), False
    cost_r = COST_PER_OZ / risk
    hit_1r = False
    last_close = None
    for j in range(t + 1, min(len(o), t + 1 + TRADE_HORIZON)):
        if pos(h[j]) is None or pos(l[j]) is None or h[j] < l[j]:
            continue
        if c is not None and j < len(c) and pos(c[j]) is not None:
            last_close = float(c[j])
        lo, hi = l[j], h[j]
        if direction == 1:
            stop_hit, tp_hit = lo <= stop, hi >= tp
            r1_hit = hi >= entry + risk
        else:
            stop_hit, tp_hit = hi >= stop, lo <= tp
            r1_hit = lo <= entry - risk
        hit_1r = hit_1r or r1_hit
        if stop_hit:                    # stop wins ties
            return -1.0 - cost_r, hit_1r
        if tp_hit:
            return 2.0 - cost_r, hit_1r
    if last_close is None:
        return float("nan"), hit_1r
    return direction * (last_close - entry) / risk - cost_r, hit_1r


# ------------------------------------------------------------ test 3: IFVG
def ifvg_drift(df: pd.DataFrame, lives: list[GapLife]) -> dict:
    """After a body-close inversion, measure drift in the inversion
    direction over 12/24/48 bars vs the all-bar base rate."""
    try:
        c = df["close"].to_numpy(dtype=float)
        atr = _atr(df["high"].to_numpy(dtype=float),
                   df["low"].to_numpy(dtype=float), c, 14)
    except (KeyError, TypeError, ValueError):
        return {"n_inversions": 0}
    n = len(df)
    inv = [(lf.end_index, -lf.gap.direction) for lf in lives
           if lf.end_kind == "inversion"
           and dir_ok(lf.gap.direction)
           and idx_ok(lf.end_index, n)]
    out: dict = {"n_inversions": len(inv)}
    for horizon in (12, 24, 48):
        ds = []
        for idx, d in inv:
            if idx + horizon >= n:
                continue
            if pos(atr[idx]) is None or pos(c[idx]) is None \
                    or pos(c[idx + horizon]) is None:
                continue
            move = (c[idx + horizon] - c[idx]) * d
            ds.append(move / atr[idx])
        # base rate: same-horizon drift of all bars, signed randomly is
        # meaningless — use absolute comparison: mean drift magnitude of
        # a random direction vs the inversion direction.
        base = []
        for idx in range(100, n - horizon, 7):
            if pos(atr[idx]) is None or pos(c[idx]) is None \
                    or pos(c[idx + horizon]) is None:
                continue
            base.append(abs(c[idx + horizon] - c[idx]) / atr[idx])
        out[f"h{horizon}"] = {
            "n": len(ds),
            "mean_drift_atr": float(np.mean(ds)) if ds else 0.0,
            "hit_rate": float(np.mean([x > 0 for x in ds])) if ds else 0.0,
            "base_abs_drift_atr": float(np.mean(base)) if base else 0.0,
        }
    return out


# ---------------------------------------------------------- test 4: stacking
def stacking_stats(df: pd.DataFrame, gaps: list[Gap],
                   lives: list[GapLife]) -> dict:
    """Legs with 2+ overlapping same-direction gaps vs single gaps:
    when price first returns to the zone, does it hold (wick touch,
    not inversion) more often?"""
    by_life = {id(lf.gap): lf for lf in lives}
    out: dict = {}
    for g in gaps:
        if not dir_ok(g.direction) or pos(g.top) is None \
                or pos(g.bottom) is None or g.top <= g.bottom \
                or fin(g.created_at) is None:
            continue
        # stacked = another same-direction gap whose zone overlaps, created
        # within 24 bars before
        stacked = any(
            dir_ok(o.direction) and pos(o.top) is not None
            and pos(o.bottom) is not None and o.top > o.bottom
            and fin(o.created_at) is not None
            and o.direction == g.direction and o.created_at < g.created_at
            and o.created_at >= g.created_at - 24
            and not (o.top < g.bottom or o.bottom > g.top)
            for o in gaps)
        lf = by_life.get(id(g))
        if lf is None or lf.end_kind is None:
            continue
        key = "stacked" if stacked else "single"
        b = out.setdefault(key, {"n": 0, "holds": 0})
        b["n"] += 1
        b["holds"] += 1 if lf.end_kind == "wick" else 0
    for k, b in out.items():
        b["hold_rate"] = b["holds"] / b["n"] if b["n"] else 0.0
    return out


# --------------------------------------------------------------- internals
def _atr(h, l, c, period=14):
    """Wilder ATR; corrupt bars absent (carry last honest value,
    nan before the seed completes).  Short frames never crash."""
    h = np.asarray(h, dtype=float)
    l = np.asarray(l, dtype=float)
    c = np.asarray(c, dtype=float)
    n = min(len(h), len(l), len(c))
    out = np.full(n, np.nan)
    if fin(period) is None or period < 1:
        return out
    period = int(period)
    seed: list[float] = []
    cur: float | None = None
    for i in range(n):
        if pos(h[i]) is None or pos(l[i]) is None or pos(c[i]) is None \
                or h[i] < max(l[i], c[i]) or l[i] > c[i]:
            if cur is not None:
                out[i] = cur
            continue
        if i == 0:
            tr = h[i] - l[i]
        elif pos(c[i - 1]) is None:
            if cur is not None:
                out[i] = cur
            continue
        else:
            tr = max(h[i] - l[i], abs(h[i] - c[i - 1]),
                     abs(l[i] - c[i - 1]))
        if fin(tr) is None or tr < 0:
            if cur is not None:
                out[i] = cur
            continue
        if cur is None:
            seed.append(float(tr))
            if len(seed) == period:
                cur = float(np.mean(seed))
                out[i] = cur
        else:
            cur = (cur * (period - 1) + tr) / period
            out[i] = cur
    return out

def _daily_bias(c: np.ndarray, t: int) -> int:
    """Sign of the last completed daily candle's direction, approximated
    from 24-bar blocks.  Coarse but causal."""
    if not idx_ok(t, len(c)) or t < 48:
        return 0
    day_open = pos(c[t - 24])
    day_close = pos(c[t - 1])
    if day_open is None or day_close is None:
        return 0
    if day_close > day_open * 1.0005:
        return 1
    if day_close < day_open * 0.9995:
        return -1
    return 0


def summarize(entries: list[EntryResult]) -> dict:
    out: dict = {}
    for kind in ("mid", "edge"):
        sub = [e for e in entries if e.entry_kind == kind
               and fin(e.r_mult) is not None]
        rs = clean_rs([e.r_mult for e in sub])
        out[kind] = {
            "n": len(sub),
            "avg_r": float(np.mean(rs)) if rs else float("nan"),
            "win_rate": (float(np.mean([r > 0 for r in rs]))
                         if rs else float("nan")),
            "bounce_1r": (float(np.mean([e.bounced_1r for e in sub]))
                          if sub else float("nan")),
        }
    return out
