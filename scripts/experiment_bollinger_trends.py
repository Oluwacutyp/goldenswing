#!/usr/bin/env python3
"""Bollinger trend states, measured.

Q1 squeeze -> expansion (magnitude vs baseline, breakout drift, HTF-bias
   direction, tradable breakout book) |
Q2 walk-the-band as continuation entry context (anchor shadow split) |
Q3 band-rejection wick drift.  2y GC=F H1, repo conventions, all causal.
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.experiments.bollinger_trends import run_bollinger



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
    """Finite formatted, else n/a — never nan/inf in a report."""
    if isinstance(x, bool) or x is None:
        return "n/a"
    try:
        v = float(x)
    except (TypeError, ValueError):
        return "n/a"
    return format(v, spec) if math.isfinite(v) else "n/a"


def main() -> int:
    print(_reg_basis.basis_line("experiment_bollinger_trends.py"))
    print(_reg_basis.basis_line("experiment_bollinger_trends.py", secondary=True))
    print(_reg_basis.basis_line("experiment_bollinger_trends.py", basis="halves"))
    rep = run_bollinger()
    if not rep.bars:
        print("INCONCLUSIVE: 0 bars — no bollinger measurement")
        return 3
    print(f"=== bars={rep.bars} {rep.start} -> {rep.end} "
          f"({_f(rep.years, '.2f')}y) ===")

    s = rep.squeeze
    print("\n--- Q1 squeeze -> expansion ---")
    print(f"episodes: {s.n_episodes}")
    print(f"24-bar |move|/ATR: {_f(s.mag_mean_atr, '.3f')} "
          f"(random-bar baseline {_f(s.mag_base_mean_atr, '.3f')})")
    print(f"breakouts: {s.n_breakouts}  drift24/ATR: "
          f"{_f(s.brk_drift_mean_atr, '.3f')}  win: {_f(s.brk_win_rate * 100, '.1f')}%")
    print(f"HTF-bias direction hit: {_f(s.ctx_hit_rate * 100, '.1f')}% "
          f"(n={s.ctx_n})")
    b = s.book
    print(f"breakout book: trades={b.get('trades')} "
          f"win={_f(b.get('win_rate'), '.1f')}% PF={_f(b.get('pf'), '.2f')} "
          f"ret={_f(b.get('return_pct'), '+.2f')}% "
          f"MaxDD={_f(b.get('max_dd_pct'), '.2f')}% "
          f"Sharpe={_f(b.get('sharpe'), '.2f')} avgR={_f(b.get('avg_r'), '+.3f')}")
    print(f"  H1: n={s.breakout_n_h1} "
          f"ret={_f(s.book_h1.get('return_pct'), '+.2f')}%  "
          f"H2: n={s.breakout_n_h2} "
          f"ret={_f(s.book_h2.get('return_pct'), '+.2f')}%")

    w = rep.walk
    print("\n--- Q2 walk-the-band entry context (anchor shadow) ---")
    print(f"walk==dir: n={w.n_with} avgR={_f(w.avg_r_with, '+.3f')} "
          f"PF={_f(w.pf_with, '.2f')} win={_f(w.win_with * 100, '.1f')}% "
          f"(H1 {_f(w.avg_r_with_h1, '+.3f')} / H2 {_f(w.avg_r_with_h2, '+.3f')})")
    print(f"no walk  : n={w.n_without} avgR={_f(w.avg_r_without, '+.3f')} "
          f"PF={_f(w.pf_without, '.2f')} win={_f(w.win_without * 100, '.1f')}%")

    r = rep.rejection
    print("\n--- Q3 band-rejection wick drift (ATR, rejection dir) ---")
    print(f"events: {r.n_events}  d8={_f(r.drift_8, '+.3f')} "
          f"d12={_f(r.drift_12, '+.3f')} d24={_f(r.drift_24, '+.3f')} "
          f"(base |d24|={_f(r.base_24, '.3f')}) win24={_f(r.win_24 * 100, '.1f')}%")
    print(f"  H1 d24={_f(r.drift_24_h1, '+.3f')}  H2 d24={_f(r.drift_24_h2, '+.3f')}")


    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: experiment_bollinger_trends.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: experiment_bollinger_trends.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
