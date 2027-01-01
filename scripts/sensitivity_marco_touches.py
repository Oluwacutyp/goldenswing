"""Sensitivity: Marco variant B book vs engineered-touch threshold."""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from goldenswing.backtest.data import load_gold_h1  # noqa: E402
from goldenswing.backtest.harness import (book_metrics, build_book,  # noqa: E402
                                          slice_stats)
from goldenswing.experiments import marco_sweep as M  # noqa: E402
from goldenswing.experiments.marco_sweep import _years  # noqa: E402
from goldenswing.features.engine import read_and_featurize  # noqa: E402
from goldenswing.golden.detector import (DetectorConfig,  # noqa: E402
                                         GoldenSwingDetector)



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

def main(argv=None) -> int:
    if argv is not None and (type(argv) not in (list, tuple)
            or any(type(t) is not str for t in argv)):
        print('usage: sensitivity_marco_touches.py '
              '(no arguments)', file=sys.stderr)
        return 2
    argv = list([] if argv is None else argv)
    if argv in (["-h"], ["--help"]):
        print('usage: sensitivity_marco_touches.py '
              '(no arguments)')
        return 0
    print(_reg_basis.basis_line("sensitivity_marco_touches.py"))
    print(_reg_basis.basis_line("sensitivity_marco_touches.py", secondary=True))
    if argv:
        print('usage: sensitivity_marco_touches.py '
              '(no arguments)', file=sys.stderr)
        return 2
    df = load_gold_h1()
    if not len(df):
        print("INCONCLUSIVE: 0 bars — no sensitivity measurement")
        return 3
    states = read_and_featurize(df)
    det = GoldenSwingDetector(DetectorConfig(
        require_sweep_confirmation=True, daily_veto=True))
    yrs = _years(df)
    n = len(df)
    print(f"bars={n}")
    measured = 0
    for mt in (2, 3, 4, 5, 6):
        hits = M.scan_variant(df, states, det, "B", min_touches=mt)
        outcomes = M.simulate_hits(df, hits, "B")
        book = build_book(outcomes, 0.0)
        bm = book_metrics(book, yrs)
        sh = slice_stats(outcomes)
        if sh["n"] or bm["trades"]:
            measured += 1
        if not sh["n"] and not bm["trades"]:
            print(f"min_touches={mt}: hits={len(hits)} "
                  f"INCONCLUSIVE (no sample)")
            continue
        pf = ("n/a(no losses)" if bm["pf"] == float("inf")
              else f"{bm['pf']:.2f}")
        print(f"min_touches={mt}: hits={len(hits)} "
              f"shadow_n={sh['n']} avgR={sh['avg_r']:+.3f} "
              f"book_trades={bm['trades']} ret={bm['return_pct']:+.2f}% "
              f"pf={pf} wr={bm['win_rate']:.1f}%")

    if not measured:
        print('INCONCLUSIVE: no min_touches cell '
              'measured a sample')
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
