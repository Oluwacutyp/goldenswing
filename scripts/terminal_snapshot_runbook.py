"""Terminal snapshot runbook + kept-bundle verifier.

Print the host runbook:

    python scripts/terminal_snapshot_runbook.py --runbook

Verify a kept bundle (producer outputs, demo first):

    set GS_TERMINAL_IDENTITY_KEY=<same secret as capture>
    python scripts/terminal_snapshot_runbook.py \
        --manifest terminal-manifest-demo.json \
        --receipt terminal-receipt-demo.json \
        --expected-environment demo --require-live

A real-environment live bundle additionally needs the demo
bundle re-verified (--demo-manifest/--demo-receipt, or a combined
--demo-bundle); a demo hash alone is named owed, never proof.
The identity key is read from the named environment variable,
never argv.  Exit 0 = complete (and live, if required);
exit 3 = blocked/inconsistent; exit 2 = usage/unreadable input.
Input files are size-capped, must be regular files, and are
opened no-follow where the platform supports it; duplicate JSON
keys and NaN/Infinity are refused named.
"""
from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.execution.terminal_snapshot_runbook import (
    runbook, verify_bundle)

MAX_INPUT_BYTES = 5_000_000


class InputRefused(Exception):
    pass


def _read_json(path):
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise InputRefused(
            f"cannot_open:{path}:{type(exc).__name__}") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise InputRefused(f"not_regular_file:{path}")
        if info.st_size > MAX_INPUT_BYTES:
            raise InputRefused(
                f"input_too_large:{path}:{info.st_size}"
                f">{MAX_INPUT_BYTES}")
        chunks = []
        remaining = MAX_INPUT_BYTES + 1
        while remaining > 0:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        raw = b"".join(chunks)
    finally:
        os.close(fd)
    if len(raw) > MAX_INPUT_BYTES:
        raise InputRefused(f"input_too_large:{path}")

    def no_duplicates(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise InputRefused(f"duplicate_json_key:{path}:{key}")
            obj[key] = value
        return obj

    def no_constants(name):
        raise InputRefused(f"nonfinite_json_constant:{path}:{name}")

    try:
        return json.loads(raw.decode("utf-8"),
                          object_pairs_hook=no_duplicates,
                          parse_constant=no_constants)
    except InputRefused:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputRefused(
            f"malformed_json:{path}:{type(exc).__name__}") from exc


def _bundle_from_args(args, prefix=""):
    combined = getattr(args, f"{prefix}bundle")
    manifest_path = getattr(args, f"{prefix}manifest")
    receipt_path = getattr(args, f"{prefix}receipt")
    snapshot_path = getattr(args, f"{prefix}snapshot", None) \
        if not prefix else None
    if combined:
        if manifest_path or receipt_path or snapshot_path:
            raise InputRefused(
                f"--{prefix}bundle cannot combine with separate "
                "manifest/receipt/snapshot inputs")
        bundle = _read_json(combined)
        if not isinstance(bundle, dict):
            raise InputRefused(f"bundle_not_object:{combined}")
        return bundle
    if manifest_path is None and receipt_path is None:
        return None
    if not manifest_path or not receipt_path:
        raise InputRefused(
            f"--{prefix}manifest and --{prefix}receipt are "
            "required together")
    bundle = {"manifest": _read_json(manifest_path),
              "receipt": _read_json(receipt_path)}
    if snapshot_path:
        bundle["snapshot"] = _read_json(snapshot_path)
    return bundle


def _write_atomic(path, payload):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True)
                   + "\n", encoding="utf-8")
    os.replace(tmp, path)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runbook", action="store_true",
                        help="print the ordered host runbook")
    parser.add_argument("--bundle", default=None,
                        help="combined manifest+receipt[+snapshot] JSON")
    parser.add_argument("--manifest", default=None)
    parser.add_argument("--receipt", default=None)
    parser.add_argument("--snapshot", default=None,
                        help="private raw snapshot (full recompute)")
    parser.add_argument("--demo-bundle", default=None)
    parser.add_argument("--demo-manifest", default=None)
    parser.add_argument("--demo-receipt", default=None)
    parser.add_argument("--demo-proof-hash", default=None,
                        help="hash only; named owed, never proof")
    parser.add_argument("--expected-environment", default=None,
                        choices=("demo", "contest", "real"))
    parser.add_argument("--require-live", action="store_true")
    parser.add_argument("--identity-key-env",
                        default="GS_TERMINAL_IDENTITY_KEY")
    parser.add_argument("--out", default=None,
                        help="verdict JSON path (default stdout)")
    args = parser.parse_args(argv)

    if args.runbook:
        print(json.dumps(runbook(), indent=2, sort_keys=True))
        return 0
    try:
        bundle = _bundle_from_args(args)
        if bundle is None:
            raise InputRefused(
                "no bundle input: --bundle or "
                "--manifest + --receipt required")
        demo_bundle = _bundle_from_args(args, prefix="demo_")
    except InputRefused as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2

    identity_key = os.environ.get(args.identity_key_env) or None
    verdict = verify_bundle(
        bundle, identity_key=identity_key,
        expected_environment=args.expected_environment,
        require_live=args.require_live,
        demo_bundle=demo_bundle,
        demo_proof_hash=args.demo_proof_hash)
    if args.out:
        _write_atomic(args.out, verdict)
    else:
        print(json.dumps(verdict, indent=2, sort_keys=True))
    print(f"status={verdict['status']} ok={verdict['ok']} "
          f"proof_level={verdict['proof_level']} "
          f"environment={verdict['environment']} "
          f"findings={verdict['findings']} owed={verdict['owed']}",
          file=sys.stderr)
    return 0 if verdict["ok"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
