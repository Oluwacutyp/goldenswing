#!/usr/bin/env python3
"""F3 acceptance battery runner.

Reads the live journal (mt5_journal.jsonl), joins every
journaled forecast's outlook block to its reconciliation, and
prints the per-horizon × per-method measurement report —
evaluation windows + locked holdout, stated bands, verdicts.
It promotes nothing; it is the evidence for the owner's
separate promotion decisions.

    python3 scripts/validate_forecast.py --journal data/mt5_journal.jsonl
    python3 scripts/validate_forecast.py --journal ... --out report.md

Exit codes: 0 = report produced (its verdict may still be
insufficient_data — that is a finding, not a tool failure);
2 = the journal could not be read at all.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from goldenswing.forecast.validation import (  # noqa: E402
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


def _duplicate_flag(argv, flags) -> bool:
    """Duplicate value flags: argparse last-wins silently
    overwrote the first stated destination (intel6c)."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or any(t in ("-h", "--help") for t in argv):
        return False
    seen = set()
    for tok in argv:
        if tok == "--":
            break
        name = tok.split("=", 1)[0]
        if name in flags:
            if name in seen:
                return True
            seen.add(name)
    return False


def _parse_args(parser, argv):
    """(args, exit_code): refusals raise the pinned
    SystemExit(2) without echoing the offending token
    (round9 — argparse printed an encoded/secret flag to
    stderr verbatim)."""
    # CLI path too (round10): argv=None let argparse echo
    # a secret-shaped flag to stderr verbatim.
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(tok.split("=", 1)[0] in ("-h", "--help")
           for tok in toks) and len(toks) > 1:
        # --help swallowed junk exit 0 (hostile21, mirrors
        # fresh gate/pipeline/train): help is a sole door.
        print("invalid arguments (see --help)",
              file=sys.stderr)
        return None, 2
    import contextlib
    import io
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            return parser.parse_args(
                None if argv is None else list(argv)), None
    except SystemExit as exc:
        raise SystemExit(int(exc.code or 0)) from None


def main(argv: list[str] | None = None) -> int:
    # Exact argv snapshot (round11): a lying list subclass
    # answered the duplicate check with one argv and the
    # parser with another; bytes/str argv crashed/char-split.
    if argv is not None:
        if type(argv) not in (list, tuple) or any(
                type(tok) is not str for tok in argv):
            print("argv is not a list of strings — refusing",
                  file=sys.stderr)
            return 2
        argv = list(argv)
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    if _duplicate_flag(argv, ('--journal', '--out', '--json')):
        print('duplicate flag — refusing',
              file=sys.stderr)
        return 2
    parser.add_argument("--journal", required=True,
                        help="path to mt5_journal.jsonl")
    parser.add_argument("--out", default=None,
                        help="also write the markdown report here")
    parser.add_argument("--json", action="store_true",
                        help="print the full result as JSON "
                             "instead of markdown")
    args, _code = _parse_args(parser, argv)
    if args is None:
        return _code if _code else 2
    if args.json and args.out is not None:
        # --out was silently ignored under --json: the operator
        # believed a report file was written when none was.
        print("--out and --json conflict: choose one output",
              file=sys.stderr)
        return 2
    if args.out is not None and (
            Path(args.out).suffix.lower() in (
                ".py", ".csv", ".jsonl", ".joblib", ".pkl",
                ".pickle")
            or ".git" in Path(args.out).parts):
        print("--out must not overwrite code/evidence",
              file=sys.stderr)
        return 2
    if args.out is not None and args.out.strip() in ("", "-"):
        print("--out must not be empty", file=sys.stderr)
        return 2
    if args.out is not None and (
            Path(args.out).is_symlink()
            or any(parent.is_symlink() for parent in
                   Path(args.out).absolute().parents)):
        # A symlinked --out (or any ancestor) silently
        # redirected the report write onto its target.
        print("--out is a symlink (or under a symlinked "
              "directory) — refusing", file=sys.stderr)
        return 2
    if args.out is not None and Path(args.out).exists() \
            and not Path(args.out).is_file():
        print("--out exists and is not a regular file",
              file=sys.stderr)
        return 2
    if args.out is not None and Path(args.out).exists() \
            and Path(args.out).stat().st_nlink > 1:
        # A hardlink alias truncates its other name (intel6c).
        print("--out is a hardlink — refusing", file=sys.stderr)
        return 2
    if args.out is not None and _same_path(args.out, args.journal):
        # --out == --journal overwrote the source journal with the
        # report, destroying the evidence being validated.
        print("--out must not be the journal itself", file=sys.stderr)
        return 2
    if args.journal.strip() in ("", "-"):
        print("--journal must not be empty", file=sys.stderr)
        return 2
    _journal = Path(args.journal)
    if _journal.is_symlink() or any(
            parent.is_symlink()
            for parent in _journal.absolute().parents) or (
            _journal.exists() and not _journal.is_file()) or (
            _journal.exists()
            and _journal.stat().st_nlink > 1):
        print("--journal is not a regular file", file=sys.stderr)
        return 2
    try:
        records, malformed = read_journal(args.journal)
    except OSError:
        print("cannot read journal", file=sys.stderr)
        return 2
    if not records:
        print("journal contains no records — nothing to validate",
              file=sys.stderr)
        return 2
    result = validate(records, malformed=malformed)
    if args.json:
        try:
            print(json.dumps(result, indent=1, allow_nan=False))
        except ValueError:
            print("result is not strict JSON", file=sys.stderr)
            return 2
    else:
        report = render_markdown(result)
        print(report)
        if args.out:
            try:
                from goldenswing.forecast._guard import atomic_write_text
                atomic_write_text(Path(args.out), report + "\n",
                                  refuse_parent_symlink=True)
            except (OSError, ValueError):
                print("cannot write report", file=sys.stderr)
                return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
