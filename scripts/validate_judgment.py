#!/usr/bin/env python3
"""S4 acceptance report runner.

Reads the live journal (mt5_journal.jsonl), joins every
judgment_shadow verdict to its S3 reconciliation, and prints
the chronological decision-quality comparison between the
judgment core and the gate stack — evaluation window + locked
holdout, acceptance bars, one verdict.

    python3 scripts/validate_judgment.py --journal data/mt5_journal.jsonl
    python3 scripts/validate_judgment.py --journal ... --horizon 1 --out report.md

Exit codes: 0 = report produced (its verdict may still be
insufficient_data / not_ready — those are findings, not tool
failures); 2 = the journal could not be read at all.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from goldenswing.execution.judgment_validation import (  # noqa: E402
    read_journal,
    render_markdown,
    validate,
)


def _same_path(a: str, b: str) -> bool:
    """True when a and b name the same file (symlink/hardlink/alias)."""
    if Path(a).resolve() == Path(b).resolve():
        return True
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--journal", required=True,
                        help="path to mt5_journal.jsonl")
    parser.add_argument("--horizon", type=int, default=4,
                        choices=(1, 4),
                        help="reconciliation horizon in hours")
    parser.add_argument("--out", default=None,
                        help="also write the markdown report here")
    parser.add_argument("--json", action="store_true",
                        help="print the full result as JSON "
                             "instead of markdown")
    args = parser.parse_args(argv)
    if args.json and args.out is not None:
        # --out was silently ignored under --json: the operator
        # believed a report file was written when none was.
        print("--out and --json conflict: choose one output",
              file=sys.stderr)
        return 2
    if args.out is not None and not args.out.strip():
        print("--out must not be empty", file=sys.stderr)
        return 2
    if args.out is not None and (Path(args.out).is_symlink()
                                  or any(p.is_symlink() for p in
                                         Path(args.out).parents)
                                  or (Path(args.out).exists()
                                      and not Path(args.out).is_file())):
        print("--out is a symlink/FIFO (or under a symlinked "
              "directory) — refusing", file=sys.stderr)
        return 2
    _journal = Path(args.journal)
    if _journal.is_symlink() or (_journal.exists()
                                  and not _journal.is_file()):
        print("--journal is not a regular file", file=sys.stderr)
        return 2
    if args.out is not None and _same_path(args.out, args.journal):
        # --out == --journal overwrote the source journal with the
        # report, destroying the evidence being validated.
        print("--out must not be the journal itself", file=sys.stderr)
        return 2
    try:
        records, malformed = read_journal(args.journal)
    except OSError as exc:
        print(f"cannot read journal: {exc}", file=sys.stderr)
        return 2
    if not records:
        print("journal contains no records — nothing to validate",
              file=sys.stderr)
        return 2
    result = validate(records, horizon_h=args.horizon,
                      malformed=malformed)
    if args.json:
        try:
            print(json.dumps(result, indent=1, allow_nan=False))
        except ValueError as exc:
            print(f"result is not strict JSON: {exc}",
                  file=sys.stderr)
            return 2
    else:
        report = render_markdown(result)
        print(report)
        if args.out:
            try:
                Path(args.out).write_text(report + "\n",
                                          encoding="utf-8")
            except OSError as exc:
                print(f"cannot write report: {exc}", file=sys.stderr)
                return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
