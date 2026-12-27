"""Fresh-data ingestion manifest for forecast remeasurement.

Default audits the committed repo OANDA data (honest result
today: blocked, zero fresh rows — the data ends before
FRESH_START). Point --export at an MT5 export directory to audit
a fresh export before remeasuring it; source hashes are bound
to the exact bytes the loader parsed either way.

Usage:
  python scripts/forecast_fresh_ingest.py [--out PATH]
  python scripts/forecast_fresh_ingest.py --export DIR
      --identity IDENTITY.json [--out PATH] [--require-ready]

Readiness requires the bound export identity: --identity is a
private JSON file (terminal_build/server/login/environment/
currency/symbol/digits/point) bound under the
GS_TERMINAL_IDENTITY_KEY env key; only HMACs reach the
manifest. Without it the manifest blocks export_identity_absent.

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

from goldenswing.forecast.ingest import audit_frames, load_export_identity
from goldenswing.forecast.mtf import MTF_TFS
from goldenswing.forecast.remeasure import REPO_SOURCES, load_repo_frames


def _write_out(out: Path, text: str, inputs) -> None:
    """Write only to a NEW .json path; atomic write.

    Allowlist, not denylist: the old suffix denylist let
    --out overwrite ci.yml/README.md/pyproject.toml and
    existing evidence.json. Any existing path (repo-tracked
    or prior output), any non-.json suffix, symlinks and
    input aliases are refused before anything is created;
    regenerating an artifact means naming a fresh path.
    """
    if out.suffix.lower() != ".json" or not out.stem \
            or ".git" in out.parts or out.is_symlink() \
            or os.path.lexists(out) \
            or any(a.is_symlink() for a in out.absolute().parents):
        raise ValueError(
            "--out must be a new .json path that does not "
            "already exist")
    if out.absolute() in {Path(p).absolute() for p in inputs}:
        raise ValueError("--out aliases an input file")
    out.parent.mkdir(parents=True, exist_ok=True)
    if any(a.is_symlink() for a in out.absolute().parents) \
            or os.path.lexists(out):
        raise ValueError("--out under a symlinked directory")
    from goldenswing.forecast._guard import atomic_write_text
    atomic_write_text(out, text, refuse_parent_symlink=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--require-ready", action="store_true")
    parser.add_argument(
        "--identity", type=Path, default=None,
        help="private JSON raw export identity (terminal/"
             "account/symbol/point); bound under "
             "GS_TERMINAL_IDENTITY_KEY, never committed")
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
            # Re-derive provenance from the exact export
            # files the loader hashed; a file swapped after
            # the load mismatches and blocks unverified.
            source_paths = {}
            for tf in MTF_TFS:
                matches = sorted(
                    args.export.glob(f"mt5-{tf}-*.csv"))
                if len(matches) == 1:
                    source_paths[tf] = matches[0]
        else:
            frames, loaded = load_repo_frames(root)
            sources = [{
                "timeframe": s["timeframe"], "path": s["path"],
                "sha256": s["sha256"], "bytes": s["bytes"],
            } for s in loaded]
            inputs = [root / rel for rel in REPO_SOURCES.values()]
            source_paths = {tf: root / rel
                            for tf, rel in REPO_SOURCES.items()}
        identity = load_export_identity(args.identity) \
            if args.identity is not None else None
        if args.identity is not None:
            inputs = inputs + [args.identity]
        manifest = audit_frames(
            frames, sources, source_paths=source_paths,
            identity=identity)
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
