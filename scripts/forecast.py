#!/usr/bin/env python3
"""Phase 6 end-to-end forecaster run -> FORECAST.md.

Usage: python3 scripts/forecast.py [--refresh-data] [--out PATH]
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.forecast.run import build_report, run  # noqa: E402


def _duplicate_flag(argv, flags) -> bool:
    """Duplicate value flags: argparse last-wins silently
    overwrote the first stated destination (intel6c)."""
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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="GoldenSwing forecaster", allow_abbrev=False)
    if _duplicate_flag(argv, ('--out', '--refresh-data')):
        print('duplicate flag — refusing',
              file=sys.stderr)
        return 2
    ap.add_argument("--refresh-data", action="store_true")
    ap.add_argument("--out", type=Path, default=None,
                    help="report path (default: repo FORECAST.md)")
    args = ap.parse_args(argv)
    out = args.out if args.out is not None else (
        Path(__file__).resolve().parents[1] / "FORECAST.md")
    from goldenswing.forecast._guard import check_output_path
    try:
        check_output_path(out, refuse_parent_symlink=True)
    except ValueError as exc:
        # Symlink/FIFO/non-regular --out silently redirected or
        # blocked the write; there was no --out escape.
        print(f"--out {exc} — refusing", file=sys.stderr)
        return 2
    if args.refresh_data:
        from goldenswing.backtest.data import fetch_gold_h1
        fetch_gold_h1()
    r = run()
    report = build_report(r)
    from goldenswing.forecast._guard import atomic_write_text
    atomic_write_text(out, report, refuse_parent_symlink=True)
    print(report)
    print(f"[written to {out}]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
