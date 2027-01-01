#!/usr/bin/env python3
"""Run the GoldenSwing Phase-5 modes + routing study (writes MODES.md)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.modes.report import main5 as _delegate

#: Fixed report path the delegate writes.  A symlinked report
#: silently redirected that write onto whatever it pointed at.
OUT = Path(__file__).resolve().parents[1] / "MODES.md"



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

def _main(argv: list[str] | None = None) -> int:
    # Exact argv snapshot (hostile25): argv=123 crashed
    # list(); string argv char-split into the delegate.
    if argv is not None:
        if type(argv) not in (list, tuple) or any(
                type(tok) is not str for tok in argv):
            print("argv is not a list of strings \u2014 refusing",
                  file=sys.stderr)
            return 2
        argv = list(argv)
    _args = sys.argv[1:] if argv is None else argv
    if any(tok.split("=", 1)[0] in ("-h", "--help")
           for tok in _args) and len(_args) > 1:
        print("invalid arguments (see --help)",
              file=sys.stderr)
        return 2
    if list(_args) in (["-h"], ["--help"]):
        return _delegate(_args)
    print(_reg_basis.basis_line("backtest5.py"))
    print(_reg_basis.basis_line("backtest5.py", secondary=True))
    print(_reg_basis.basis_line("backtest5.py", basis="zero_cost_book"))
    _abs_out = OUT if OUT.is_absolute() else Path.cwd() / OUT
    if OUT.is_symlink() or OUT.is_dir() \
            or any(a.is_symlink() for a in _abs_out.parents) \
            or (OUT.exists() and not OUT.is_file()) \
            or (OUT.exists() and OUT.stat().st_nlink > 1):
        print(f"{OUT} is a symlink/directory/FIFO/hardlink — refusing",
              file=sys.stderr)
        return 2
    rc = _delegate(sys.argv[1:] if argv is None else argv)
    # The delegate's verdict is the wrapper's: discarding it
    # exited 0 over a failed backtest (scripts8a).
    if rc in (None, 0) and OUT.is_file() and not OUT.is_symlink():
        with OUT.open("a", encoding="utf-8") as _fh:
            _fh.write("\n" + _reg_basis.basis_line("backtest5.py") + "\n")
            _fh.write(_reg_basis.basis_line("backtest5.py", secondary=True) + "\n")
            _fh.write(_reg_basis.basis_line("backtest5.py", basis="zero_cost_book") + "\n")
    if rc is None:
        return 0
    # 256/-256 wrap to shell success 0; a delegate rc outside
    # the byte range is a failed run, never a wrapped PASS.
    return rc if type(rc) is int and 0 <= rc <= 255 else 2


if __name__ == "__main__":
    raise SystemExit(_main())
