#!/usr/bin/env python3
"""Correlation-stress manifest CLI: snapshot in, verdict out.

With no snapshot argument this emits an honest blocked manifest
(every missing section and undeclared assumption named, defaults
labelled conservative), never a fabricated empty book.  Malformed
input is a named finding with exit 3, never a traceback.
``--verify --require-ready`` exits 3 unless the manifest both
recomputes from its embedded inputs and is evidence_ready.
Nothing is placed, closed or promoted.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goldenswing.execution.correlation_stress import (  # noqa: E402
    build_manifest, verify_manifest)


def _reject_constant(value):
    raise ValueError(f"nonfinite JSON constant: {value}")


def _load(path):
    return json.loads(Path(path).read_text(),
                      parse_constant=_reject_constant)


def _emit(payload):
    print(json.dumps(payload, indent=2, sort_keys=True,
                     allow_nan=False))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", nargs="?",
                        help="JSON snapshot/manifest path; omit for "
                             "blocked manifest")
    parser.add_argument("--verify", action="store_true",
                        help="verify a manifest file instead of building")
    parser.add_argument("--require-ready", action="store_true",
                        help="exit 3 unless verdict is evidence_ready")
    parser.add_argument("--policy",
                        help="JSON limits file; authoritative over "
                             "snapshot limits")
    parser.add_argument("--now",
                        help="ISO timestamp for build/verify time")
    args = parser.parse_args()
    data = {}
    if args.snapshot:
        try:
            data = _load(args.snapshot)
        except (OSError, ValueError, RecursionError) as exc:
            _emit({"ok": False, "verdict": "blocked",
                   "findings": [
                       f"input_malformed:{type(exc).__name__}"]})
            return 3
    policy = None
    if args.policy:
        try:
            policy = _load(args.policy)
        except (OSError, ValueError, RecursionError) as exc:
            _emit({"ok": False, "verdict": "blocked",
                   "findings": [
                       f"policy_malformed:{type(exc).__name__}"]})
            return 3
    if args.verify:
        result = verify_manifest(data, now=args.now, policy=policy)
        _emit(result)
        if not result["ok"]:
            return 3
        if args.require_ready and result["verdict"] != "evidence_ready":
            return 3
        return 0
    manifest = build_manifest(data, now=args.now, policy=policy)
    _emit(manifest)
    if args.require_ready and manifest["verdict"] != "evidence_ready":
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
