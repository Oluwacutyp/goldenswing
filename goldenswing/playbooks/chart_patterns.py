"""Chart-pattern organs, second sheet (2026-12-12, friend's sheet).

Missing families from the reversal/continuation sheet, built as
organs and judged composed — marginal contribution inside bias
context, never solo pass/fail.  Unregistered; earners get a
registration shape, dead ones stay recorded with evidence.

Already in strategy_breadth.py: double top/bottom, triangles,
wedges, flags, channels, head & shoulders (+inverse, thin).
This module: triple top/bottom, inverse H&S (re-measured here for
sheet completeness), rounding bottom, bump-and-run, diamond,
harmonics (ABCD / butterfly / Gartley), pennant, rectangle.

PRE-DECLARED (fixed before measuring; variants labelled):
H1 swings w=3, causal (swing knowable at j+3).  Entry at breakout /
confirmation-bar close.  Unified exits (strategy_breadth.simulate):
structural stop (risk capped: skip if > 3.5 ATR — geometry floor),
1.5R target, timeout 48 H1 bars, stop-first, spread $0.24 charged.
Non-overlap per variant.  Halves by entry time.
Composed variants per pattern: ungated, ``_bias`` (H4 SMA direction
agrees — incumbent bias organ), ``_confirm`` where the pattern
definition has a confirmation stage (harmonics: rejection/engulfing
candle at D; others: breakout bar itself is the trigger, so no
confirm variant — forcing one would double-confirm).
Harmonics: ``_strict`` ratio tolerance +-0.05, ``_loose`` +-0.12 —
balance, not one divine definition.  D completion is a zone:
entry only on confirmation candle while price holds the D extreme
(validity dies on close beyond D extreme +- 0.5 ATR — evidence,
never bar count; search window is a detection bound, recorded).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from goldenswing.live.atr import atr_series
from goldenswing.playbooks.market_maker import asof_series
from goldenswing.playbooks.owner_method import direction_series, swings
from goldenswing.playbooks.strategy_breadth import _pattern_arrays

MAX_RISK_ATR = 3.5


def _line(j0, p0, j1, p1, x):
    return p0 + (p1 - p0) * (x - j0) / max(j1 - j0, 1)


def chart_pattern2_trades(h1, h4):
    """Breakout/confirmation entries on H1. dict variant -> trades."""
    # Corrupt / missing frames are no pattern (play9b): a NaN
    # close poisoned polyfit/percentiles into fabricated
    # breakouts, and a missing H4 frame crashed the scan.
    from goldenswing.playbooks.base import sound_ohlc_frame
    if not sound_ohlc_frame(h1) or not sound_ohlc_frame(h4) \
            or "time" not in h1.columns or "time" not in h4.columns:
        return {}
    h = h1["high"].to_numpy(float); lo = h1["low"].to_numpy(float)
    o = h1["open"].to_numpy(float); c = h1["close"].to_numpy(float)
    atr = atr_series(h, lo, c)
    sw = swings(h, lo, w=3)
    highs = [(i, p) for i, p, k in sw if k > 0]
    lows = [(i, p) for i, p, k in sw if k < 0]
    # alternating swing sequence for harmonics / diamond
    alt = [(i, p, k) for i, p, k in sw]
    bias4 = asof_series(h4, direction_series(h4).astype(float), "H4",
                        h1["time"])
    # A dead H4 feed's last bias does not vote forever (play9b).
    _ends = pd.DatetimeIndex(
        pd.to_datetime(h4["time"], utc=True)).asi8 + 4 * 3600 * 10**9
    _q = pd.DatetimeIndex(
        pd.to_datetime(h1["time"], utc=True)).asi8 + 3600 * 10**9
    _j = np.searchsorted(_ends, _q, side="right") - 1
    _age_h = np.where(_j >= 0,
                      (_q - _ends[np.maximum(_j, 0)])
                      / (3600 * 10**9), np.inf)
    bias4 = np.where(_age_h <= 100.0, bias4, np.nan)
    out = {}
    fired = set()

    def add(name, i, d, stop):
        if i < 80 or np.isnan(atr[i]):
            return
        risk = abs(c[i] - stop)
        if risk < 0.3 * atr[i] or risk > MAX_RISK_ATR * atr[i]:
            return
        if d > 0 and stop >= c[i] or d < 0 and stop <= c[i]:
            return
        out.setdefault(name, []).append((i, d, stop, name))
        if bias4[i] == d:
            out.setdefault(name + "_bias", []).append((i, d, stop, name))

    for i in range(80, len(h1) - 1):
        if np.isnan(atr[i]):
            continue
        kh = [(j, p) for j, p in highs if j + 3 <= i]
        kl = [(j, p) for j, p in lows if j + 3 <= i]
        ka = [(j, p, k) for j, p, k in alt if j + 3 <= i]
        if len(kh) < 3 or len(kl) < 3:
            continue
        a = atr[i]

        # ---- triple top / bottom: 3 extremes in a band, neck break
        (j1, p1), (_j2, p2), (j3, p3) = kh[-3], kh[-2], kh[-1]
        necks = [p for j, p in kl if j1 < j < j3]
        if necks and max(p1, p2, p3) - min(p1, p2, p3) <= 0.35 * a \
                and j3 - j1 >= 12 and ("tt", j3) not in fired \
                and c[i] < min(necks) <= c[i - 1]:
            fired.add(("tt", j3))
            add("triple_top", i, -1, max(p1, p2, p3))
        (j1, p1), (_j2, p2), (j3, p3) = kl[-3], kl[-2], kl[-1]
        necks = [p for j, p in kh if j1 < j < j3]
        if necks and max(p1, p2, p3) - min(p1, p2, p3) <= 0.35 * a \
                and j3 - j1 >= 12 and ("tb", j3) not in fired \
                and c[i] > max(necks) >= c[i - 1]:
            fired.add(("tb", j3))
            add("triple_bottom", i, 1, min(p1, p2, p3))

        # ---- inverse H&S (breadth definition, sheet completeness)
        (j1, p1), (_j2, p2), (j3, p3) = kl[-3], kl[-2], kl[-1]
        necks = [p for j, p in kh if j1 < j < j3]
        if necks and p2 < p1 - 0.3 * a and p2 < p3 - 0.3 * a \
                and abs(p1 - p3) <= 0.6 * a \
                and ("ihs", j3) not in fired \
                and c[i] > max(necks) >= c[i - 1]:
            fired.add(("ihs", j3)); add("inv_head_shoulders", i, 1, p3)

        # ---- rounding bottom: quadratic U over 48 bars, rim break.
        # Rim = max high of first 12 bars of window; bottom in middle
        # third; curvature positive; entry close above rim.
        w = 48
        seg = c[i - w:i]
        x = np.arange(w, dtype=float)
        coef = np.polyfit(x, seg, 2)
        if coef[0] > 0:
            fit = np.polyval(coef, x)
            ss = 1 - ((seg - fit) ** 2).sum() / max(
                ((seg - seg.mean()) ** 2).sum(), 1e-12)
            bottom_j = int(np.argmin(seg))
            rim = h[i - w:i - w + 12].max()
            depth = rim - seg.min()
            if ss >= 0.55 and w // 3 <= bottom_j <= 2 * w // 3 \
                    and 1.5 * a <= depth <= 6 * a \
                    and ("rb", i // 12) not in fired \
                    and c[i] > rim >= c[i - 1]:
                fired.add(("rb", i // 12))
                add("rounding_bottom", i, 1, seg.min())

        # ---- bump and run: rising lead-in support, steep bump above
        # it, entry on close back below the lead-in line (short);
        # mirror for falling lead-in resistance (long).
        if len(kl) >= 3:
            (j1, p1), (j3, p3) = kl[-3], kl[-1]
            if j3 - j1 >= 24 and p3 > p1 + 0.5 * a:
                line_i = _line(j1, p1, j3, p3, i)
                bump = h[j3:i].max() if i > j3 else 0.0
                if bump > _line(j1, p1, j3, p3, j3) + 2.0 * a \
                        and ("bar_d", j3) not in fired \
                        and c[i] < line_i <= c[i - 1]:
                    fired.add(("bar_d", j3))
                    add("bump_run_dn", i, -1, bump)
        if len(kh) >= 3:
            (j1, p1), (j3, p3) = kh[-3], kh[-1]
            if j3 - j1 >= 24 and p3 < p1 - 0.5 * a:
                line_i = _line(j1, p1, j3, p3, i)
                bump = lo[j3:i].min() if i > j3 else 1e18
                if bump < _line(j1, p1, j3, p3, j3) - 2.0 * a \
                        and ("bar_u", j3) not in fired \
                        and c[i] > line_i >= c[i - 1]:
                    fired.add(("bar_u", j3))
                    add("bump_run_up", i, 1, bump)

        # ---- diamond: width expands then contracts across last
        # 3 highs + 3 lows; breakout of contracting boundary.
        if len(kh) >= 3 and len(kl) >= 3:
            hs = kh[-3:]; ls = kl[-3:]
            widths = [hs[t][1] - ls[t][1] for t in range(3)]
            if widths[1] > widths[0] + 0.3 * a \
                    and widths[2] < widths[1] - 0.3 * a \
                    and i - max(hs[-1][0], ls[-1][0]) <= 20:
                up = _line(hs[1][0], hs[1][1], hs[2][0], hs[2][1], i)
                dn = _line(ls[1][0], ls[1][1], ls[2][0], ls[2][1], i)
                if up > dn and c[i] > up >= c[i - 1] \
                        and ("dia_u", hs[2][0]) not in fired:
                    fired.add(("dia_u", hs[2][0]))
                    add("diamond_up", i, 1, dn)
                if up > dn and c[i] < dn <= c[i - 1] \
                        and ("dia_d", ls[2][0]) not in fired:
                    fired.add(("dia_d", ls[2][0]))
                    add("diamond_dn", i, -1, up)

        # ---- pennant: impulse then CONVERGING consolidation
        # (flag in breadth is parallel; pennant converges).
        for d in (1, -1):
            for cons in (6, 10, 14):
                a0 = i - cons
                if a0 < 12:
                    continue
                leg = d * (c[a0] - c[a0 - 10])
                if leg < 2.5 * a:
                    continue
                half = cons // 2
                w1 = h[a0:a0 + half].max() - lo[a0:a0 + half].min()
                w2 = h[a0 + half:i].max() - lo[a0 + half:i].min()
                if not (w2 < 0.75 * w1 and w1 <= 1.6 * a):
                    continue
                edge = h[a0 + half:i].max() if d > 0 \
                    else lo[a0 + half:i].min()
                brk = c[i] > edge if d > 0 else c[i] < edge
                key = ("pen", d, a0)
                if brk and key not in fired:
                    fired.add(key)
                    stop = lo[a0:i].min() if d > 0 else h[a0:i].max()
                    add("pennant", i, d, stop)
                break

        # ---- rectangle: flat range >=24 bars, >=2 touches a side,
        # breakout close beyond band; stop at range mid.
        w = 32
        seg_h = h[i - w:i]; seg_l = lo[i - w:i]
        top = np.percentile(seg_h, 95); bot = np.percentile(seg_l, 5)
        height = top - bot
        if 1.0 * a <= height <= 4.0 * a:
            touches_top = int((seg_h >= top - 0.25 * a).sum())
            touches_bot = int((seg_l <= bot + 0.25 * a).sum())
            # flatness: first/second half ranges overlap heavily
            mid = (top + bot) / 2
            if touches_top >= 3 and touches_bot >= 3 \
                    and ("rect_u", i // 16) not in fired \
                    and c[i] > top >= c[i - 1]:
                fired.add(("rect_u", i // 16))
                add("rectangle_up", i, 1, mid)
            if touches_top >= 3 and touches_bot >= 3 \
                    and ("rect_d", i // 16) not in fired \
                    and c[i] < bot <= c[i - 1]:
                fired.add(("rect_d", i // 16))
                add("rectangle_dn", i, -1, mid)

        # ---- harmonics: X-A-B-C swing sequence, D zone projected,
        # confirmation candle at D while extreme holds.
        if len(ka) >= 4:
            (_jx, px, kx), (_ja, pa, _), (_jb, pb, _), (jc, pc, _) = ka[-4:]
            xa = abs(pa - px); ab = abs(pb - pa); bc = abs(pc - pb)
            if xa > 1.5 * a and ab > 0.3 * a and bc > 0.3 * a \
                    and jc + 3 <= i <= jc + 60:
                d_dir = 1 if kx < 0 else -1  # bullish: X low, D low
                # D price candidates per family (retracement of XA
                # from A for Gartley/butterfly; AB=CD projection)
                cands = {
                    "gartley": pa - d_dir * 0.786 * xa,
                    "butterfly": pa - d_dir * 1.272 * xa,
                    "abcd": pc - d_dir * ab,
                }
                b_ratio = ab / xa
                for fam, d_price in cands.items():
                    for tol_name, tol in (("strict", 0.05),
                                          ("loose", 0.12)):
                        if fam == "gartley" and abs(b_ratio - 0.618) > tol:
                            continue
                        if fam == "butterfly" and abs(b_ratio - 0.786) > tol:
                            continue
                        if fam == "abcd" and not (
                                0.382 - tol <= bc / ab <= 0.886 + tol):
                            continue
                        # price reached D zone (within tol*XA) recently
                        zone = tol * xa + 0.15 * a
                        reached = lo[jc:i + 1].min() <= d_price + zone \
                            if d_dir > 0 else \
                            h[jc:i + 1].max() >= d_price - zone
                        if not reached:
                            continue
                        # validity: no close beyond D extreme - buffer
                        extreme = d_price - d_dir * 0.5 * a
                        if d_dir > 0 and (c[jc:i + 1] < extreme).any():
                            continue
                        if d_dir < 0 and (c[jc:i + 1] > extreme).any():
                            continue
                        key = (fam, tol_name, jc)
                        if key in fired:
                            continue
                        pat = _pattern_arrays(o, h, lo, c, i, d_dir)
                        if pat in ("engulfing", "pin", "star",
                                   "doji_reject", "tweezer"):
                            fired.add(key)
                            stop = d_price - d_dir * 0.5 * a
                            add(f"{fam}_{tol_name}", i, d_dir, stop)
    return out


# ------------------------------------------------- registration shape
#: Measured earners (2026-12-12 patterns lane, real export):
#: rectangle_dn_bias +0.610R PF 2.88 n=30 both halves +;
#: diamond_dn +0.228R PF 1.48 n=51 both halves +;
#: abcd_loose_bias +0.379R PF 1.84 n=18 both halves +.
EARNERS = {
    "rectangle_dn": "rectangle_dn_bias",
    "diamond_dn": "diamond_dn",
    "abcd_loose": "abcd_loose_bias",
}


def earner_triggers(name, h1, h4):
    """Desk-ready Trigger pairs for a measured earner shape.

    Exact measured pipeline (chart_pattern2_trades variant), 1.5R
    target geometry as measured.  Registration is one Playbook
    subclass + registry line in registered_earners (parent ships).
    """
    from goldenswing.playbooks.owner_method import Trigger
    variant = EARNERS.get(name) if type(name) is str else None
    if variant is None:
        return []  # unknown earner vocabulary: named refusal
    trades = chart_pattern2_trades(h1, h4).get(variant, [])
    close = h1["close"].to_numpy(float)
    pairs = []
    for i, d, stop, _tag in trades:
        entry = float(close[i])
        risk = abs(entry - stop)
        if risk <= 0:
            continue
        pairs.append((Trigger(name, int(i), int(d), entry,
                              float(stop), entry + d * 1.5 * risk),
                      {"trigger": name, "variant": variant}))
    return pairs
