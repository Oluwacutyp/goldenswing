#!/usr/bin/env python3
"""Correlation-stress manifest CLI: snapshot in, verdict out.

With no snapshot argument this emits an honest blocked manifest
(every missing section and undeclared assumption named, defaults
labelled conservative), never a fabricated empty book.  Nothing is
placed, closed or promoted.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goldenswing.execution.correlation_stress import (  # noqa: E402
    build_manifest, verify_manifest)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", nargs="?",
                        help="JSON snapshot path; omit for blocked manifest")
    parser.add_argument("--verify", action="store_true",
                        help="verify a manifest file instead of building")
    parser.add_argument("--require-ready", action="store_true",
                        help="exit 3 unless verdict is evidence_ready")
    args = parser.parse_args()
    data = {}
    if args.snapshot:
        data = json.loads(Path(args.snapshot).read_text())
    if args.verify:
        result = verify_manifest(data)
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0 if result["ok"] else 3
    manifest = build_manifest(data)
    print(json.dumps(manifest, indent=2, sort_keys=True))
    if args.require_ready and manifest["verdict"] != "evidence_ready":
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
