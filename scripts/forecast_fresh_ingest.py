"""Fresh-data ingestion manifest for forecast remeasurement.

Default audits the committed repo OANDA data (honest result
today: blocked, zero fresh rows — the data ends before
FRESH_START). Point --export at an MT5 export directory to audit
a fresh export before remeasuring it; source hashes are bound
to the exact bytes the loader parsed either way.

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
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from goldenswing.forecast.ingest import audit_frames
from goldenswing.forecast.mtf import MTF_TFS
from goldenswing.forecast.remeasure import REPO_SOURCES, load_repo_frames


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
            frames, loaded = module.load_frames_with_sources(
                args.export)
            sources = [s for s in loaded
                       if s["timeframe"] in MTF_TFS]
            inputs = sorted(args.export.glob("mt5-*.csv"))
        else:
            frames, loaded = load_repo_frames(root)
            sources = [{
                "timeframe": s["timeframe"], "path": s["path"],
                "sha256": s["sha256"], "bytes": s["bytes"],
            } for s in loaded]
            inputs = [root / rel for rel in REPO_SOURCES.values()]
        manifest = audit_frames(frames, sources)
        text = json.dumps(manifest, indent=2, allow_nan=False) + "\n"
        if args.out is not None:
            _write_out(args.out, text, inputs)
            print(f"wrote {args.out}")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"cannot ingest: {exc}", file=sys.stderr)
        return 2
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
