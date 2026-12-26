"""Verify a fresh MT5 export bundle against its ingest manifest.

Independent of the manifest's own claims: hashes, row counts,
spans, cadence, gaps, duplicates, OHLC, spread, cross-timeframe
alignment, fresh coverage, warmup and potential blocks are all
recomputed from the bundle bytes. The only positive verdict is
fit-for-remeasure; live_allowed and promotion_authorized are
always false and no gate number is produced here.

Usage:
  python scripts/forecast_export_verify.py \
      --export DIR --manifest PATH [--out PATH]

Exit codes: 0 = verified fit for remeasure; 3 = verification
completed and blocked (tamper, forgery, divergence or readiness
blockers, each named); 2 = cannot verify (bundle or manifest
unreadable). Promotes nothing.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from goldenswing.forecast.export_verify import (
    load_manifest,
    verify_export_bundle,
)


def _write_out(out: Path, text: str, inputs) -> None:
    """Refuse --out aliasing an input/code path; atomic write."""
    if out.suffix.lower() in (
            ".py", ".csv", ".jsonl", ".joblib", ".pkl", ".pickle") \
            or ".git" in out.parts or out.is_dir() \
            or out.is_symlink() \
            or any(a.is_symlink() for a in out.absolute().parents) \
            or (out.exists() and not out.is_file()):
        raise ValueError("--out must not overwrite code/evidence")
    resolved = {Path(p).resolve() for p in inputs}
    if out.resolve() in resolved:
        raise ValueError("--out aliases an input file")
    if out.exists() and (out.stat().st_nlink > 1 or any(
            Path(p).exists() and os.path.samefile(out, p)
            for p in inputs)):
        raise ValueError("--out is a hardlink alias of an input")
    out.parent.mkdir(parents=True, exist_ok=True)
    if any(a.is_symlink() for a in out.absolute().parents):
        raise ValueError("--out under a symlinked directory")
    from goldenswing.forecast._guard import atomic_write_text
    atomic_write_text(out, text, refuse_parent_symlink=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    try:
        manifest = load_manifest(args.manifest)
        report = verify_export_bundle(args.export, manifest)
        text = json.dumps(report, indent=2, allow_nan=False) + "\n"
        if args.out is not None:
            inputs = sorted(args.export.glob("mt5-*.csv")) \
                + [args.manifest]
            _write_out(args.out, text, inputs)
            print(f"wrote {args.out}")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"cannot verify: {exc}", file=sys.stderr)
        return 2
    print(f"fit={report['fit_for_remeasure']} "
          f"fresh_h1={report['recomputed']['fresh_h1_rows']} "
          f"potential_blocks="
          f"{report['recomputed']['potential_complete_blocks']} "
          f"blockers={','.join(report['blockers']) or 'none'}")
    if args.out is None:
        print(text)
    return 0 if report["fit_for_remeasure"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
