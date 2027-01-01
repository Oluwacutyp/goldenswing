#!/usr/bin/env python3
"""Build/verify a terminal evidence manifest from a snapshot.

No snapshot -> an honest blocked manifest (nothing claimed).
--require-live-terminal exits 3 unless proof_level is live_terminal,
on both the build and --verify paths.  Identity HMAC key comes from
GOLDENSWING_EVIDENCE_HMAC_KEY; unset, empty, or whitespace-only is
missing (identity unbound, manifest blocks named
identity_key_missing), and a short key blocks identity_key_too_short.
Malformed or missing input JSON is a named finding with exit 3 on
both paths, never a traceback.
"""
import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goldenswing.execution.terminal_evidence import (  # noqa: E402
    build_manifest, verify_manifest)

INPUT_ERROR = "input_unreadable_or_malformed_json"


def _load(path):
    """(data, error_finding); unreadable/malformed JSON never crashes."""
    try:
        return json.loads(Path(path).read_text()), None
    except (OSError, ValueError, RecursionError):
        return None, INPUT_ERROR


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # Named codes only; argv values are never echoed.
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def main(argv=None) -> int:
    if argv is not None and type(argv) not in (list, tuple):
        print("usage: bad_input", file=sys.stderr)
        return 2
    tokens = list(sys.argv[1:] if argv is None else argv)
    if any(type(t) is not str for t in tokens):
        print("usage: bad_input", file=sys.stderr)
        return 2
    seen = set()
    for tok in tokens:
        if tok.startswith("--"):
            name = tok[2:].split("=", 1)[0]
            if name in seen:
                print("usage: bad_input", file=sys.stderr)
                return 2
            seen.add(name)
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--verify", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--require-live-terminal", action="store_true")
    if tokens in (["-h"], ["--help"]):
        parser.print_help()
        return 0
    if any(t in ("-h", "--help") for t in tokens):
        print("usage: bad_input", file=sys.stderr)
        return 2
    args = parser.parse_args(tokens)
    if args.verify:
        data, error = _load(args.verify)
        result = {"ok": False, "findings": [error],
                  "proof_level": None} if error \
            else verify_manifest(data)
        print(json.dumps(result, indent=2, sort_keys=True))
        if not result["ok"]:
            return 3
        if args.require_live_terminal \
                and result["proof_level"] != "live_terminal":
            return 3
        return 0
    if args.snapshot:
        snapshot, error = _load(args.snapshot)
        if error:
            print(json.dumps(
                {"ok": False, "findings": [error],
                 "proof_level": "blocked"},
                indent=2, sort_keys=True))
            return 3
    else:
        snapshot = {}
    key = os.environ.get("GOLDENSWING_EVIDENCE_HMAC_KEY")
    if key is not None and not key.strip():
        key = None
    manifest = build_manifest(snapshot, identity_key=key)
    text = json.dumps(manifest, indent=2, sort_keys=True)
    if args.out:
        try:
            args.out.write_text(text + "\n")
        except OSError:
            print(json.dumps(
                {"ok": False, "findings": ["output_unwritable"],
                 "proof_level": manifest["proof_level"]},
                indent=2, sort_keys=True))
            return 3
    print(text)
    if args.require_live_terminal \
            and manifest["proof_level"] != "live_terminal":
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
