#!/usr/bin/env python3
"""Run the GoldenSwing Phase-4 context-gate ablation (writes CONTEXT.md)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.backtest.context_ablation import main4 as _delegate

#: Fixed report path the delegate writes.  A symlinked report
#: silently redirected that write onto whatever it pointed at.
OUT = Path(__file__).resolve().parents[1] / "CONTEXT.md"


def _main(argv: list[str] | None = None) -> int:
    if OUT.is_symlink() or OUT.is_dir() \
            or (OUT.exists() and not OUT.is_file()) \
            or (OUT.exists() and OUT.stat().st_nlink > 1):
        print(f"{OUT} is a symlink/directory/FIFO/hardlink — refusing",
              file=sys.stderr)
        return 2
    rc = _delegate(sys.argv[1:] if argv is None else argv)
    # The delegate's verdict is the wrapper's: discarding it
    # exited 0 over a failed backtest (scripts8a).
    if rc is None:
        return 0
    return rc if type(rc) is int else 2


if __name__ == "__main__":
    raise SystemExit(_main())
