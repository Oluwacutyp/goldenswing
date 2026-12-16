"""Measure the owner pairs method on an /export_fx ZIP.

Usage: python scripts/fx_pairs_replay.py <zip-or-dir> [--out f.json]
Per-symbol framework tables, charged each pair's measured spread.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from goldenswing.backtest.fx_pairs import measure_export


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    if args.out and (Path(args.out).is_symlink()
                     or (Path(args.out).exists() and not Path(args.out).is_file())):
        print(f"--out {args.out} is a symlink/directory — refusing")
        return 2
    result = measure_export(args.path)
    try:
        text = json.dumps(result, indent=1, default=str,
                          allow_nan=False)
    except ValueError:
        print("result contains non-finite values — refusing to "
              "print/write fabricated JSON")
        return 2
    print(text)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    if not result.get("symbols"):
        print("INCONCLUSIVE: export carried no symbols")
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
