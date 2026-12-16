"""OB vs breaker hold measurement — owner's claim, tested.

Owner read (2026-12-12): "Ob no dey hold / Breaker block holds
sha" — order blocks do not hold as support/resistance; breaker
blocks (failed OBs flipped) do.

DEFINITIONS FIXED BEFORE MEASURING (no definition shopping; every
variant below is reported, none selected post-hoc):

Primary — smc_reference (vendored pyvsmc, the repo's reference
SMC definitions): OB = last opposing candle within 10 bars before
an FVG or BOS/CHOCH impulse, zone = full candle range.  Breaker =
that OB closed through its far edge (bullish OB: close < zone
low), polarity flips.

Secondary — live census definitions (live/patterns.py), made
causal: OB = candle immediately before a displacement bar (body
> 1.5x mean body of prior 20 bars; the snapshot function averages
its whole 60-bar window including future bars, so the causal form
is the measurable one), zone = full range.  Two breaker variants:
(a) as coded in patterns.breaker_blocks — bullish OB "broken" by
a close ABOVE its top (same direction as the OB; note this is the
opposite polarity from standard SMC and from smc_reference);
(b) corrected polarity — close through the far edge.

TRADE CONSTRUCTION (identical for OB and breaker, both
definitions): after validation the zone must first DEPART —
a close >= 0.5 ATR beyond the zone edge in the trade direction —
then the FIRST RETURN touching the zone is the test.  Entry at
the near zone edge (limit fill on touch; gap-through fills at the
bar open).  Stop 0.25 ATR beyond the far edge.  Target 1.5R.
Max hold 64 bars, timeout exits at close.  Same-bar resolution
stop-first, entry bar included.  Return must occur within 500
bars of validation/failure or the zone is stale (counted,
excluded).  Spread $0.24/trade deducted in R (0.24 / risk).
Wilder ATR(14) via live/atr.py — the repo's one ruler.
"Hold" = 1.5R target reached before stop.
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.live.atr import atr_series
from goldenswing.smc_reference.order_blocks import (
    detect_order_blocks,
)

SPREAD = 0.24
DEPART_ATR = 0.5
STOP_BUFFER_ATR = 0.25
TARGET_R = 1.5
MAX_HOLD = 64
STALE_BARS = 500
EXPORT = Path.home() / "workspace/gs-mt5-export-20261211"


@dataclass
class Zone:
    direction: int          # trade direction the zone defends
    top: float
    bottom: float
    valid_from: int         # bar index the zone is known / flipped
    kind: str               # "ob" | "breaker"
    anchor: int



from math import isfinite as _isfinite


def _finite_rs(rs):
    """(clean, nonfinite, censored): finite numeric R only.

    bool/str/NaN/inf are dropped and counted, never coerced into
    expectancy or PF; None (invalid/timeout simulate) is censored,
    counted, never silently vanished from the denominator story.
    """
    clean, nonfinite, censored = [], 0, 0
    for r in rs or []:
        if r is None:
            censored += 1
            continue
        if isinstance(r, (bool, str)) or type(r).__name__ == "bool_":
            nonfinite += 1
            continue
        try:
            v = float(r)
        except (TypeError, ValueError):
            nonfinite += 1
            continue
        if not _isfinite(v):
            nonfinite += 1
            continue
        clean.append(v)
    return clean, nonfinite, censored


def _fin(x):
    """Finite float or None; bool/str never coerced."""
    if isinstance(x, (bool, str)) or type(x).__name__ == "bool_":
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if _isfinite(v) else None


def _dir_ok(d):
    return type(d).__name__ in ("int", "int64", "int32") and int(d) in (1, -1)


def _idx_ok(i, n):
    return (type(i).__name__ in ("int", "int64", "int32")
            and 0 <= int(i) < n)

def simulate(o, h, l, c, atr, entry_bar, direction, entry, stop,
             target):
    """One zone test. Returns dict with outcome/R/MFE/MAE."""
    if (not _dir_ok(direction) or not _idx_ok(entry_bar, len(c))
            or _fin(entry) is None or _fin(stop) is None
            or _fin(target) is None):
        return None
    direction = int(direction)
    entry, stop, target = float(entry), float(stop), float(target)
    risk = (entry - stop) * direction
    if not risk > 0 or (target - entry) * direction <= 0:
        return None
    mfe = mae = 0.0
    end = min(entry_bar + MAX_HOLD, len(c) - 1)
    outcome, exit_price, exit_bar = "timeout", c[end], end
    for i in range(entry_bar, end + 1):
        fav = (h[i] - entry) if direction > 0 else (entry - l[i])
        adv = (entry - l[i]) if direction > 0 else (h[i] - entry)
        mfe, mae = max(mfe, fav), max(mae, adv)
        stop_hit = l[i] <= stop if direction > 0 else h[i] >= stop
        tgt_hit = h[i] >= target if direction > 0 else l[i] <= target
        if stop_hit:  # stop-first, entry bar included
            outcome, exit_price, exit_bar = "stop", stop, i
            break
        if tgt_hit:
            outcome, exit_price, exit_bar = "target", target, i
            break
    r_gross = direction * (exit_price - entry) / risk
    _a = _fin(atr[entry_bar]) if _idx_ok(entry_bar, len(atr)) else None
    a = _a if _a is not None and _a > 0 else None
    return {
        "outcome": outcome, "exit_bar": int(exit_bar),
        "r_net": r_gross - SPREAD / risk,
        "mfe_r": mfe / risk, "mae_r": mae / risk,
        "mfe_atr": mfe / a if a else None,
        "mae_atr": mae / a if a else None,
        "risk_atr": risk / a if a else None,
    }


def zone_test(o, h, l, c, atr, zone: Zone):
    """Departure -> first return -> trade. None if never tested."""
    d, top, bottom = zone.direction, zone.top, zone.bottom
    near = top if d > 0 else bottom      # edge price returns to
    far = bottom if d > 0 else top
    start = zone.valid_from + 1
    limit = min(start + STALE_BARS, len(c))
    departed = None
    for i in range(start, limit):
        if atr[i] <= 0:
            continue
        if d * (c[i] - near) >= DEPART_ATR * atr[i]:
            departed = i
            break
        if d * (c[i] - far) < 0:        # closed through: dead
            return {"tested": False, "why": "closed_through_first"}
    if departed is None:
        return {"tested": False, "why": "never_departed"}
    for i in range(departed + 1, limit):
        touched = l[i] <= near if d > 0 else h[i] >= near
        if not touched:
            continue
        entry = near
        if d > 0 and o[i] < near:
            entry = o[i]                 # gapped into/through zone
        if d < 0 and o[i] > near:
            entry = o[i]
        stop = far - d * STOP_BUFFER_ATR * atr[i]
        if d * (entry - stop) <= 0:
            return {"tested": False, "why": "entry_beyond_stop"}
        target = entry + d * TARGET_R * abs(entry - stop)
        sim = simulate(o, h, l, c, atr, i, d, entry, stop, target)
        if sim is None:
            return {"tested": False, "why": "zero_risk"}
        return {"tested": True, "entry_bar": i, "direction": d,
                **sim}
    return {"tested": False, "why": "never_returned"}


def smc_zones(o, h, l, c):
    """OB + breaker zones under smc_reference definitions."""
    res = detect_order_blocks(o, h, l, c, compute_mitigation=True)
    obs, breakers = [], []
    for a in range(len(c)):
        bull, bear = bool(res.bullish_ob[a]), bool(res.bearish_ob[a])
        if bull == bear:                 # neither, or "both"
            continue
        d = 1 if bull else -1
        top, bottom = float(res.ob_high[a]), float(res.ob_low[a])
        v = int(res.validated_index[a])
        if v < 0 or not np.isfinite(top):
            continue
        obs.append(Zone(d, top, bottom, v, "ob", a))
        if res.is_breaker[a]:
            breakers.append(Zone(-d, top, bottom,
                                 int(res.breaker_index[a]),
                                 "breaker", a))
    return obs, breakers


def census_zones(o, h, l, c):
    """OB + breaker zones under live/patterns.py definitions
    (causal form). Returns (obs, breakers_as_coded,
    breakers_corrected)."""
    bodies = np.abs(c - o)
    obs, brk_coded, brk_corr = [], [], []
    for i in range(21, len(c)):
        mean_body = bodies[i - 20:i].mean()
        if bodies[i] <= 1.5 * mean_body or bodies[i] <= 0:
            continue
        d = 1 if c[i] > o[i] else -1
        j = i - 1
        if (c[j] > o[j]) == (d > 0):
            continue
        top, bottom = float(h[j]), float(l[j])
        obs.append(Zone(d, top, bottom, i, "ob", j))
        # as coded: bullish broken by close above top (same dir)
        coded = np.where(c[i + 1:] > top)[0] if d > 0 else \
            np.where(c[i + 1:] < bottom)[0]
        if len(coded):
            brk_coded.append(Zone(-d, top, bottom,
                                  i + 1 + int(coded[0]),
                                  "breaker", j))
        corr = np.where(c[i + 1:] < bottom)[0] if d > 0 else \
            np.where(c[i + 1:] > top)[0]
        if len(corr):
            brk_corr.append(Zone(-d, top, bottom,
                                 i + 1 + int(corr[0]),
                                 "breaker", j))
    return obs, brk_coded, brk_corr


def summarize(rows, times):
    tested = [r for r in rows if r.get("tested")]
    out = {"formed": len(rows), "tested": len(tested),
           "untested_why": {}}
    for r in rows:
        if not r.get("tested"):
            out["untested_why"][r["why"]] = \
                out["untested_why"].get(r["why"], 0) + 1
    if not tested:
        return out
    _clean, _nf, _cen = _finite_rs([r.get("r_net") for r in tested])
    tested = [r for r in tested if _fin(r.get("r_net")) is not None]
    if not tested:
        out["nonfinite"] = _nf
        out["censored"] = _cen
        return out
    rs = np.array(_clean)
    mid = times[len(times) // 2]
    halves = {}
    for name, sel in (("h1", [r for r in tested
                              if times[r["entry_bar"]] < mid]),
                      ("h2", [r for r in tested
                              if times[r["entry_bar"]] >= mid])):
        hr = np.array([r["r_net"] for r in sel])
        halves[name] = {"n": len(sel),
                        "exp": float(hr.mean()) if len(hr) else None}
    wins, losses = rs[rs > 0], rs[rs < 0]
    out.update({
        "nonfinite": _nf, "censored": _cen,
        "hold_pct": float(np.mean([r["outcome"] == "target"
                                   for r in tested])),
        "stop_pct": float(np.mean([r["outcome"] == "stop"
                                   for r in tested])),
        "timeout_pct": float(np.mean([r["outcome"] == "timeout"
                                      for r in tested])),
        "win_pct": float(np.mean(rs > 0)),
        "exp_r": float(rs.mean()),
        "pf": float(wins.sum() / -losses.sum()) if len(losses)
        and losses.sum() != 0 else None,
        "mfe_r": float(np.median([r["mfe_r"] for r in tested])),
        "mae_r": float(np.median([r["mae_r"] for r in tested])),
        "mfe_atr": (float(np.median(_finite_rs(
            [r.get("mfe_atr") for r in tested])[0]))
            if _finite_rs([r.get("mfe_atr") for r in tested])[0]
            else None),
        "mae_atr": (float(np.median(_finite_rs(
            [r.get("mae_atr") for r in tested])[0]))
            if _finite_rs([r.get("mae_atr") for r in tested])[0]
            else None),
        "risk_atr_med": (float(np.median(_finite_rs(
            [r.get("risk_atr") for r in tested])[0]))
            if _finite_rs([r.get("risk_atr") for r in tested])[0]
            else None),
        "halves": halves,
        "by_dir": {
            str(d): {
                "n": len([r for r in tested
                          if r["direction"] == d]),
                "exp": float(np.mean([r["r_net"] for r in tested
                                      if r["direction"] == d]))
                if any(r["direction"] == d for r in tested)
                else None,
                "hold": float(np.mean(
                    [r["outcome"] == "target" for r in tested
                     if r["direction"] == d]))
                if any(r["direction"] == d for r in tested)
                else None,
            } for d in (1, -1)},
    })
    return out


def run_tf(tf):
    df = pd.read_csv(EXPORT / f"mt5-{tf}-20251201-20261211.csv",
                     parse_dates=["time"])
    o, h, l, c = (df[k].to_numpy(float)
                  for k in ("open", "high", "low", "close"))
    atr = atr_series(h, l, c)
    times = df["time"].to_numpy()
    result = {"tf": tf, "bars": len(df),
              "from": str(df["time"].iloc[0]),
              "to": str(df["time"].iloc[-1])}
    smc_ob, smc_brk = smc_zones(o, h, l, c)
    cen_ob, cen_coded, cen_corr = census_zones(o, h, l, c)
    for name, zones in (("smc_ob", smc_ob),
                        ("smc_breaker", smc_brk),
                        ("census_ob", cen_ob),
                        ("census_breaker_as_coded", cen_coded),
                        ("census_breaker_corrected", cen_corr)):
        rows = [zone_test(o, h, l, c, atr, z) for z in zones]
        result[name] = summarize(rows, times)
        # Robustness 1: sequential non-overlapping subset (one
        # trade at a time) — overlapping zones are dependent.
        tested = sorted((r for r in rows if r.get("tested")),
                        key=lambda r: r["entry_bar"])
        seq, busy_until = [], -1
        for r in tested:
            if r["entry_bar"] > busy_until:
                seq.append(r)
                busy_until = r["exit_bar"]
        if seq:
            result[name]["nonoverlap"] = {
                "n": len(seq),
                "exp": float(np.mean([r["r_net"] for r in seq])),
                "hold": float(np.mean(
                    [r["outcome"] == "target" for r in seq]))}
    # Robustness 2: placebo — same zones shifted 3-6 ATR away
    # (width/direction/timing preserved, seed fixed).  If shifted
    # zones "hold" as well, the geometry, not the zone, is the
    # effect.
    rng = np.random.default_rng(20261212)
    for name, zones in (("smc_ob", smc_ob),
                        ("smc_breaker", smc_brk)):
        shifted = []
        for z in zones:
            a = atr[min(z.valid_from, len(c) - 1)]
            if a <= 0:
                continue
            off = rng.uniform(3, 6) * a * rng.choice([-1, 1])
            shifted.append(Zone(z.direction, z.top + off,
                                z.bottom + off, z.valid_from,
                                z.kind, z.anchor))
        rows = [zone_test(o, h, l, c, atr, z) for z in shifted]
        result[name + "_placebo"] = summarize(rows, times)
        # Placebo 2: same zone prices, timing shifted +200 bars.
        timed = [Zone(z.direction, z.top, z.bottom,
                      z.valid_from + 200, z.kind, z.anchor)
                 for z in zones if z.valid_from + 200 < len(c)]
        rows = [zone_test(o, h, l, c, atr, z) for z in timed]
        result[name + "_placebo_time"] = summarize(rows, times)
        # Placebo 3: direction flip on the real tested entries
        # (same entry bar/price/risk, opposite direction).
        real = [zone_test(o, h, l, c, atr, z) for z in zones]
        flips = []
        for z, r in zip(zones, real):
            if not r.get("tested"):
                continue
            i, d = r["entry_bar"], -z.direction
            near = z.top if z.direction > 0 else z.bottom
            entry = near
            if z.direction > 0 and o[i] < near:
                entry = o[i]
            if z.direction < 0 and o[i] > near:
                entry = o[i]
            risk = abs(entry - ((z.bottom if z.direction > 0
                                 else z.top)
                                - z.direction
                                * STOP_BUFFER_ATR * atr[i]))
            sim = simulate(o, h, l, c, atr, i, d, entry,
                           entry - d * risk,
                           entry + d * TARGET_R * risk)
            if sim:
                flips.append({"tested": True, "entry_bar": i,
                              "direction": d, **sim})
        result[name + "_flip"] = summarize(flips, times)
        # Matched market entry: same entry bar/direction/risk,
        # entry at the return bar's close instead of zone edge.
        mkt = []
        for z, r in zip(zones, real):
            if not r.get("tested"):
                continue
            i, d = r["entry_bar"], z.direction
            near = z.top if d > 0 else z.bottom
            entry_edge = near
            if d > 0 and o[i] < near:
                entry_edge = o[i]
            if d < 0 and o[i] > near:
                entry_edge = o[i]
            far = z.bottom if d > 0 else z.top
            risk = abs(entry_edge
                       - (far - d * STOP_BUFFER_ATR * atr[i]))
            entry = c[i]
            # market fill at close: evaluate from the NEXT bar
            sim = simulate(o, h, l, c, atr, i + 1, d, entry,
                           entry - d * risk,
                           entry + d * TARGET_R * risk)
            if sim:
                mkt.append({"tested": True, "entry_bar": i,
                            "direction": d, **sim})
        result[name + "_market_entry"] = summarize(mkt, times)
    return result


def main():
    out = [run_tf(tf) for tf in ("M15", "H1", "H4")]
    print(json.dumps(out, indent=1, default=str, allow_nan=False))
    dest = Path.home() / "workspace/gs-ob-breaker-verify/results.json"
    if dest.is_symlink() or dest.parent.is_symlink():
        raise SystemExit(f"refusing symlinked report path: {dest}")
    dest.write_text(json.dumps(out, indent=1, default=str, allow_nan=False))


if __name__ == "__main__":
    main()
