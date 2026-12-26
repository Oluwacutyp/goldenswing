"""Repo-reproducible fresh-window forecast remeasurement.

Default: measure the committed repo OANDA data and print the
artifact (docs/forecast-fresh-remeasure.json is its committed
output). The repo data ends before FRESH_START, so the honest
result today is inconclusive_zero_blocks — recorded, not
dressed as a measurement. When fresh bars land, point --export
at an MT5 export directory for the full-stack measurement.
Source hashes are bound to the exact bytes the loader parsed.

Usage:
  python scripts/forecast_fresh_remeasure.py [--out PATH]
  python scripts/forecast_fresh_remeasure.py --export DIR [--out PATH]

Exit codes: 0 = artifact produced (blocked or live is in the
artifact); 2 = cannot measure. Promotes nothing.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from goldenswing.forecast.remeasure import (
    REPO_SOURCES,
    load_repo_frames,
    remeasure,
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
    if out.resolve() in {Path(p).resolve() for p in inputs}:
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
    parser.add_argument("--export", type=Path, default=None,
                        help="MT5 export dir (full stack); "
                             "default is committed repo data")
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parent.parent
    try:
        if args.export is not None:
            import importlib.util
            spec = importlib.util.spec_from_file_location(
                "forecast_fresh_pipeline",
                root / "scripts" / "forecast_fresh_pipeline.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            frames, loaded = module.load_frames_with_sources(
                args.export)
            hashed = {s["timeframe"]: s for s in loaded}
            sources = [{
                "timeframe": tf, "path": f"export:{tf}",
                "sha256": hashed[tf]["sha256"],
                "bytes": hashed[tf]["bytes"],
                "rows": int(len(f)),
                "start": str(f.index.min()),
                "end": str(f.index.max()),
            } for tf, f in sorted(frames.items()) if len(f)]
            inputs = sorted(args.export.glob("mt5-*.csv"))
        else:
            frames, sources = load_repo_frames(root)
            inputs = [root / rel for rel in REPO_SOURCES.values()]
        artifact = remeasure(
            frames, sources, now=pd.Timestamp.now(tz="UTC"))
        text = json.dumps(artifact, indent=2, allow_nan=False) + "\n"
        if args.out is not None:
            _write_out(args.out, text, inputs)
            print(f"wrote {args.out}")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"cannot remeasure: {exc}", file=sys.stderr)
        return 2
    print(f"status={artifact['status']} "
          f"blocks={artifact['blocks_evaluated']} "
          f"live_allowed={artifact['live_allowed']} "
          f"causal_audit={artifact['causal_audit']['status']}")
    if args.out is None:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
