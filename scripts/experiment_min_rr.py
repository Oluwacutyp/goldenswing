#!/usr/bin/env python3
"""Run the GoldenSwing minimum-R:R qualification filter experiment
(writes experiments/MIN_RR.md)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.experiments.min_rr import main_min_rr

# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: experiment_min_rr.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: experiment_min_rr.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    print(_reg_basis.basis_line("experiment_min_rr.py"))
    print(_reg_basis.basis_line("experiment_min_rr.py", secondary=True))
    print(_reg_basis.basis_line("experiment_min_rr.py", basis="halves"))
    main_min_rr()
    _md = Path(__file__).resolve().parents[1] / "experiments" / "MIN_RR.md"
    if _md.is_file() and not _md.is_symlink():
        with _md.open("a", encoding="utf-8") as _fh:
            _fh.write("\n" + _reg_basis.basis_line(
                "experiment_min_rr.py") + "\n")
            _fh.write(_reg_basis.basis_line(
                "experiment_min_rr.py", secondary=True) + "\n")
            _fh.write(_reg_basis.basis_line(
                "experiment_min_rr.py", basis="halves") + "\n")

