"""Replay: sweep-reclaim (tradewsamet) on the real MT5 export.

Usage: python scripts/sweep_reclaim_replay.py [export_dir]
Prints headline + ablations + grade splits as JSON.  Spread
$0.24/trade charged in R, stop-first, hold 64 M15 bars.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goldenswing.playbooks.sweep_reclaim import detect, simulate

# Default only: argv parsed in main(), not captured at import.
EXPORT = Path.home() / "workspace/gs-mt5-export-20261211"


def load(tf: str) -> pd.DataFrame:
    f = next(EXPORT.glob(f"mt5-{tf}-*.csv"))
    return pd.read_csv(f, parse_dates=["time"]).reset_index(drop=True)



from math import isfinite as _isfinite


def _finite_rs(rs):
    """(clean, nonfinite, censored): finite numeric R only.

    bool/str/NaN/inf/lying subclasses are dropped and counted,
    never coerced into expectancy or PF; None (invalid/timeout
    simulate) is censored, counted, never silently vanished
    from the denominator story.  |R|>1e6 is corrupt.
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
    """Finite float or None; exact plain/numpy numbers only — a
    float subclass lies through __float__ (stored -5 claims
    +999) and can flip between check and use (scripts7c)."""
    if type(x).__module__ not in ("builtins", "numpy") \
            or type(x).__name__ not in (
                "int", "float", "int64", "int32",
                "float64", "float32"):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if _isfinite(v) else None


def _dir_ok(d):
    return (type(d).__module__ in ("builtins", "numpy") and type(d).__name__ in ("int", "int64", "int32")) and int(d) in (1, -1)


def _idx_ok(i, n):
    return ((type(i).__module__ in ("builtins", "numpy") and type(i).__name__ in ("int", "int64", "int32"))
            and 0 <= int(i) < n)

def stats(rs) -> dict:
    _clean, _nf, _cen = _finite_rs(list(rs) if rs is not None else [])
    rs = np.asarray(_clean, dtype=float)
    if len(rs) == 0:
        return {"n": 0, "nonfinite": _nf, "censored": _cen}
    gp, gl = rs[rs > 0].sum(), -rs[rs < 0].sum()
    half = len(rs) // 2
    return {"n": len(rs), "nonfinite": _nf, "censored": _cen, "win": round(float((rs > 0).mean()), 3),
            "exp": round(float(rs.mean()), 3),
            "pf": round(float(gp / gl), 2) if gl > 0 else None,
            "total": round(float(rs.sum()), 1),
            "h1": round(float(rs[:half].mean()), 3) if half else None,
            "h2": round(float(rs[half:].mean()), 3)}


def main(argv=None) -> int:
    global EXPORT
    import argparse
    ap = argparse.ArgumentParser(
        description="Sweep-reclaim replay [export_dir]",
        allow_abbrev=False)
    ap.add_argument("export_dir", nargs="?",
                    default=str(EXPORT))
    _parsed = ap.parse_args(argv).export_dir
    if not str(_parsed).strip():
        print('export_dir must not be blank',
              file=sys.stderr)
        return 2
    EXPORT = Path(_parsed)
    m15, h1 = load("M15"), load("H1")
    if not len(m15) or not len(h1):
        print("INCONCLUSIVE: empty export frame")
        return 3
    out = {}
    for name, kw in [("his_defaults", {}),
                     ("no_bias", {"bias": False}),
                     ("target_1.5R", {"target_r": 1.5}),
                     ("strict_Aplus_only", {"min_score": 80}),
                     ("balanced_Aplus_A", {"min_score": 65})]:
        sigs = detect(m15, h1, **kw)
        rs = [simulate(m15, s) for s in sigs]
        out[name] = stats(rs)
        if name == "his_defaults":
            out["long"] = stats([r for s, r in zip(sigs, rs)
                                 if s.direction > 0])
            out["short"] = stats([r for s, r in zip(sigs, rs)
                                  if s.direction < 0])
            for g in ("A+", "A", "B"):
                out[f"grade_{g}"] = stats(
                    [r for s, r in zip(sigs, rs) if s.grade == g])
    print(json.dumps(out, indent=1, allow_nan=False))
    if not out["his_defaults"]["n"]:
        print("INCONCLUSIVE: no sweep-reclaim signals")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
