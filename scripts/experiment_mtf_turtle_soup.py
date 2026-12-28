#!/usr/bin/env python3
"""Hierarchical Turtle Soup: H1 buy-side sweep + LTF bearish MSS entry.

The H1-only Turtle Soup failed (-17.2%, PF 0.19). The mining says the
pattern needs multi-TF structure: HTF takes the liquidity, LTF confirms
the shift. This tests both M15 and M5 as the entry timeframe.

Design:
  H1: buy-side sweep detected (wick above highs, close back below)
  LTF (M15/M5): first bearish CHoCH/BOS after the sweep = entry trigger
  Entry: next LTF open after the MSS bar
  Stop: H1 swept extreme + 0.30x H1 ATR (wide for gold's spikes)
  Target: nearest sell-side liquidity (from H1 pools below)

Compares M15-entry vs M5-entry vs the failed H1-only version.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.backtest.harness import simulate_signal_v2
from goldenswing.backtest.mtf_data import fetch_ltf_window, load_oanda
from goldenswing.features.engine import read_and_featurize
from goldenswing.golden.detector import DetectorConfig, GoldenSwingDetector
from goldenswing.reader.reader import MarketReader

START = "2022-01-01T00:00:00Z"
END = "2024-10-01T00:00:00Z"



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

def find_ltf_mss(sweep_time: pd.Timestamp, ltf: str,
                 max_h1_bars: int = 12) -> tuple | None:
    """First bearish CHoCH/BOS on LTF after the H1 sweep.

    Returns (entry_time, entry_price_hint) or None.
    """
    m5_per_h1 = {"M15": 4, "M5": 12, "M1": 60}[ltf]
    bars_after = max_h1_bars * m5_per_h1 + 10
    ldf = fetch_ltf_window(sweep_time, ltf, bars_before=5,
                           bars_after=bars_after)
    if len(ldf) < 10:
        return None
    reader = MarketReader()
    states = reader.read(ldf)
    # sweep bar time on LTF: first LTF bar at/after the H1 sweep close
    sweep_close = sweep_time + pd.Timedelta(hours=1)
    for s in states:
        if s.timestamp < sweep_close:
            continue
        ev = s.last_structure_event
        if ev is None:
            continue
        # bearish MSS after the sweep: CHoCH down or BOS down
        if ev.direction == -1 and ev.index >= 0:
            # event must be after the sweep (compare timestamps)
            # find the event bar's timestamp
            evt_time = ldf.index[ev.index] if ev.index < len(ldf) else None
            if evt_time is None or evt_time < sweep_close:
                continue
            # entry at next LTF open after the MSS bar
            entry_idx = ev.index + 1
            if entry_idx >= len(ldf):
                return None
            return ldf.index[entry_idx], float(ldf["open"].iloc[entry_idx])
    return None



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

def _short_outcome(df, start_idx, entry, inv, targets):
    """Short R outcome or None (scripts9b seam).

    The inline main divided by epsilon risk (timeout/target
    minted ~1e11R), accepted a stop on the wrong side of a
    short (+1R), foreign-scale prices and stale far targets,
    and booked gap-through stops at the stop price.  Risk
    floor is the live friction gate: spread 0.24 / risk
    <= 0.10.  Stop-first, 72-bar timeout, cost applied by
    the caller as before.
    """
    if (not _idx_ok(start_idx, len(df))
            or _fin(entry) is None or _fin(inv) is None):
        return None
    entry, inv = float(entry), float(inv)
    risk = inv - entry
    if not (50 <= entry <= 20000 and 50 <= inv <= 20000
            and risk >= 2.4):
        return None
    tgts = []
    for t in targets or []:
        if _fin(t) is None or not 50 <= float(t) <= 20000 \
                or not entry - 10 * risk <= float(t) < entry:
            return None
        tgts.append(float(t))
    try:
        o = df["open"].to_numpy(float)
        hi = df["high"].to_numpy(float)
        lo = df["low"].to_numpy(float)
        cl = df["close"].to_numpy(float)
    except (KeyError, TypeError, ValueError):
        return None
    if not (np.isfinite(o).all() and np.isfinite(hi).all()
            and np.isfinite(lo).all() and np.isfinite(cl).all()
            and (cl >= 50).all() and (cl <= 20000).all()
            and (hi >= cl).all() and (lo <= cl).all()
            and (hi >= lo).all() and (o >= lo).all()
            and (o <= hi).all()):
        return None
    if start_idx >= len(df) - 1:
        return None
    for k in range(start_idx, min(start_idx + 72, len(df))):
        if hi[k] >= inv:
            return (entry - max(inv, o[k])) / risk
        for t in tgts:
            if lo[k] <= t:
                return (entry - t) / risk
    end = min(start_idx + 71, len(df) - 1)
    return (entry - cl[end]) / risk


def main() -> int:
    print(_reg_basis.basis_line("experiment_mtf_turtle_soup.py"))
    print("loading H1 ...", flush=True)
    df = load_oanda("H1", START, END)
    states = read_and_featurize(df, {})
    # find H1 buy-side sweeps (direction == -1)
    sweeps = []
    for s in states:
        sw = s.last_sweep
        if sw is not None and sw.direction == -1 and s.sweep_age == 0:
            # sweep just happened (age 0 = this bar)
            sweeps.append((s, sw))
    print(f"{len(sweeps)} H1 buy-side sweeps", flush=True)
    if not sweeps:
        print("INCONCLUSIVE: no sweeps")
        return 3

    for ltf in ["M15", "M5"]:
        entries = []
        for s, sw in sweeps:
            # H1 sweep bar timestamp
            st = df.index[s.index]
            found = find_ltf_mss(st, ltf)
            if found is None:
                continue
            entry_time, entry_px = found
            # build a synthetic signal for simulation
            # stop above the H1 swept extreme
            inv = sw.extreme + 0.30 * s.atr
            # find H1 pools below for targets
            targets = [p.price for p in s.pools_below[:3]]
            entries.append({
                "sweep_time": st, "entry_time": entry_time,
                "entry_px": entry_px, "inv": inv, "targets": targets,
                "atr": s.atr, "sweep_extreme": sw.extreme,
            })
        print(f"{ltf}: {len(entries)} LTF-confirmed entries", flush=True)
        # simulate each on H1 data from entry time
        # (simplified: enter at LTF price, stop at H1 inv, H1 targets)
        results = []
        invalid = 0
        for e in entries:
            try:
                h1_idx = df.index.get_indexer([e["entry_time"]],
                                              method="ffill")[0]
            except Exception:
                invalid += 1
                continue
            outcome = _short_outcome(
                df, int(h1_idx), e["entry_px"], e["inv"],
                e["targets"])
            if outcome is None:
                invalid += 1
                continue
            results.append(outcome)
        if results:
            rs = np.array(results)
            # apply 0.5% cost per trade (approx)
            _rs, _nf, _cen = _finite_rs(list(rs - 0.02))
            rs = np.array(_rs)
            net = (np.prod(1 + 0.01 * rs) - 1) * 100 if len(rs) else 0.0
            _loss = abs(rs[rs < 0].sum()) if len(rs) else 0.0
            pf = rs[rs > 0].sum() / _loss if _loss else None
            print(f"  {ltf} hierarchical: n={len(rs)} "
                  f"invalid={invalid + _nf + _cen} net={net:.1f}% "
                  f"PF={pf if pf is None else round(pf, 2)} win={np.mean(rs > 0):.0%} "
                  f"avgR={rs.mean():.3f}", flush=True)
        else:
            print(f"  {ltf}: no trades", flush=True)
    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: experiment_mtf_turtle_soup.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: experiment_mtf_turtle_soup.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
