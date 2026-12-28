"""Run the QQQ opening-range breakout + retest experiment on both grids."""
from __future__ import annotations

import math
import sys
from pathlib import Path

# Repo root, never cwd: "." let the operator's directory shadow
# the goldenswing package.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.experiments.opening_range import run_experiment



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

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
    return v if math.isfinite(v) else None


def _row(name: str, v: dict) -> str:
    n = _fin(v.get("trades"))
    vals = [_fin(v.get(k)) for k in
            ("win_rate", "avg_r", "return_pct", "max_dd_pct",
             "sharpe", "avg_hold")]
    pf = v.get("pf")
    pf_s = "n/a(no losses)" if pf == float("inf") else (
        f"{_fin(pf):5.2f}" if _fin(pf) is not None and _fin(pf) >= 0
        else "invalid")
    if n is None or n < 0 or n != int(n) or any(
            x is None for x in vals) or pf_s == "invalid":
        return f"{name:34s} invalid"
    if n == 0:
        return f"{name:34s} n=0 INCONCLUSIVE (no sample)"
    return (f"{name:34s} n={v['trades']:3d} "
            f"win={v['win_rate']:5.1f}% pf={pf_s} "
            f"avgR={v['avg_r']:+.3f} ret={v['return_pct']:+7.2f}% "
            f"dd={v['max_dd_pct']:5.2f}% shr={v['sharpe']:+.2f} "
            f"hold={v['avg_hold']:4.1f}b")


def main() -> int:
    print(_reg_basis.basis_line("experiment_opening_range.py"))
    print(_reg_basis.basis_line("experiment_opening_range.py", basis="variant_shadow"))
    failed = []
    for grid in ("5m", "1m"):
        try:
            r = run_experiment(grid=grid)
        except RuntimeError as e:
            # A failed grid used to be skipped and the run still
            # exited 0 — a half-measurement read as success.
            print(f"[{grid}] FAILED: {e}")
            failed.append(grid)
            continue
        print(f"\n=== QQQ opening-range, grid={grid} ===")
        print(f"bars={r.bars}  {r.start} -> {r.end}")
        print(f"sessions={r.n_sessions} setups={r.n_setups} "
              f"fills={r.n_fills} cancelled={r.n_cancelled} "
              f"gated={r.n_gated} bias_blocked={r.n_bias_blocked}")
        for name in sorted(r.variants):
            print(_row(name, r.variants[name]))
    if failed:
        print(f"INCOMPLETE: grid(s) {failed} failed")
        return 1
    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: experiment_opening_range.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: experiment_opening_range.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
