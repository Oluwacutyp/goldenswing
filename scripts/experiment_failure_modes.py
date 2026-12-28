#!/usr/bin/env python3
"""Failure-mode diagnosis runner: direction failure vs timing failure.

Reuses each killed strategy's own scanner/simulator, diagnoses every
clean initial-stop loser, and prints the per-strategy splits with
halves plus the verdict (flip-candidate / refine-entry / stays-buried).
Ends with the random-entry control that calibrates the classifier.

    python3 scripts/experiment_failure_modes.py
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.backtest.data import load_gold_h1
from goldenswing.experiments.failure_modes import (
    StrategyDiagnosis, run_all, run_random_control, verdict,
)



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

def _pct(a: int, b: int) -> str:
    # Junk counts (nan/bool/negative) are n/a, never nan% printed.
    for v in (a, b):
        if isinstance(v, bool) or not isinstance(v, (int, float)) \
                or not math.isfinite(float(v)) or v < 0:
            return "n/a"
    return f"{100.0 * a / b:.1f}%" if b else "n/a"


def _print_diags(diags: list[StrategyDiagnosis]) -> None:
    for dg in diags:
        sp = dg.split()
        classified = sp["direction"] + sp["timing"] + sp["neither"]
        print(f"\n=== {dg.strategy} ===")
        print(f"signals={dg.n_signals} trades={dg.n_trades} "
              f"losers={dg.n_losers} other_exits={dg.n_other_exits} "
              f"diagnosed={len(dg.records)}")
        print(f"direction={sp['direction']} ({_pct(sp['direction'], classified)})  "
              f"timing={sp['timing']} ({_pct(sp['timing'], classified)})  "
              f"neither={sp['neither']} ({_pct(sp['neither'], classified)})  "
              f"insufficient={sp['insufficient']}")
        halves = dg.split_by_half()
        for h in ("H1", "H2"):
            s = halves[h]
            c = s["direction"] + s["timing"] + s["neither"]
            print(f"  {h}: direction={s['direction']} timing={s['timing']} "
                  f"neither={s['neither']} insufficient={s['insufficient']} "
                  f"(classified={c})")
        print(f"verdict: {verdict(sp)}")
        timing = [r for r in dg.records if r.kind.value == "timing"]
        if timing:
            sess: dict[str, int] = {}
            for r in timing:
                sess[r.session] = sess.get(r.session, 0) + 1
            def _med(vals):
                vals = sorted(v for v in vals if v is not None
                              and isinstance(v, (int, float))
                              and not isinstance(v, bool)
                              and math.isfinite(float(v)))
                return (f"{vals[len(vals) // 2]:.2f}R"
                        if vals else "n/a")
            print(f"  timing-failure sessions: {sess}  "
                  f"median net drift_24="
                  f"{_med([r.drift_24 for r in timing])}  "
                  f"median max recovery="
                  f"{_med([r.max_recovery_24 for r in timing])}")


def main() -> int:
    print(_reg_basis.basis_line("experiment_failure_modes.py", label="counts_only_no_trade_rows"))
    diags = run_all()
    if not diags:
        print("INCONCLUSIVE: no strategies diagnosed")
        return 3
    _print_diags(diags)
    print("\n\n########## CLASSIFIER CALIBRATION: random-entry control ##########")
    df = load_gold_h1()
    control = run_random_control(df)
    if not control:
        print("INCONCLUSIVE: random control produced no diagnosis")
        return 3
    _print_diags(control)
    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: experiment_failure_modes.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: experiment_failure_modes.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
