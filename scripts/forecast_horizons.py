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
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.forecast.horizons import (build_horizons_report,  # noqa: E402
                                           run_horizons)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="GoldenSwing horizons")
    ap.add_argument("--refresh-data", action="store_true")
    ap.add_argument("--out", type=Path, default=None,
                    help="report path (default: repo "
                         "FORECAST_HORIZONS.md)")
    args = ap.parse_args(argv)
    out = args.out if args.out is not None else (
        Path(__file__).resolve().parents[1] / "FORECAST_HORIZONS.md")
    if out.is_symlink() or out.is_dir() or out.parent.is_symlink():
        # A symlinked report path silently redirected the write
        # onto whatever it pointed at; there was no --out escape.
        print(f"--out {out} is a symlink/directory (or under a symlinked directory) — refusing",
              file=sys.stderr)
        return 2
    if args.refresh_data:
        from goldenswing.backtest.data import fetch_gold_h1
        fetch_gold_h1()
    r = run_horizons()
    report = build_horizons_report(r)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(report)
    print(report)
    print(f"[written to {out}]")
    bad = [k for k, v in r.reproduction.items() if not v["ok"]]
    if bad:
        print(f"WARNING: Phase-6 reproduction FAILED for: {bad}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
