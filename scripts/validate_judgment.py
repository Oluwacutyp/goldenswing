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




def _ascii_int(text):
    """CLI int, ASCII spelling only: int() also accepts unicode
    digits and underscores (scripts7c)."""
    # +4 / 01 are respellings of a horizon the operator did
    # not spell (scripts9a); plain canonical digits only.
    body = text
    if not body or len(body) > 18 or not all(
            "0" <= c <= "9" for c in body) \
            or (len(body) > 1 and body[0] == "0"):
        raise argparse.ArgumentTypeError(
            f"not an ASCII integer: {text!r}")
    return int(text)


def _duplicate_flag(argv, flags):
    """Duplicate flags refuse: argparse last-wins silently
    replaced the first stated value (scripts7c).  argv=None
    means the real CLI argv, exactly as parse_args sees it."""
    if argv is not None and type(argv) not in (list, tuple):
        return "non-text"  # hostile26: argv=123 crashed list()
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(t in ("-h", "--help") for t in toks
           if type(t) is str):
        return None
    seen = set()
    for tok in toks:
        if type(tok) is not str:
            return "non-text"
        if tok == "--":
            break
        name = tok.split("=", 1)[0]
        if name in flags:
            if name in seen:
                return name
            seen.add(name)
    return None



class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _argv_guard(parser, argv, repeat=()):
    """Hostile argv named generically, never echoed:
    non-str crash, --help-plus-junk exit 0 and unknown
    flag echo in duplicate-only parse_args (hostile17)."""
    if argv is None:
        tokens = list(sys.argv[1:])
    elif type(argv) not in (list, tuple):
        # Exact snapshot (hostile26): dict/generator
        # dispatched, generator consumed pre-guard.
        parser.error("argv must be a token list")
    else:
        tokens = list(argv)
    seen = set()
    for tok in tokens:
        if type(tok) is not str:
            parser.error("argv must be plain strings")
        if tok == "--":
            break
        if tok.startswith("--") and len(tok) > 2:
            name = tok[2:].split("=", 1)[0]
            if name in seen and name not in repeat:
                parser.error("duplicate flag")
            seen.add(name)
        elif tok.startswith("-") and tok != "-" \
                and not tok[1].isdigit():
            if tok != "-h":
                parser.error("unknown flag")
            if "h" in seen:
                parser.error("duplicate flag")
            seen.add("h")
    if ("help" in seen or "h" in seen) and len(tokens) > 1:
        parser.error("--help takes no other arguments")
    return tokens


def main(argv: list[str] | None = None) -> int:
    if _duplicate_flag(argv, ('--journal', '--horizon', '--out', '--json')):
        print('duplicate flag — refusing',
              file=sys.stderr)
        return 2
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--journal", required=True,
                        help="path to mt5_journal.jsonl")
    parser.add_argument("--horizon", type=_ascii_int, default=4,
                        choices=(1, 4),
                        help="reconciliation horizon in hours")
    parser.add_argument("--out", default=None,
                        help="also write the markdown report here")
    parser.add_argument("--json", action="store_true",
                        help="print the full result as JSON "
                             "instead of markdown")
    args = parser.parse_args(_argv_guard(parser, argv))
    if args.json and args.out is not None:
        # --out was silently ignored under --json: the operator
        # believed a report file was written when none was.
        print("--out and --json conflict: choose one output",
              file=sys.stderr)
        return 2
    if args.out is not None and args.out.strip() in ("", "-"):
        print("--out must not be empty", file=sys.stderr)
        return 2
    if args.out is not None and (Path(args.out).is_symlink()
                                  or any(p.is_symlink() for p in
                                         (Path(args.out) if Path(args.out).is_absolute()
                                          else Path.cwd() / args.out).parents)
                                  or (Path(args.out).exists()
                                      and (not Path(args.out).is_file()
                                           or Path(args.out).stat().st_nlink > 1))):
        print("--out is a symlink/FIFO (or under a symlinked "
              "directory) — refusing", file=sys.stderr)
        return 2
    if args.journal.strip() in ("", "-"):
        print("--journal must not be blank or '-'",
              file=sys.stderr)
        return 2
    _journal = Path(args.journal)
    _journal_abs = (_journal if _journal.is_absolute()
                    else Path.cwd() / _journal)
    if _journal.is_symlink() or any(
            p.is_symlink() for p in _journal_abs.parents) or (
            _journal.exists() and (
                not _journal.is_file()
                or _journal.stat().st_nlink > 1)):
        # Ancestor-symlink / hardlink journal reads another
        # file as the evidence (validate_forecast already
        # refused both; this copy did not — scripts9a).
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
            # Re-check at write time: a flip to symlink/hardlink
            # during validation must not redirect the report.
            _out = Path(args.out)
            _abs = _out if _out.is_absolute() else Path.cwd() / _out
            if _out.is_symlink() or any(
                    p.is_symlink() for p in _abs.parents) or (
                    _out.exists() and (not _out.is_file()
                                       or _out.stat().st_nlink > 1)) \
                    or _same_path(args.out, args.journal):
                print("--out flipped to symlink/hardlink/journal "
                      "during validation — refusing",
                      file=sys.stderr)
                return 2
            try:
                Path(args.out).write_text(report + "\n",
                                          encoding="utf-8")
            except OSError as exc:
                print(f"cannot write report: {exc}", file=sys.stderr)
                return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
