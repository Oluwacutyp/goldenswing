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
        if not _isfinite(v) or abs(v) > 1e6:
            # |R|>1e6 is corrupt, not expectancy; it also
            # overflowed total/PF to inf in JSON reports.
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

def simulate(o, h, l, c, t, d, atr):
    """Enter open t+1 in direction d; stop 1 ATR, target 1.5R."""
    if (not _dir_ok(d) or not _idx_ok(t, len(c))
            or _fin(atr) is None or not float(atr) > 0
            or t + 1 >= len(c)):
        return None
    d, atr = int(d), float(atr)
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
    clean, _nf, _cen = _finite_rs([x[1] for x in rows or []])
    rows = [x for x in rows or []
            if _fin(x[1]) is not None]
    if not rows:
        return {"n": 0, "nonfinite": _nf, "censored": _cen}
    r = np.array(clean)
    ts = pd.Series([x[2] for x in rows])
    mid = ts.median()
    h1 = r[ts < mid]
    h2 = r[ts >= mid]
    pf = (r[r > 0].sum() / abs(r[r < 0].sum())
          if (r < 0).any() and r[r < 0].sum() != 0 else None)
    return {"n": len(r), "nonfinite": _nf, "censored": _cen, "exp": round(float(r.mean()), 3),
            "pf": round(float(pf), 2) if pf is not None else None,
            "tot": round(float(r.sum()), 1),
            "h1": round(float(h1.mean()), 3) if len(h1) else None,
            "h2": round(float(h2.mean()), 3) if len(h2) else None}


def _n_ok(n):
    return type(n).__name__ in ("int", "int64", "int32") \
        and int(n) >= 30


def _verdict(a, ag, base):
    """EARNS/INVERTS/noise-thin.  Every leg must be measured:
    aligned, against AND baseline each n>=30 with finite exp.
    A missing/thin against used to count as "separated" and a
    one-trade baseline minted a huge delta -- both fabricated
    EARNS from absent evidence."""
    if not (_n_ok(a.get("n")) and _n_ok(ag.get("n"))
            and _n_ok(base.get("n"))):
        return "noise/thin"
    exp, ag_exp, base_exp = (_fin(a.get("exp")),
                             _fin(ag.get("exp")),
                             _fin(base.get("exp")))
    h1, h2 = _fin(a.get("h1")), _fin(a.get("h2"))
    if None in (exp, ag_exp, base_exp, h1, h2):
        return "noise/thin"
    delta = exp - base_exp
    if delta >= 0.08 and h1 > 0 and h2 > 0 and exp > ag_exp:
        return "EARNS"
    if delta <= -0.08:
        return "INVERTS"
    return "noise/thin"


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
                 if a.get("exp") is not None
                 and base_s.get("exp") is not None else None)
        verdict = _verdict(a, ag, base_s)
        out["patterns"][name] = {
            "aligned": a, "against": ag, "aligned_pullback": ap,
            "delta_vs_baseline": delta, "verdict": verdict}
    return out


def measure_qm(tf):
    if type(tf) is not str or tf not in ("M5", "M15"):
        # Respelled/other TF used to silently take M5 params.
        raise ValueError(f"measure_qm tf must be M5/M15: {tf!r}")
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
        if (_fin(tc.target_r) is None or tc.target_r < 1.5
                or _fin(tc.risk) is None or tc.risk <= 0):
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
    if not sum(result[tf]["baseline_bias"]["n"] for tf in ("M5", "M15", "H1", "H4", "D1")):
        print("INCONCLUSIVE: zero measured sample — "
              "report not overwritten")
        return 3
    out = Path.home() / "workspace/gs-candles-verify/replay.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.is_symlink() or (out.exists() and not out.is_file()):
        raise SystemExit(f"refusing symlinked report path: {out}")
    out.write_text(json.dumps(result, indent=1, default=str, allow_nan=False))
    print(f"\nwrote {out}")
    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: candles_replay.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: candles_replay.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
