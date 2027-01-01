#!/usr/bin/env python3
"""Phase 6.5 multi-horizon forecaster run -> FORECAST_HORIZONS.md.

Runs the purged walk-forward at every registered horizon, grades
each (AUC / alert quality / calibration / standalone book /
permutation null), tests 24+72+168 agreement as a detector-book
filter, and checks the 72-bar row against FORECAST.md's Phase-6
anchors.

Usage: python3 scripts/forecast_horizons.py [--refresh-data]
"""
import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.forecast.horizons import build_horizons_report, run_horizons  # noqa: E402


class _OnceAction(argparse.Action):
    """Duplicate flag refusal (scripts7a): argparse last-wins
    silently replaced the first stated destination/window, and
    a duplicated store_true hid a doubled dispatch."""

    def __call__(self, parser, namespace, values,
                 option_string=None):
        seen = getattr(namespace, "_once_seen", None)
        if seen is None:
            seen = namespace._once_seen = set()
        if self.dest in seen:
            parser.error(f"{option_string} given more than once")
        seen.add(self.dest)
        # nargs=0: values is [] — the const IS the flag;
        # storing [] read every boolean flag as absent.
        setattr(namespace, self.dest,
                self.const if self.nargs == 0 else values)


def _duplicate_flag(argv, flags) -> bool:
    """Duplicate flag in an EXPLICIT argv (forecast6c/b46b):
    ``main([...])`` returns 2, the validate/train contract,
    instead of argparse raising out of a library call.
    ``argv=None`` is the CLI path: it falls through to
    ``_OnceAction``, whose parser.error SystemExit(2) is the
    pinned CLI refusal (scripts7a)."""
    if argv is None:
        return False
    argv = list(argv)
    if not argv or any(t in ("-h", "--help") for t in argv):
        return False
    seen = set()
    for tok in argv:
        if tok == "--":
            break
        if not isinstance(tok, str):
            continue
        name = tok.split("=", 1)[0]
        if name in flags:
            if name in seen:
                return True
            seen.add(name)
    return False


def _ascii_int(value):
    """ASCII integer only: int() accepts 1_0, +3, 010 and
    unicode digits — a respelled window is not the typed one."""
    if (type(value) is not str or not value or len(value) > 100
            or not re.fullmatch(r"-?(0|[1-9][0-9]*)", value)):
        raise argparse.ArgumentTypeError(
            f"must be an ASCII integer, got {value!r}")
    return int(value)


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
    if _duplicate_flag(argv, ('--refresh-data', '--out')):
        print('duplicate flag — refusing', file=sys.stderr)
        return 2
    ap = argparse.ArgumentParser(description="GoldenSwing horizons", allow_abbrev=False)
    ap.add_argument("--refresh-data", action=_OnceAction, nargs=0, const=True)
    ap.add_argument("--out", action=_OnceAction, type=Path, default=None,
                    help="report path (default: repo "
                         "FORECAST_HORIZONS.md)")
    args, _code = _parse_args(ap, argv)
    if args is None:
        return _code if _code else 2
    if args.out is not None and (
            str(args.out).strip() in ("", "-", ".")
            or "-" in args.out.parts):
        # Blank minted a file named ' '; '-' is stdout by
        # convention, not a literal report file (scripts8a).
        print("--out must not be blank or '-'", file=sys.stderr)
        return 2
    if args.out is not None and (
            args.out.suffix.lower() in (
                ".py", ".csv", ".jsonl", ".joblib", ".pkl",
                ".pickle")
            or ".git" in args.out.parts):
        # --out onto code/evidence destroys the thing
        # being measured (round9).
        print("--out must not overwrite code/evidence",
              file=sys.stderr)
        return 2
    out = args.out if args.out is not None else (
        Path(__file__).resolve().parents[1] / "FORECAST_HORIZONS.md")
    from goldenswing.forecast._guard import check_output_path
    if any(a.is_symlink() for a in out.absolute().parents):
        print("--out under a symlinked directory — refusing",
              file=sys.stderr)
        return 2
    try:
        check_output_path(out, refuse_parent_symlink=True)
    except ValueError:
        print("--out refused", file=sys.stderr)
        return 2
    if args.refresh_data:
        from goldenswing.backtest.data import fetch_gold_h1
        fetch_gold_h1()
    r = run_horizons()
    report = build_horizons_report(r)
    from goldenswing.forecast._guard import atomic_write_text
    try:
        atomic_write_text(out, report,
                          refuse_parent_symlink=True)
    except (OSError, ValueError):
        print("cannot write report", file=sys.stderr)
        return 2
    print(report)
    print("[written]")
    bad = [k for k, v in r.reproduction.items() if not v["ok"]]
    if bad:
        print(f"WARNING: Phase-6 reproduction FAILED for: {bad}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
