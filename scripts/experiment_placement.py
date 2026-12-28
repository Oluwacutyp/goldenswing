#!/usr/bin/env python3
"""Placement review runner: the same market objects in practitioner roles,
plus the INVERSE check (opposite direction, same trigger, mirrored stop).

T1 failed-pattern continuation (Turtle Soup) | T2 pin-wick violation |
T3 failed zone-retest (ICT breaker).  2y GC=F H1, repo conventions.
Sweeps fail_bars {8,12,16}: a placement (or inverse) is only real if it
survives both window halves AND the parameter variants.
"""

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.experiments.placement import (
    run_placement, wedge_breakout_drift)
from goldenswing.backtest.data import load_gold_h1
from goldenswing.features.engine import read_and_featurize



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

def _f(x, spec="+.3f"):
    if isinstance(x, bool) or x is None:
        return "n/a"
    try:
        v = float(x)
    except (TypeError, ValueError):
        return "n/a"
    return format(v, spec) if math.isfinite(v) else "n/a"


def main() -> int:
    print(_reg_basis.basis_line("experiment_placement.py"))
    for fb in (8, 12, 16):
        rep = run_placement(fail_bars=fb)
        print(f"=== fail_bars={fb} "
              f"(bars={rep.bars} {rep.start} -> {rep.end}) ===")
        print(f"{'probe':<20}{'n':>6}{'win%':>7}{'avgR':>8}{'PF':>7}"
              f"{'H1':>8}{'H2':>8}")
        for p in rep.probes:
            if not p.n_trades:
                print(f"{p.name:<20}{0:>6} INCONCLUSIVE (no sample)")
                continue
            pf = "n/a" if p.pf == float("inf") else _f(p.pf, ".2f")
            win = _f(p.win_rate * 100
                     if isinstance(p.win_rate, (int, float))
                     and not isinstance(p.win_rate, bool) else None,
                     ".1f")
            print(f"{p.name:<20}{p.n_trades:>6}{win:>6}%"
                  f"{_f(p.avg_r):>8}{pf:>7}{_f(p.h1_avg_r):>8}"
                  f"{_f(p.h2_avg_r):>8}")
        print()
    # Wedge breakout-direction drift (#30 placement): diagnostic, not a book.
    df = load_gold_h1()
    if not len(df):
        print("INCONCLUSIVE: 0 bars — no placement measurement")
        return 3
    states = read_and_featurize(df)
    w = wedge_breakout_drift(df, states)
    print("=== wedge breakout-direction drift (placement for #30) ===")
    print(f"wedges detected: {w['n_wedges']}")
    for key in ("all", "in_trend", "counter"):
        d = w[key]
        if not d["n"]:
            print(f"  {key:<9} n=0 INCONCLUSIVE (no sample)")
            continue
        print(f"  {key:<9} n={d['n']:>3} "
              f"mean_drift={_f(d['mean_drift'])} ATR "
              f"win={_f(d['win_rate'], '.1f')}%")
    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: experiment_placement.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: experiment_placement.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
