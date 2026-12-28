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
  bar, aligned/against vs all touches (live _simulate exits;
  its R is already net of the $0.24 spread charged inside
  _simulate — measure_qm subtracted it again
  (double-charging 0.48/risk); QM rows measured before the fix are
  overstated-cost, re-run never adjust. Bias/pullback rows
  use this script's own exit walk and charge SPREAD once).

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
    """Export frame, validated (scripts8b): duplicate/conflicting,
    unsorted or future stamps, NaN/impossible OHLC and a respelled
    tf interpolated into the path used to measure as history."""
    import stat as _stat
    if type(tf) is not str or tf not in ("M5", "M15", "H1", "H4", "D1"):
        raise ValueError(f"unknown timeframe {tf!r}")
    src = EXP / f"mt5-{tf}-20251201-20261211.csv"
    if src.is_symlink() or not _stat.S_ISREG(src.lstat().st_mode):
        raise ValueError(f"{tf}: not a regular export file")
    df = pd.read_csv(src, parse_dates=["time"])
    # scripts9b: pandas mangles a duplicate header to close.1,
    # so duplicated() never fired — the impostor first close,
    # a respelled/homoglyph twin, or a secret-shaped extra
    # column measured beside the honest series.  Exact export
    # columns only.
    if not {"time", "open", "high", "low", "close"} <= set(
            df.columns) or not set(df.columns) <= {
            "time", "open", "high", "low", "close", "volume",
            "real_volume", "spread"}:
        raise ValueError(f"{tf}: missing/duplicate/extra columns")
    times = pd.DatetimeIndex(pd.to_datetime(df["time"], utc=True))
    if (not len(df) or times.has_duplicates
            or not times.is_monotonic_increasing
            or times.isna().any()
            or times.max() + pd.Timedelta(minutes={"M1": 1, "M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440}[tf])
            > pd.Timestamp.now(tz="UTC")):
        raise ValueError(f"{tf}: duplicate/unsorted/future stamps")
    vals = df[["open", "high", "low", "close"]].to_numpy(
        dtype=float)
    if (not np.isfinite(vals).all() or (vals <= 0).any()
            or (vals[:, 1] < vals[:, [0, 2, 3]].max(axis=1)).any()
            or (vals[:, 2] > vals[:, [0, 1, 3]].min(axis=1)).any()):
        raise ValueError(f"{tf}: impossible OHLC")
    # scripts9b: foreign-scale tape (EURUSD ~1.08, BTC ~90000)
    # in a gold file, bars of another timeframe wearing this
    # filename (spacing median/min), and a forming last bar
    # (close still future) are not this measurement.
    _tf_min = {"M1": 1, "M5": 5, "M15": 15, "H1": 60, "H4": 240, "D1": 1440}[tf]
    _steps = sorted(
        s / 60.0 for s in times.to_series().diff(
        ).dt.total_seconds().dropna())
    if (vals < 50).any() or (vals > 20000).any() or (
            len(_steps) >= 19 and (_steps[0] < _tf_min or (
                _steps[len(_steps) // 2] if len(_steps) % 2 else
                (_steps[len(_steps) // 2 - 1]
                 + _steps[len(_steps) // 2]) / 2) != _tf_min)):
        raise ValueError(f"{tf}: foreign-scale or wrong-spacing bars")
    df = df.assign(time=times.tz_localize(None))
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

    bool/str/NaN/inf/lying-subclass are dropped and counted,
    never coerced into expectancy or PF; None is censored,
    counted, never silently vanished.  |R| > 1e6 is corrupt.
    """
    clean, nonfinite, censored = [], 0, 0
    for r in rs or []:
        if r is None:
            censored += 1
            continue
        v = _fin(r)
        if v is None or abs(v) > 1e6:
            nonfinite += 1
            continue
        clean.append(v)
    return clean, nonfinite, censored


def _fin(x):
    """Finite float or None; exact stored types only
    (scripts7a: float() read a lying subclass/__float__/
    Decimal claim as the measurement, and float(10**400)
    crashed with OverflowError)."""
    if type(x) is float:
        v = x
    elif type(x) is int:
        if abs(x) > 10 ** 18:
            return None
        v = float(x)
    elif (type(x).__module__ == "numpy"
            and type(x).__name__ in (
                "float64", "float32", "int64", "int32")):
        v = float(x.item())
    else:
        return None
    return v if _isfinite(v) else None


def _dir_ok(d):
    # Exact types: a class NAMED int64 with a lying __int__
    # passed the old type-name check (scripts7a).
    if type(d) is int:
        return d in (1, -1)
    return (type(d).__module__ == "numpy"
            and type(d).__name__ in ("int64", "int32")
            and int(d.item()) in (1, -1))


def _idx_ok(i, n):
    if type(i) is int:
        v = i
    elif (type(i).__module__ == "numpy"
            and type(i).__name__ in ("int64", "int32")):
        v = int(i.item())
    else:
        return False
    return type(n) is int and 0 <= v < n

def simulate(o, h, l, c, t, d, atr):
    """Enter open t+1 in direction d; stop 1 ATR, target 1.5R."""
    if (not _dir_ok(d) or not _idx_ok(t, len(c))
            or _fin(atr) is None or not float(atr) > 0
            or t + 1 >= len(c)):
        return None
    d, atr = int(d), float(atr)
    if SPREAD / atr > 0.10 or atr > 1e6:
        # Epsilon ATR minted -2.4e8R; absurd ATR a free pass.
        return None
    try:
        o, h, l, c = (np.asarray(x, dtype=float)
                      for x in (o, h, l, c))
    except (TypeError, ValueError):
        return None
    if not (o.ndim == h.ndim == l.ndim == c.ndim == 1
            and len(o) == len(h) == len(l) == len(c)
            and np.isfinite(o).all() and np.isfinite(h).all()
            and np.isfinite(l).all() and np.isfinite(c).all()
            and (c > 0).all() and (h >= c).all()
            and (l <= c).all() and (h >= l).all()
            and (o >= l).all() and (o <= h).all()):
        # NaN/negative/impossible bars minted NaN or fake R.
        return None
    entry = o[t + 1]
    risk = atr
    stop = entry - d * risk
    target = entry + d * 1.5 * risk
    end = min(len(c) - 1, t + HOLD)
    for k in range(t + 1, end + 1):
        # scripts9b: a bar opening beyond the stop fills at
        # its open (gap), never at the stop price (-1R).
        if d == 1:
            if l[k] <= stop:
                return (min(stop, o[k]) - entry) / risk \
                    - SPREAD / risk
            if h[k] >= target:
                return 1.5 - SPREAD / risk
        else:
            if h[k] >= stop:
                return (entry - max(stop, o[k])) / risk \
                    - SPREAD / risk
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
    # scripts9b: corrupt R dropped upstream censors the
    # sample — survivors cannot mint EARNS/INVERTS.
    for _leg in (a, ag, base):
        _nf = _leg.get("nonfinite", 0)
        if type(_nf) is not int or _nf != 0:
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
                            min_target_r=1.5)
    eng = _QMEngine(p)
    touches = []
    for t in range(len(df)):
        touches += eng.process(o, h, l, c, t, collect=True)
    rows, aligned, against = [], {}, {}
    filtered = sim_none = 0
    for tc in touches:
        if (_fin(tc.target_r) is None or tc.target_r < 1.5
                or _fin(tc.risk) is None or tc.risk <= 0
                or not _dir_ok(tc.direction)
                or not _idx_ok(tc.touch_index, len(df))):
            filtered += 1
            continue
        sim = _simulate(dataclasses.replace(tc, min_target_r=1.5),
                        o, h, l, c)
        if sim is None:
            sim_none += 1
            continue
        r = sim[3]  # net: _simulate charged SPREAD/risk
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
    kept = no(rows)
    base = stats(kept)
    accounting = {
        "touches": len(touches), "filtered": filtered,
        "sim_none_censored": sim_none, "rows": len(rows),
        "overlap_dropped": len(rows) - len(kept),
        "kept": len(kept)}
    assert accounting["touches"] == (
        filtered + sim_none + len(rows)), accounting
    out = {"baseline_qm": base, "patterns": {},
           "population": accounting,
           "population_basis": (
               f"QM {tf} touches, clock params widened, "
               "min_target_r=1.5, spread $0.24 charged once "
               "inside _simulate, non-overlap by "
               "max_hold_bars; pre-fix QM rows stale, "
               "rerun supersedes, never adjust")}
    for name in sorted(set(aligned) | set(against)):
        a = stats(no(aligned.get(name, [])))
        ag = stats(no(against.get(name, [])))
        out["patterns"][name] = {
            "aligned": a, "against": ag,
            "delta_vs_baseline": (
                round(a["exp"] - base["exp"], 3)
                if a["n"] and base["n"] else None)}
    return out


def _write_report(path, text) -> bool:
    """Report write that cannot write through an alias
    (scripts7a): the pre-compute symlink check left hardlink
    truncation, ancestor-symlink and swap-to-symlink during
    the long measurement open.  O_NOFOLLOW + fstat nlink on
    the OPEN fd closes all three; False = refused, victim
    untouched."""
    import os as _os
    import stat as _stat
    p = Path(path)
    try:
        absolute = p if p.is_absolute() else Path.cwd() / p
        if p.is_symlink() or any(
                a.is_symlink() for a in absolute.parents):
            return False
        fd = _os.open(p, _os.O_WRONLY | _os.O_CREAT
                      | getattr(_os, "O_NOFOLLOW", 0) | getattr(_os, "O_NONBLOCK", 0), 0o644)
    except OSError:
        return False
    try:
        st = _os.fstat(fd)
        if not _stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
            return False
        _os.ftruncate(fd, 0)
        view = memoryview(text.encode())
        while view:
            view = view[_os.write(fd, view):]
        return True
    except OSError:
        return False
    finally:
        _os.close(fd)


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
        print(f"population QM_{tf}: "
              f"{result[f'QM_{tf}']['population']}")
        print(result[f"QM_{tf}"]["population_basis"])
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
    if not sum(result[f"QM_{tf}"]["baseline_qm"]["n"]
               for tf in ("M5", "M15")):
        # QM populations measured zero on both clocks: an
        # exit-0 report would cite QM rows that do not
        # exist.  Named inconclusive, report untouched.
        print("INCONCLUSIVE: QM population zero on M5 and "
              "M15 — report not overwritten")
        return 3
    out = Path.home() / "workspace/gs-candles-verify/replay.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.is_symlink() or (out.exists() and not out.is_file()):
        raise SystemExit(f"refusing symlinked report path: {out}")
    if not _write_report(out, json.dumps(
            result, indent=1, default=str, allow_nan=False)):
        raise SystemExit(f"refusing aliased report: {out}")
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
