"""Repo-reproducible fresh-window forecast remeasurement.

Default: measure the committed repo OANDA data and print the
artifact (docs/forecast-fresh-remeasure.json is its committed
output). The repo data ends before FRESH_START, so the honest
result today is inconclusive_zero_blocks — recorded, not
dressed as a measurement. When fresh bars land, point --export
at an MT5 export directory for the full-stack measurement.

Usage:
  python scripts/forecast_fresh_remeasure.py [--out PATH]
  python scripts/forecast_fresh_remeasure.py --export DIR [--out PATH]

Exit codes: 0 = artifact produced (blocked or live is in the
artifact); 2 = cannot measure. Promotes nothing.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from goldenswing.forecast.remeasure import load_repo_frames, remeasure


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
            # Reuse the fresh-pipeline loader's guards verbatim.
            import importlib.util
            spec = importlib.util.spec_from_file_location(
                "forecast_fresh_pipeline",
                root / "scripts" / "forecast_fresh_pipeline.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            frames = module.load_frames(args.export)
            # Hash the exact export bytes into provenance; a
            # remeasurement whose sources cannot be re-identified
            # is prose, not evidence.
            from goldenswing.forecast.ingest import source_manifest
            paths = {}
            for tf in frames:
                matches = sorted(args.export.glob(f"mt5-{tf}-*.csv"))
                if len(matches) != 1:
                    raise ValueError(f"ambiguous {tf} export")
                paths[tf] = matches[0]
            hashed = {s["timeframe"]: s
                      for s in source_manifest(paths)}
            sources = [{
                "timeframe": tf, "path": f"export:{tf}",
                "sha256": hashed[tf]["sha256"],
                "bytes": hashed[tf]["bytes"],
                "rows": int(len(f)),
                "start": str(f.index.min()),
                "end": str(f.index.max()),
            } for tf, f in sorted(frames.items()) if len(f)]
        else:
            frames, sources = load_repo_frames(root)
        artifact = remeasure(
            frames, sources, now=pd.Timestamp.now(tz="UTC"))
    except (OSError, ValueError, KeyError) as exc:
        print(f"cannot remeasure: {exc}", file=sys.stderr)
        return 2
    text = json.dumps(artifact, indent=2, allow_nan=False) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        print(f"wrote {args.out}")
    print(f"status={artifact['status']} "
          f"blocks={artifact['blocks_evaluated']} "
          f"live_allowed={artifact['live_allowed']} "
          f"causal_audit={artifact['causal_audit']['status']}")
    if args.out is None:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
