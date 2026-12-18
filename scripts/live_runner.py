#!/usr/bin/env python3
"""GoldenSwing live runner entry point.

Dry mode (default, works anywhere): replays the cached bars through
the full loop — detector -> alerts (outbox) -> risk pipeline ->
PaperExecutor -> journal.  With --auto, golden signals are executed
on the paper book through the real callback path.

    python3 scripts/live_runner.py [--max-bars N] [--auto]

Live mode (Windows host, MT5 terminal installed + logged in +
active):

    python3 scripts/live_runner.py --live [--auto]

Configuration is via GS_* env vars — see EXECUTION.md.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.execution.runner import main  # noqa: E402


def _exit_code(rc) -> int:
    """None/0 is success; an exact int propagates; anything
    else (a summary dict, "failed", True) is an unreadable
    verdict and must not exit 0 (scripts8c)."""
    if rc is None:
        return 0
    if type(rc) is int and 0 <= rc <= 255:
        return rc
    if type(rc) is int:
        # 256 truncates to OS exit 0 — failure dressed as
        # success for cron/systemd (scripts9c).
        print(f"live runner exit code out of range: {rc}",
              file=sys.stderr)
        return 1
    print(f"live runner returned an unreadable verdict: "
          f"{type(rc).__name__}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(_exit_code(main()))
