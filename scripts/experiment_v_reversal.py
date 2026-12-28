#!/usr/bin/env python3
"""V-reversal (V-top) short experiment.

From practitioner mining: the parabolic-exhaustion short.
- Parabolic rise: price accelerates upward (5+ bars, >2x ATR gain)
- Climax bar: large range (>1.5x ATR), the blowoff top
- Trigger: next bar closes below the climax bar's low
- Entry: at the trigger close (or next open)
- Stop: above the climax high
- Target: 2R (or measured move)

This is a momentum-exhaustion pattern, distinct from liquidity-sweep
(Turtle Soup) and S/R-flip approaches. The user specifically flagged
the reverse-V as a candidate short strategy.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.backtest.mtf_data import load_oanda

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

def find_v_tops(df: pd.DataFrame) -> list[dict]:
    """Find V-top reversal setups."""
    close = df["close"].values
    high = df["high"].values
    low = df["low"].values
    open_ = df["open"].values
    # ATR(14) for scale
    tr = np.maximum(high - low,
                    np.maximum(abs(high - np.roll(close, 1)),
                               abs(low - np.roll(close, 1))))
    atr = pd.Series(tr).rolling(14).mean().values

    setups = []
    for i in range(10, len(df) - 2):
        a = atr[i]
        if not np.isfinite(a) or a <= 0:
            continue
        # 1. parabolic rise: close[i] > close[i-5] by > 2x ATR
        #    and accelerating (last 2 bars gain > first 3 bars gain)
        gain_5 = close[i] - close[i - 5]
        if gain_5 < 2.0 * a:
            continue
        gain_last2 = close[i] - close[i - 2]
        gain_first3 = close[i - 2] - close[i - 5]
        if gain_last2 < gain_first3 * 1.2:  # must be accelerating
            continue
        # 2. climax bar: range > 1.5x ATR (blowoff)
        climax_range = high[i] - low[i]
        if climax_range < 1.5 * a:
            continue
        # 3. trigger: next bar closes below climax low
        if close[i + 1] < low[i]:
            setups.append({
                "index": i + 1,
                "entry": float(close[i + 1]),
                "stop": float(high[i] + 0.2 * a),  # above climax high
                "atr": float(a),
                "climax_high": float(high[i]),
                "climax_low": float(low[i]),
            })
    return setups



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

def _short_outcome(df, start_idx, entry, stop):
    """V-top short R outcome or None (scripts9b seam).

    Inline main divided the timeout by epsilon risk, booked
    +1R when the stop sat below a short entry (hi >= stop on
    bar one), and booked gap-through stops at -1R.  Risk
    floor is the live friction gate (0.24 / risk <= 0.10);
    target 2R, stop-first, 72-bar timeout, cost by caller.
    """
    if (not _idx_ok(start_idx, len(df))
            or _fin(entry) is None or _fin(stop) is None):
        return None
    entry, stop = float(entry), float(stop)
    risk = stop - entry
    if not (50 <= entry <= 20000 and 50 <= stop <= 20000
            and risk >= 2.4):
        return None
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
        if hi[k] >= stop:
            return (entry - max(stop, o[k])) / risk
        if lo[k] <= entry - 2 * risk:
            return 2.0
    end = min(start_idx + 71, len(df) - 1)
    return (entry - cl[end]) / risk


def main() -> int:
    print(_reg_basis.basis_line("experiment_v_reversal.py"))
    print("loading H1 ...", flush=True)
    df = load_oanda("H1", START, END)
    setups = find_v_tops(df)
    print(f"{len(setups)} V-top setups", flush=True)
    if not setups:
        print("INCONCLUSIVE: no V-top setups")
        return 3

    results = []
    invalid = 0
    for s_ in setups:
        r = _short_outcome(df, s_["index"], s_["entry"],
                           s_["stop"])
        if r is None:
            invalid += 1
            continue
        results.append(r - 0.02)  # cost

    if results:
        _rs, _nf, _cen = _finite_rs(results)
        rs = np.array(_rs)
        net = (np.prod(1 + 0.01 * rs) - 1) * 100 if len(rs) else 0.0
        _loss = abs(rs[rs < 0].sum()) if len(rs) else 0.0
        pf = rs[rs > 0].sum() / _loss if _loss else None
        print(f"V-TOP SHORT: n={len(rs)} invalid={invalid + _nf + _cen} net={net:.1f}% PF={pf if pf is None else round(pf, 2)} "
              f"win={np.mean(rs > 0):.0%} avgR={rs.mean():.3f}", flush=True)
    else:
        print("no V-top setups found", flush=True)
    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: experiment_v_reversal.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: experiment_v_reversal.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
