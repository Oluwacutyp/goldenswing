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
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.execution.runner import (
    main as _runner_main,
)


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


_VALUE_FLAGS = {"max-bars", "symbol", "balance", "min-score"}
_BOOL_FLAGS = {"live", "auto", "help"}
_INT_FLAGS = {"max-bars"}
_FLOAT_FLAGS = {"balance", "min-score"}


def _argv_ok(tokens) -> bool:
    """Script-boundary argv shape (feed11c): abbreviated/
    synonym/compound live flags (--liv, --live-mode,
    --allow-live), duplicates, boolean=value, unknown/
    positional secret dress and junk numeric values refuse
    HERE with nothing echoed, before the delegate parser
    can promote a mode or print the value.  The exact
    honest flags delegate unchanged."""
    if len(tokens) > 16:
        return False
    seen = set()
    skip_next = False
    for idx, tok in enumerate(tokens):
        if type(tok) is not str or len(tok) > 8192:
            return False
        if skip_next:
            skip_next = False
            continue
        if tok == "--":
            return idx + 1 == len(tokens)
        if tok in ("-h", "--help"):
            name, eq, value = "help", "", ""
        elif tok.startswith("--") and len(tok) > 2:
            name, eq, value = tok[2:].partition("=")
            if name not in _VALUE_FLAGS \
                    and name not in _BOOL_FLAGS:
                return False
            if eq and name in _BOOL_FLAGS:
                return False
            if name in _VALUE_FLAGS:
                if not eq:
                    if idx + 1 >= len(tokens):
                        return False
                    value = tokens[idx + 1]
                    if type(value) is not str or (
                            value.startswith("-")
                            and not re.fullmatch(
                                r"-\d+|-\d*\.\d+", value)):
                        return False
                    skip_next = True
                if name in _INT_FLAGS and not re.fullmatch(
                        r"[+-]?[0-9]{1,18}", value):
                    return False
                if name in _FLOAT_FLAGS and (
                        not re.fullmatch(
                            r"[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)"
                            r"([eE][+-]?[0-9]{1,3})?", value)
                        or not math.isfinite(float(value))):
                    return False
        else:
            return False
        if name in seen:
            return False
        seen.add(name)
    return not ("help" in seen and len(tokens) > 1)


def main(argv: list[str] | None = None) -> int:
    # Exact argv shape (hostile21): non-list argv crashed
    # list() before _argv_ok could refuse it.
    if argv is not None and type(argv) not in (list, tuple):
        print("live runner: unrecognized arguments "
              "(value redacted)", file=sys.stderr)
        return 2
    tokens = list(sys.argv[1:] if argv is None else argv)
    if not _argv_ok(tokens):
        print("live runner: unrecognized arguments "
              "(value redacted)", file=sys.stderr)
        return 2
    return _exit_code(_runner_main(tokens))


if __name__ == "__main__":
    raise SystemExit(main())
