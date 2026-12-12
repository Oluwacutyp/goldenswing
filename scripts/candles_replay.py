"""Candlestick library as conviction evidence, per timeframe.

Owner sheet 2026-12-12; blanket confirmation already measured
dead — here every pattern family is measured as EVIDENCE inside
composed contexts, on EVERY clock (M5/M15/H1/H4/D1), because a
pattern's value is timeframe-specific:

- bias context: HTF bias (next clock up, SMA50, last closed
  bar) defines direction; decision bars trade WITH bias at the
  next open.  Pattern aligned/against at the decision bar vs
  the no-pattern baseline = marginal contribution.
- pullback context: same, restricted to price within 0.5 ATR
  of the TF's EMA50 (retest character).
- QM context (M5/M15): patterns completing at the QM touch
  bar, aligned/against vs all touches (live _simulate exits).

Unified exits for bias/pullback: stop 1.0x Wilder ATR14,
target 1.5R, hold 48 bars, stop-first, spread $0.24 charged
in R.  Non-overlap per population.  Halves by time.

Pre-declared earn rule (bias context headline): n>=30,
delta vs baseline >= +0.08R, both halves exp > 0, and
aligned beats against (directional separation).
Invert: n>=30, delta <= -0.08R.  Else noise/thin.
"""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import numpy as np
import pandas as pd

from goldenswing.live.atr import atr_series
from goldenswing.live.candle_taxonomy import patterns_at

EXP = Path.home() / "workspace/gs-mt5-export-20261211"
SPREAD = 0.24
HOLD = 48
LADDER = {"M5": "M15", "M15": "H1", "H1": "H4", "H4": "D1",
          "D1": "D1"}


def load(tf):
    df = pd.read_csv(EXP / f"mt5-{tf}-20251201-20261211.csv",
                     parse_dates=["time"])
    return df.set_index("time")


def bias_series(tf, df):
    """HTF SMA50 bias at each bar of df (last CLOSED HTF bar)."""
    htf = load(LADDER[tf])
    c = htf["close"].to_numpy(float)
    sma = pd.Series(c).rolling(50).mean().to_numpy()
    pos = np.searchsorted(htf.index.values, df.index.values,
                          side="right") - 2
    out = np.zeros(len(df), dtype=int)
    ok = (pos >= 0) & ~np.isnan(sma[np.maximum(pos, 0)])
    p = np.maximum(pos, 0)
    out[ok] = np.where(c[p[ok]] > sma[p[ok]], 1, -1)
    return out


def simulate(o, h, l, c, t, d, atr):
    """Enter open t+1 in direction d; stop 1 ATR, target 1.5R."""
    if t + 1 >= len(c) or atr <= 0:
        return None
    entry = o[t + 1]
    risk = atr
    stop = entry - d * risk
    target = entry + d * 1.5 * risk
    end = min(len(c) - 1, t + HOLD)
    for k in range(t + 1, end + 1):
        if d == 1:
            if l[k] <= stop:
                return -1.0 - SPREAD / risk
            if h[k] >= target:
                return 1.5 - SPREAD / risk
        else:
            if h[k] >= stop:
                return -1.0 - SPREAD / risk
            if l[k] <= target:
                return 1.5 - SPREAD / risk
    return d * (c[end] - entry) / risk - SPREAD / risk


def nonoverlap(rows):
    """rows: list of (t, r, time); greedy by t, HOLD spacing."""
    out, last = [], -10 ** 9
    for t, r, ts in sorted(rows):
        if t > last:
            out.append((t, r, ts))
            last = t + HOLD
    return out


def stats(rows):
    if not rows:
        return {"n": 0}
    r = np.array([x[1] for x in rows])
    ts = pd.Series([x[2] for x in rows])
    mid = ts.median()
    h1 = r[ts < mid]
    h2 = r[ts >= mid]
    pf = (r[r > 0].sum() / abs(r[r < 0].sum())
          if (r < 0).any() else float("inf"))
    return {"n": len(r), "exp": round(float(r.mean()), 3),
            "pf": round(float(pf), 2),
            "tot": round(float(r.sum()), 1),
            "h1": round(float(h1.mean()), 3) if len(h1) else None,
            "h2": round(float(h2.mean()), 3) if len(h2) else None}


def measure_tf(tf):
    df = load(tf)
    o, h, l, c = [df[x].to_numpy(float)
                  for x in ("open", "high", "low", "close")]
    atr = atr_series(h, l, c)
    bias = bias_series(tf, df)
    ema50 = pd.Series(c).ewm(span=50, adjust=False).mean().to_numpy()
    times = df.index
    base, base_pb = [], []
    aligned: dict[str, list] = {}
    against: dict[str, list] = {}
    aligned_pb: dict[str, list] = {}
    for t in range(60, len(df) - 1):
        d = int(bias[t])
        if d == 0 or not np.isfinite(atr[t]) or atr[t] <= 0:
            continue
        pats = patterns_at(o, h, l, c, float(atr[t]), t)
        pullback = abs(c[t] - ema50[t]) <= 0.5 * atr[t]
        if t % 4 == 0:
            r = simulate(o, h, l, c, t, d, float(atr[t]))
            if r is not None:
                base.append((t, r, times[t]))
                if pullback:
                    base_pb.append((t, r, times[t]))
        for name, pdir in pats:
            if pdir == 0:
                key, bucket = name, aligned  # indecision: own read
                r = simulate(o, h, l, c, t, d, float(atr[t]))
                if r is not None:
                    bucket.setdefault(key, []).append((t, r, times[t]))
                continue
            r = simulate(o, h, l, c, t, d, float(atr[t]))
            if r is None:
                continue
            if pdir == d:
                aligned.setdefault(name, []).append((t, r, times[t]))
                if pullback:
                    aligned_pb.setdefault(name, []).append(
                        (t, r, times[t]))
            else:
                against.setdefault(name, []).append((t, r, times[t]))
    base_s = stats(nonoverlap(base))
    base_pb_s = stats(nonoverlap(base_pb))
    out = {"baseline_bias": base_s, "baseline_pullback": base_pb_s,
           "patterns": {}}
    for name in sorted(set(aligned) | set(against)):
        a = stats(nonoverlap(aligned.get(name, [])))
        ag = stats(nonoverlap(against.get(name, [])))
        ap = stats(nonoverlap(aligned_pb.get(name, [])))
        delta = (round(a["exp"] - base_s["exp"], 3)
                 if a["n"] and base_s["n"] else None)
        verdict = "noise/thin"
        # Directional separation: aligned must beat against,
        # else the read is location/indecision, not direction.
        separated = ag["n"] < 10 or (
            a["n"] and ag.get("exp") is not None
            and a["exp"] > ag["exp"])
        if a["n"] >= 30 and delta is not None:
            if delta >= 0.08 and (a["h1"] or 0) > 0 \
                    and (a["h2"] or 0) > 0 and separated:
                verdict = "EARNS"
            elif delta <= -0.08:
                verdict = "INVERTS"
        out["patterns"][name] = {
            "aligned": a, "against": ag, "aligned_pullback": ap,
            "delta_vs_baseline": delta, "verdict": verdict}
    return out


def measure_qm(tf):
    from goldenswing.playbooks.qm_m5 import M5_PARAMS, _QMEngine, _simulate
    from goldenswing.playbooks.qm_m15 import M15_PARAMS
    params = M15_PARAMS if tf == "M15" else M5_PARAMS
    df = load(tf)
    o, h, l, c = [df[x].to_numpy(float)
                  for x in ("open", "high", "low", "close")]
    atr = atr_series(h, l, c)
    p = dataclasses.replace(params, max_pattern_bars=10 ** 9,
                            max_retrace_bars=10 ** 9,
                            min_target_r=0.0)
    eng = _QMEngine(p)
    touches = []
    for t in range(len(df)):
        touches += eng.process(o, h, l, c, t, collect=True)
    rows, aligned, against = [], {}, {}
    for tc in touches:
        if tc.target_r < 1.5 or tc.risk <= 0:
            continue
        sim = _simulate(dataclasses.replace(tc, min_target_r=0.0),
                        o, h, l, c)
        if sim is None:
            continue
        r = sim[3] - SPREAD / tc.risk
        ti = tc.touch_index
        rows.append((ti, r, df.index[ti]))
        for name, pdir in patterns_at(o, h, l, c,
                                      float(atr[ti]), ti):
            if pdir == tc.direction:
                aligned.setdefault(name, []).append(
                    (ti, r, df.index[ti]))
            elif pdir == -tc.direction:
                against.setdefault(name, []).append(
                    (ti, r, df.index[ti]))
    hold = params.max_hold_bars
    def no(rs):
        out, last = [], -10 ** 9
        for t, r, ts in sorted(rs):
            if t > last:
                out.append((t, r, ts))
                last = t + hold
        return out
    base = stats(no(rows))
    out = {"baseline_qm": base, "patterns": {}}
    for name in sorted(set(aligned) | set(against)):
        a = stats(no(aligned.get(name, [])))
        ag = stats(no(against.get(name, [])))
        out["patterns"][name] = {
            "aligned": a, "against": ag,
            "delta_vs_baseline": (
                round(a["exp"] - base["exp"], 3)
                if a["n"] and base["n"] else None)}
    return out


def main():
    result = {}
    for tf in ("M5", "M15", "H1", "H4", "D1"):
        result[tf] = measure_tf(tf)
        b = result[tf]["baseline_bias"]
        print(f"\n=== {tf} bias baseline n={b['n']} "
              f"exp={b.get('exp')} H1={b.get('h1')} H2={b.get('h2')}")
        for name, v in result[tf]["patterns"].items():
            a = v["aligned"]
            if a["n"] >= 10 or v["against"]["n"] >= 10:
                print(f"  {name:32s} al n={a['n']:4d} "
                      f"exp={a.get('exp')} d={v['delta_vs_baseline']} "
                      f"H1={a.get('h1')} H2={a.get('h2')} "
                      f"ag n={v['against']['n']:4d} "
                      f"exp={v['against'].get('exp')} "
                      f"pb n={v['aligned_pullback']['n']:4d} "
                      f"exp={v['aligned_pullback'].get('exp')} "
                      f"{v['verdict']}")
    for tf in ("M5", "M15"):
        result[f"QM_{tf}"] = measure_qm(tf)
        b = result[f"QM_{tf}"]["baseline_qm"]
        print(f"\n=== QM {tf} baseline n={b['n']} exp={b.get('exp')}")
        for name, v in result[f"QM_{tf}"]["patterns"].items():
            if v["aligned"]["n"] >= 10 or v["against"]["n"] >= 10:
                print(f"  {name:32s} al n={v['aligned']['n']:4d} "
                      f"exp={v['aligned'].get('exp')} "
                      f"d={v['delta_vs_baseline']} "
                      f"ag n={v['against']['n']:4d} "
                      f"exp={v['against'].get('exp')}")
    out = Path.home() / "workspace/gs-candles-verify/replay.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=1, default=str))
    print(f"\nwrote {out}")


if __name__ == "__main__":
    main()
