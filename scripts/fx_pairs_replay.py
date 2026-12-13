"""Measure the owner pairs method on an /export_fx ZIP.

Usage: python scripts/fx_pairs_replay.py <zip-or-dir> [--out f.json]
Per-symbol framework tables, charged each pair's measured spread.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from goldenswing.backtest.fx_pairs import measure_export


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    result = measure_export(args.path)
    print(json.dumps(result, indent=1, default=str))
    if args.out:
        Path(args.out).write_text(
            json.dumps(result, indent=1, default=str),
            encoding="utf-8")


if __name__ == "__main__":
    main()
