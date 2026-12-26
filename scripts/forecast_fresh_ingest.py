"""Fresh-data ingestion manifest for forecast remeasurement.

Default audits the committed repo OANDA data (honest result
today: blocked, zero fresh rows — the data ends before
FRESH_START). Point --export at an MT5 export directory to audit
a fresh export before remeasuring it; source files are hashed
into the manifest either way.

Usage:
  python scripts/forecast_fresh_ingest.py [--out PATH]
  python scripts/forecast_fresh_ingest.py --export DIR
      [--out PATH] [--require-ready]

Exit codes: 0 = manifest produced; 2 = cannot ingest;
3 = --require-ready and ingestion blockers remain.
Promotes nothing; live_allowed is always false in the manifest.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from goldenswing.forecast.ingest import audit_frames, source_manifest
from goldenswing.forecast.remeasure import REPO_SOURCES, load_repo_frames


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--require-ready", action="store_true")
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
            frames = module.load_frames(args.export)
            paths = {}
            for tf in frames:
                matches = sorted(args.export.glob(f"mt5-{tf}-*.csv"))
                if len(matches) != 1:
                    raise ValueError(f"ambiguous {tf} export")
                paths[tf] = matches[0]
            sources = source_manifest(paths)
        else:
            frames, _ = load_repo_frames(root)
            sources = source_manifest(
                {tf: root / rel for tf, rel in REPO_SOURCES.items()})
            for s in sources:
                s["path"] = REPO_SOURCES[s["timeframe"]]
        manifest = audit_frames(frames, sources)
    except (OSError, ValueError, KeyError) as exc:
        print(f"cannot ingest: {exc}", file=sys.stderr)
        return 2
    text = json.dumps(manifest, indent=2, allow_nan=False) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        print(f"wrote {args.out}")
    print(f"ready={manifest['ready_for_remeasure']} "
          f"fresh_h1={manifest['fresh_h1_rows']} "
          f"potential_blocks={manifest['potential_complete_blocks']} "
          f"blockers={','.join(manifest['blockers']) or 'none'}")
    if args.out is None:
        print(text)
    if args.require_ready and not manifest["ready_for_remeasure"]:
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
