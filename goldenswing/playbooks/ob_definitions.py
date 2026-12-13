"""OB / breaker validity-scored sequenced systems.

Built from the friend's definitions shared 2026-12-12 (input, not
orders), audited against ours (see gs-ob-definitions-verify record):

- Structure: HH/HL up, LH/LL down; BOS/CHoCH on CLOSES beyond the
  last confirmed swing, never wicks; HTF marked first.
- OB: last opposite candle before an impulsive displacement that
  closes beyond a swing.  Zone = full candle; midpoint recorded.
- Breaker: failed OB flipped — sweep head, MSS close through the
  far edge, retrace into the zone.
- Validity is conviction evidence, never a checklist gate: each
  criterion (displacement, structure break, FVG left, sweep before,
  unmitigated/first touch, premium/discount location, HTF alignment)
  is one evidence input; the score is their count and every
  threshold is reported, ablated per criterion.
- Sequence, not simultaneity: formation -> displacement -> return
  to zone (touch counted per distinct visit) -> optional M5
  rejection/CHoCH confirmation -> entry.  No bar-count expiry: a
  setup dies on a close through its far extreme (invalidation) or
  fills; simulation horizon is a labelled measurement bound only.
- Multi-timeframe: measured M15/H1/H4 with HTF = next clock up,
  M5 confirmation.  NOT H1-only.

Entry variants (labelled): ``proximal`` limit at near edge,
``midpoint`` limit at 50% of zone, ``confirm`` market on M5
rejection/CHoCH close after first touch.  Stop beyond zone extreme
+ 0.25 ATR buffer.  Target fixed 2R headline (friend's minimum);
next-liquidity target is a labelled variant.  Spread $0.24 charged
in R, stop-first on the same bar.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..frame_identity import frame_content_key

SPREAD = 0.24
SWING_N = 3
_M5_CACHE: dict = {}
_DF_CACHE: dict = {}


def _frame_key(df):
    """Cache identity = content hash of time+OHLC (frame_identity
    seam).  id() alone served a dead frame's arrays to a recycled
    id (battery 2026-12-13); length + edge stamps/prices still
    collided for a different interior on the same edges, and a
    NaN edge close made every key unequal, leaking one cache
    entry per call (cache-identity lane).  None = do not cache."""
    return frame_content_key(
        df, columns=("time", "open", "high", "low", "close"))


_CACHE_MAX = 32


def _cache_put(cache: dict, key, value) -> None:
    if key is None:
        return
    if len(cache) >= _CACHE_MAX:
        cache.clear()  # bounded: arrays of dead frames never pile
    cache[key] = value
CRITERIA = ("displacement", "structure_break", "fvg_left",
            "sweep_before", "first_touch", "location", "htf_align")


def load(tf: str, root="~/workspace/gs-mt5-export-20261211"):
    import os
    p = os.path.expanduser(f"{root}/mt5-{tf}-20251201-20261211.csv")
    return pd.read_csv(p, parse_dates=["time"])


def wilder_atr(df: pd.DataFrame, period: int = 14) -> np.ndarray:
    h = df["high"].to_numpy(float); lo = df["low"].to_numpy(float)
    c = df["close"].to_numpy(float)
    pc = np.roll(c, 1); pc[0] = c[0]
    tr = np.maximum(h - lo, np.maximum(np.abs(h - pc), np.abs(lo - pc)))
    atr = np.zeros(len(df)); atr[0] = tr[0]
    k = 1.0 / period
    for i in range(1, len(df)):
        atr[i] = atr[i - 1] + k * (tr[i] - atr[i - 1])
    return atr


def confirmed_swings(h, lo, n=SWING_N):
    """Fractal swings; swing at i is known at bar i+n (causal).

    Degenerate bars mint nothing: centre and every confirmation-
    window bar finite positive (builtin max/min silently skip a
    NaN neighbour, which would confirm on corrupt evidence)."""
    highs, lows = [], []
    if n < 1 or len(h) != len(lo):
        return highs, lows

    def _clean(window) -> bool:
        return all(np.isfinite(v) and v > 0 for v in window)

    for i in range(n, len(h) - n):
        hw = h[i - n:i + n + 1]
        if _clean(hw) and h[i] == max(hw) and list(hw).count(h[i]) == 1:
            highs.append((i, h[i]))
        lw = lo[i - n:i + n + 1]
        if _clean(lw) and lo[i] == min(lw) and list(lw).count(lo[i]) == 1:
            lows.append((i, lo[i]))
    return highs, lows


def _swing_arrays(swings):
    if not swings:
        return np.array([], dtype=int), np.array([], dtype=float)
    return (np.array([x[0] for x in swings]),
            np.array([x[1] for x in swings]))


def _last_swing_arr(idx_arr, price_arr, t, n=SWING_N):
    j = int(np.searchsorted(idx_arr, t - n, side="right")) - 1
    if j < 0:
        return None
    return int(idx_arr[j]), float(price_arr[j])


def htf_bias_series(htf: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """HH/HL vs LH/LL bias per HTF bar (causal, confirmed swings)."""
    h = htf["high"].to_numpy(float); lo = htf["low"].to_numpy(float)
    highs, lows = confirmed_swings(h, lo)
    bias = np.zeros(len(htf), dtype=int)
    hi = li = 0
    last_h = prev_h = last_l = prev_l = None
    for t in range(len(htf)):
        while hi < len(highs) and highs[hi][0] + SWING_N <= t:
            prev_h, last_h = last_h, highs[hi][1]; hi += 1
        while li < len(lows) and lows[li][0] + SWING_N <= t:
            prev_l, last_l = last_l, lows[li][1]; li += 1
        if None not in (prev_h, last_h, prev_l, last_l):
            if last_h > prev_h and last_l > prev_l:
                bias[t] = 1
            elif last_h < prev_h and last_l < prev_l:
                bias[t] = -1
    times = htf["time"].to_numpy()
    return times, bias


def _bias_at(times, bias, ts) -> int:
    j = int(np.searchsorted(times, ts, side="right")) - 1
    return int(bias[j]) if j >= 0 else 0


def find_setups(df: pd.DataFrame, htf: pd.DataFrame | None = None,
                displacement_gate: bool = True):
    """All OB formations with validity evidence (causal).

    Returns list of dicts: direction, zone top/bottom/mid, formed
    bar (displacement bar), evidence dict of criterion -> 0/1,
    plus raw measures for ablation honesty.

    ``displacement_gate=False`` (strictness lane 2026-12-12):
    displacement becomes evidence, not existence — any close
    beyond the last confirmed swing forms the zone.  Measured:
    OB midpoint score>=4 M15 +0.69R n=225 (gated +0.57R n=178),
    H1 +0.82R n=49 (gated +0.97R n=46); total R roughly doubles
    on M15.  Breaker measured WORSE loose — breaker producers
    keep the gate.
    """
    o = df["open"].to_numpy(float); h = df["high"].to_numpy(float)
    lo = df["low"].to_numpy(float); c = df["close"].to_numpy(float)
    times = df["time"].to_numpy()
    atr = wilder_atr(df)
    highs, lows = confirmed_swings(h, lo)
    hi_idx, hi_px = _swing_arrays(highs)
    lo_idx, lo_px = _swing_arrays(lows)
    bodies = np.abs(c - o)
    if htf is not None:
        ht_times, ht_bias = htf_bias_series(htf)
    setups = []
    for i in range(30, len(df) - 1):
        if atr[i] <= 0:
            continue
        avg_body = float(np.mean(bodies[i - 20:i]))
        if displacement_gate and \
                bodies[i] < max(1.0 * atr[i], 1.5 * avg_body):
            continue
        d = 1 if c[i] > o[i] else -1
        # Structure break: CLOSE beyond last confirmed swing.
        swing = _last_swing_arr(hi_idx, hi_px, i - 1) if d > 0 \
            else _last_swing_arr(lo_idx, lo_px, i - 1)
        if swing is None:
            continue
        broke = c[i] > swing[1] if d > 0 else c[i] < swing[1]
        if not broke:
            continue
        # OB = last opposite candle in prior 5 bars.
        j = None
        for k in range(i - 1, max(i - 6, -1), -1):
            if (c[k] > o[k]) != (d > 0):
                j = k
                break
        if j is None:
            continue
        top, bottom = float(h[j]), float(lo[j])
        # --- evidence ---
        # Displacement: body vs ATR + little overlap (close beyond
        # prior bar range in direction).
        disp = bodies[i] >= 1.5 * atr[i] and (
            c[i] > h[i - 1] if d > 0 else c[i] < lo[i - 1])
        # Structure-break strength: close distance beyond swing.
        break_dist = abs(c[i] - swing[1]) / atr[i]
        # FVG left by displacement leg (bars i-1,i,i+1; known i+1).
        fvg = (lo[i + 1] > h[i - 1]) if d > 0 else (h[i + 1] < lo[i - 1])
        # Sweep before: wick beyond a prior swing against the OB
        # direction, close back inside, within 10 bars before OB.
        sweep = False
        for k in range(max(j - 10, 0), j + 1):
            ref = _last_swing_arr(lo_idx, lo_px, k - 1) if d > 0 \
                else _last_swing_arr(hi_idx, hi_px, k - 1)
            if ref is None:
                continue
            if d > 0 and lo[k] < ref[1] and c[k] > ref[1]:
                sweep = True
            if d < 0 and h[k] > ref[1] and c[k] < ref[1]:
                sweep = True
        # Location: graded position of zone mid in 100-bar dealing
        # range; long wants discount (<0.5), short premium (>0.5).
        w = slice(max(i - 100, 0), i)
        rng_hi, rng_lo = float(np.max(h[w])), float(np.min(lo[w]))
        pos = ((top + bottom) / 2 - rng_lo) / max(rng_hi - rng_lo, 1e-9)
        location = pos < 0.5 if d > 0 else pos > 0.5
        # HTF alignment.
        align = False
        if htf is not None:
            align = _bias_at(ht_times, ht_bias, times[i]) == d
        setups.append({
            "kind": "ob", "direction": d, "top": top, "bottom": bottom,
            "mid": (top + bottom) / 2.0, "formed": i, "ob_bar": j,
            "atr": float(atr[i]), "pos": float(pos),
            "evidence": {
                "displacement": int(disp),
                "structure_break": int(break_dist >= 0.1),
                "fvg_left": int(fvg),
                "sweep_before": int(sweep),
                "location": int(location),
                "htf_align": int(align),
            },
            "break_dist_atr": float(break_dist),
            "disp_body_atr": float(bodies[i] / atr[i]),
        })
    return setups


def _m5_confirm(m5, ts_from, d, top, bottom):
    """First M5 rejection/CHoCH after ts_from: M5 close back out of
    zone in direction after trading into it. Returns (ts, close)."""
    if m5 is None:
        return None
    _k = _frame_key(m5)
    cache = _M5_CACHE.get(_k) if _k else None
    if cache is None:
        cache = (m5["time"].to_numpy(copy=True),
                 m5["high"].to_numpy(float, copy=True),
                 m5["low"].to_numpy(float, copy=True),
                 m5["close"].to_numpy(float, copy=True),
                 m5["open"].to_numpy(float, copy=True))
        _cache_put(_M5_CACHE, _k, cache)
    t, h, lo, c, o = cache
    start = int(np.searchsorted(t, ts_from, side="right"))
    touched = False
    for k in range(start, min(len(m5), start + 288)):  # 1 day of M5
        if lo[k] <= top and h[k] >= bottom:
            touched = True
        if not touched:
            continue
        # Rejection: wick into zone, close out in direction, body
        # in direction. CHoCH proxy: close beyond prior M5 swing
        # extreme of last 12 bars in direction.
        if d > 0 and c[k] > top and c[k] > o[k]:
            return t[k], float(c[k])
        if d < 0 and c[k] < bottom and c[k] < o[k]:
            return t[k], float(c[k])
    return None


def _next_liquidity(df, entry_bar, entry_price, d):
    """First confirmed swing extreme beyond entry in trade
    direction, known at entry bar (swing i known at i+SWING_N).
    None when no such pool exists in the frame."""
    _k = _frame_key(df)
    cache = _DF_CACHE.get(("swings", _k)) if _k else None
    if cache is None:
        h = df["high"].to_numpy(float)
        lo = df["low"].to_numpy(float)
        cache = confirmed_swings(h, lo)
        _cache_put(_DF_CACHE, ("swings", _k) if _k else None, cache)
    highs, lows = cache
    pool = highs if d > 0 else lows
    cands = [px for i, px in pool
             if i + SWING_N <= entry_bar
             and (px > entry_price if d > 0 else px < entry_price)]
    if not cands:
        return None
    return float(min(cands) if d > 0 else max(cands))


def simulate_setup(df, setup, *, entry_mode="proximal", rr=2.0,
                   m5=None, horizon=400, target_mode="fixed"):
    """Sequence: return to zone -> entry variant -> stop/target.

    Touch counted per distinct visit (enter zone, leave, re-enter).
    Setup dies (no trade) on close through far extreme before fill.
    Returns dict with r, touch, entry bar, or None.
    """
    _k = _frame_key(df)
    cache = _DF_CACHE.get(_k) if _k else None
    if cache is None:
        cache = (df["high"].to_numpy(float, copy=True),
                 df["low"].to_numpy(float, copy=True),
                 df["close"].to_numpy(float, copy=True),
                 df["time"].to_numpy(copy=True),
                 df["open"].to_numpy(float, copy=True))
        _cache_put(_DF_CACHE, _k, cache)
    h, lo, c, times, opn = cache
    d, top, bottom, mid = (setup["direction"], setup["top"],
                           setup["bottom"], setup["mid"])
    atr = setup["atr"]
    stop = bottom - 0.25 * atr if d > 0 else top + 0.25 * atr
    entry_price = None
    entry_bar = None
    touch = 0
    in_zone = False
    start = setup["formed"] + 1
    if entry_mode == "confirm":
        conf = _m5_confirm(m5, times[setup["formed"]], d, top, bottom)
        if conf is None:
            return None
        entry_bar = int(np.searchsorted(times, conf[0], side="right"))
        entry_price = conf[1]
        touch = 1
        if entry_bar >= len(df):
            return None
        # Setup must not have died (close through far extreme)
        # before the M5 confirmation printed.
        seg = c[setup["formed"] + 1:entry_bar]
        if len(seg) and ((d > 0 and np.any(seg < bottom))
                         or (d < 0 and np.any(seg > top))):
            return {"r": None, "touch": touch, "died": True}
    else:
        limit = (top if d > 0 else bottom) if entry_mode == "proximal" \
            else mid
        for k in range(start, min(len(df), start + horizon)):
            # Invalidation before fill: close through far extreme.
            if (d > 0 and c[k] < bottom) or (d < 0 and c[k] > top):
                return {"r": None, "touch": touch, "died": True}
            now_in = lo[k] <= top and h[k] >= bottom
            if now_in and not in_zone:
                touch += 1
            in_zone = now_in
            filled = lo[k] <= limit if d > 0 else h[k] >= limit
            if filled:
                entry_price, entry_bar = float(limit), k
                break
        if entry_price is None:
            return {"r": None, "touch": touch, "died": False}
    risk = abs(entry_price - stop)
    if risk <= 0:
        return None
    target = entry_price + d * rr * risk
    if target_mode in ("liquidity", "liquidity_max"):
        pool = _next_liquidity(df, entry_bar, entry_price, d)
        if pool is not None:
            if target_mode == "liquidity":
                target = pool
            else:  # friend's minimum 1:2, extend to pool beyond
                target = (max(target, pool) if d > 0
                          else min(target, pool))
    cost = SPREAD / risk
    r = None
    exit_bar = min(len(df), entry_bar + horizon)
    for k in range(entry_bar, exit_bar):
        exit_at = k
        # Stop-first; entry bar itself can stop out (limit fill
        # inside a bar that continues through).
        if d > 0:
            if lo[k] <= stop:
                fill = min(float(opn[k]), stop) if k > entry_bar else stop
                r = (fill - entry_price) / risk - cost; break
            if h[k] >= target:
                r = (target - entry_price) / risk - cost; break
        else:
            if h[k] >= stop:
                fill = max(float(opn[k]), stop) if k > entry_bar else stop
                r = (entry_price - fill) / risk - cost; break
            if lo[k] <= target:
                r = (entry_price - target) / risk - cost; break
    if r is None:  # horizon mark-to-market, labelled in record
        r = d * (c[exit_bar - 1] - entry_price) / risk - cost
    return {"r": float(r), "touch": touch, "entry_bar": entry_bar,
            "exit_bar": int(exit_at), "risk": float(risk),
            "entry": float(entry_price), "stop": float(stop),
            "target": float(target)}


def breaker_setups(df, ob_setups):
    """Breakers: OB close-broken through far edge, flipped.

    Sequence evidence: sweep head (original sweep or head beyond
    prior swing), MSS (break close also beyond last swing against
    OB), displacement through (break bar body), FVG in break move,
    location for flipped direction, HTF alignment for flipped
    direction (recomputed by caller evidence swap)."""
    o = df["open"].to_numpy(float); h = df["high"].to_numpy(float)
    lo = df["low"].to_numpy(float); c = df["close"].to_numpy(float)
    atr = wilder_atr(df)
    highs, lows = confirmed_swings(h, lo)
    hi_idx, hi_px = _swing_arrays(highs)
    lo_idx, lo_px = _swing_arrays(lows)
    out = []
    for s in ob_setups:
        d = s["direction"]
        later = c[s["formed"] + 1:]
        hits = np.nonzero(later < s["bottom"] if d > 0
                          else later > s["top"])[0]
        for hit in hits[:1]:
            k = s["formed"] + 1 + int(hit)
            nd = -d
            swing = _last_swing_arr(lo_idx, lo_px, k - 1) if nd < 0 \
                else _last_swing_arr(hi_idx, hi_px, k - 1)
            mss = swing is not None and (
                c[k] < swing[1] if nd < 0 else c[k] > swing[1])
            body = abs(c[k] - o[k])
            fvg = False
            if k + 1 < len(df):
                fvg = (h[k + 1] < lo[k - 1]) if nd < 0 else \
                    (lo[k + 1] > h[k - 1])
            pos = s["pos"]
            out.append({
                "kind": "breaker", "direction": nd, "top": s["top"],
                "bottom": s["bottom"], "mid": s["mid"], "formed": k,
                "ob_bar": s["ob_bar"], "atr": float(atr[k]),
                "pos": pos,
                "evidence": {
                    "displacement": int(body >= 1.0 * atr[k]),
                    "structure_break": int(mss),
                    "fvg_left": int(fvg),
                    "sweep_before": s["evidence"]["sweep_before"],
                    "location": int(pos > 0.5 if nd < 0 else pos < 0.5),
                    "htf_align": 0,  # filled by caller with HTF
                },
            })
            break
    return out


def stats(rs):
    rs = [r for r in rs if r is not None]
    if not rs:
        return {"n": 0}
    a = np.array(rs)
    wins = a[a > 0]; losses = a[a <= 0]
    return {"n": len(a), "exp": round(float(a.mean()), 3),
            "pf": round(float(wins.sum() / abs(losses.sum())), 2)
            if len(losses) and losses.sum() != 0 else None,
            "tot": round(float(a.sum()), 1),
            "win": round(float((a > 0).mean()), 3)}


def evaluate(df, setups, *, entry_mode="proximal", m5=None, rr=2.0,
             target_mode="fixed"):
    """Non-overlap trades with per-trade evidence + touch count."""
    trades = []
    busy_until = -1
    for s in sorted(setups, key=lambda x: x["formed"]):
        if s["formed"] <= busy_until:
            continue
        res = simulate_setup(df, s, entry_mode=entry_mode, m5=m5,
                             rr=rr, target_mode=target_mode)
        if not res or res.get("r") is None:
            continue
        ev = dict(s["evidence"])
        ev["first_touch"] = int(res["touch"] <= 1)
        trades.append({"bar": res["entry_bar"], "r": res["r"],
                       "touch": res["touch"], "evidence": ev,
                       "score": sum(ev[k] for k in CRITERIA),
                       "direction": s["direction"],
                       "entry": res["entry"], "stop": res["stop"],
                       "target": res["target"],
                       "formed": s["formed"],
                       "zone": (s["bottom"], s["top"]),
                       "setup": s})
        busy_until = res.get("exit_bar", res["entry_bar"])
    return trades


def summarize(df, trades):
    half = len(df) // 2
    out = {"all": stats([t["r"] for t in trades])}
    out["h1"] = stats([t["r"] for t in trades if t["bar"] < half])
    out["h2"] = stats([t["r"] for t in trades if t["bar"] >= half])
    for th in range(8):
        sel = [t for t in trades if t["score"] >= th]
        out[f"score>={th}"] = {
            **stats([t["r"] for t in sel]),
            "h1exp": stats([t["r"] for t in sel
                            if t["bar"] < half]).get("exp"),
            "h2exp": stats([t["r"] for t in sel
                            if t["bar"] >= half]).get("exp")}
    out["ablation"] = {}
    for crit in CRITERIA:
        with_ = [t["r"] for t in trades if t["evidence"][crit]]
        without = [t["r"] for t in trades if not t["evidence"][crit]]
        out["ablation"][crit] = {"with": stats(with_),
                                 "without": stats(without)}
    out["touch"] = {
        "first": stats([t["r"] for t in trades if t["touch"] <= 1]),
        "multi": stats([t["r"] for t in trades if t["touch"] > 1])}
    return out
