"""Replay composed trend-following system on the real export.

Entry TFs H1/M15/M5 (D1/H4 direction).  Primary gate: every entry
method x every exit mode.  Gate ablations on combined entries.
"""
import argparse
import json

from goldenswing.playbooks.strategy_breadth import load
from goldenswing.playbooks.trend_following import (
    EXIT_MODES,
    GATES,
    METHODS,
    TrendContext,
    gen_entries,
    run_variant,
)



# Row basis stamping (unstamped-replay audit).
import importlib.util as _ilu_basis
from pathlib import Path as _Path_basis
_spec_basis = _ilu_basis.spec_from_file_location(
    "_gs_spread_naming_basis",
    _Path_basis(__file__).with_name("spread_naming.py"))
_sn_basis = _ilu_basis.module_from_spec(_spec_basis)
_spec_basis.loader.exec_module(_sn_basis)


def _basis(row, source, rule, scope="population"):
    return _sn_basis.basis_named_row(
        row, source, overlap=(rule, scope),
        charged=(0.24,) if source == _FLAT else ())


_FLAT = _sn_basis.FLAT_SPREAD_SOURCE

def main(argv=None):
    # argv used to be ignored: --help/junk started a full replay.
    argparse.ArgumentParser(description=__doc__, allow_abbrev=False).parse_args(argv)
    frames = {tf: load(tf) for tf in ("D1", "H4", "H1", "M15", "M5")}
    out = {}
    for tf in ("H1", "M15", "M5"):
        ctx = TrendContext(frames, tf)
        out[tf] = {}
        entries = gen_entries(ctx, "primary")
        for method in METHODS:
            out[tf][method] = {
                mode: _basis(run_variant(
                    ctx, entries[method], mode),
                    _FLAT, "sequential_exit_bar_v1",
                    "per_variant")
                for mode in EXIT_MODES}
        out[tf]["gates_combined"] = {}
        for gate in GATES:
            if gate == "primary":
                continue
            ent = gen_entries(ctx, gate)["combined"]
            out[tf]["gates_combined"][gate] = {
                mode: _basis(run_variant(ctx, ent, mode),
                             _FLAT,
                             "sequential_exit_bar_v1",
                             "per_variant")
                for mode in ("fixed2", "trail", "choch", "trail_choch")}
        print(f"== {tf} done", flush=True)
    print(json.dumps(out, indent=1, sort_keys=True, allow_nan=False))
    total = 0
    for tf_out in out.values():
        for cell in tf_out.values():
            if isinstance(cell, dict):
                for v in cell.values():
                    if isinstance(v, dict):
                        total += v.get("n", 0) or 0
    if not total:
        print("INCONCLUSIVE: zero trades in every cell")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
