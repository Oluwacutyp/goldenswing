#!/usr/bin/env python3
"""Build/verify a terminal evidence manifest from a snapshot.

No snapshot -> an honest blocked manifest (nothing claimed).
--require-live-terminal exits 3 unless proof_level is live_terminal,
on both the build and --verify paths.  Identity HMAC key comes from
GOLDENSWING_EVIDENCE_HMAC_KEY; without it identity is unbound and
the manifest blocks (named identity_key_missing).
"""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goldenswing.execution.terminal_evidence import (  # noqa: E402
    build_manifest, verify_manifest)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--verify", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--require-live-terminal", action="store_true")
    args = parser.parse_args(argv)
    if args.verify:
        result = verify_manifest(json.loads(args.verify.read_text()))
        print(json.dumps(result, indent=2, sort_keys=True))
        if not result["ok"]:
            return 3
        if args.require_live_terminal \
                and result["proof_level"] != "live_terminal":
            return 3
        return 0
    snapshot = (json.loads(args.snapshot.read_text())
                if args.snapshot else {})
    manifest = build_manifest(
        snapshot,
        identity_key=os.environ.get("GOLDENSWING_EVIDENCE_HMAC_KEY"))
    text = json.dumps(manifest, indent=2, sort_keys=True)
    if args.out:
        args.out.write_text(text + "\n")
    print(text)
    if args.require_live_terminal \
            and manifest["proof_level"] != "live_terminal":
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
