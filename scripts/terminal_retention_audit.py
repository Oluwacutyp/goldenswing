"""Terminal snapshot retention audit: audit / verify, read-only.

    set GS_TERMINAL_IDENTITY_KEY=<same secret as capture>
    python scripts/terminal_retention_audit.py audit \
        --plan terminal-archive/retention-plan.json \
        --before-dir terminal-archive-before \
        --before-index terminal-archive-before/index.json \
        --current-dir terminal-archive \
        --current-index terminal-archive/index.json \
        --out terminal-archive/retention-audit.json

    python scripts/terminal_retention_audit.py verify \
        --receipt terminal-archive/retention-audit.json \
        --plan terminal-archive/retention-plan.json \
        --before-dir terminal-archive-before \
        --before-index terminal-archive-before/index.json \
        --current-dir terminal-archive \
        --current-index terminal-archive/index.json

There is no delete, rotate, or rewrite mode and no such flag:
the audit re-verifies the retention plan by recomputation,
derives the observed pruned set (before minus current, by
bundle hash), and checks it matches the plan's candidate set
exactly, with protected anchors, legal holds, demo-first
chronology, and the rebuilt index verified -- or names why
not.  ``--before-index`` must be the exact index the plan was
made against.  The identity key is read from the named
environment variable, never argv.  Exit 0 = audit complete /
receipt verified complete; exit 3 = blocked/inconsistent;
exit 2 = usage/unreadable input.  Inputs are size-capped,
regular-file, no-follow where supported; duplicate JSON keys
and NaN/Infinity are refused.
"""
from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.execution.terminal_retention_audit import (
    audit_retention, verify_retention_audit)
from goldenswing.execution.terminal_snapshot_archive import (
    MAX_ARCHIVE_BUNDLES)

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


def _load_bundles(bundle_paths, archive_dir, excluded, label):
    paths = [Path(p) for p in bundle_paths]
    if archive_dir:
        directory = Path(archive_dir)
        if directory.is_symlink() or not directory.is_dir():
            raise InputRefused(
                f"{label}_archive_dir_not_directory:{directory}")
        for child in sorted(directory.iterdir(),
                            key=lambda p: p.name):
            if child.resolve() in excluded:
                continue
            if child.is_dir() and not child.is_symlink():
                print(f"note: skipped subdirectory {child}",
                      file=sys.stderr)
                continue
            if child.suffix != ".json":
                print(f"note: skipped non-json file {child}",
                      file=sys.stderr)
                continue
            paths.append(child)
    if not paths:
        raise InputRefused(
            f"no {label} bundles: --{label}-dir or "
            f"--{label}-bundle required")
    if len(paths) > MAX_ARCHIVE_BUNDLES:
        raise InputRefused(
            f"{label}_archive_too_large:"
            f"{len(paths)}>{MAX_ARCHIVE_BUNDLES}")
    bundles = []
    for path in paths:
        bundle = _read_json(path)
        if not isinstance(bundle, dict):
            raise InputRefused(f"bundle_not_object:{path}")
        bundles.append(bundle)
    return bundles


def _write_atomic(path, payload):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True)
                   + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _emit(args, payload):
    if args.out:
        _write_atomic(args.out, payload)
    else:
        print(json.dumps(payload, indent=2, sort_keys=True))


def _policy_from_args(args):
    """Build a policy dict, or None to reuse the plan's policy."""
    supplied = any(value is not None for value in (
        args.max_age_seconds, args.keep_minimum_per_environment,
        args.keep_minimum_per_proof_level)) or bool(args.legal_hold)
    if not supplied:
        return None
    policy = {"legal_hold_bundle_hashes": list(args.legal_hold)}
    for name in ("max_age_seconds",
                 "keep_minimum_per_environment",
                 "keep_minimum_per_proof_level"):
        value = getattr(args, name)
        if value is not None:
            policy[name] = value
    return policy


def _add_common(parser):
    parser.add_argument("--plan", required=True,
                        help="retention plan JSON")
    parser.add_argument("--before-dir", default=None,
                        help="directory of bundles as planned")
    parser.add_argument("--before-bundle", action="append",
                        default=[],
                        help="before bundle JSON (repeatable)")
    parser.add_argument("--before-index", default=None,
                        help="exact index the plan was made "
                             "against")
    parser.add_argument("--current-dir", default=None,
                        help="directory of bundles as they are now")
    parser.add_argument("--current-bundle", action="append",
                        default=[],
                        help="current bundle JSON (repeatable)")
    parser.add_argument("--current-index", default=None,
                        help="current (rebuilt) archive index JSON")
    parser.add_argument("--max-age-seconds", type=int,
                        default=None)
    parser.add_argument("--keep-minimum-per-environment",
                        type=int, default=None)
    parser.add_argument("--keep-minimum-per-proof-level",
                        type=int, default=None)
    parser.add_argument("--legal-hold", action="append",
                        default=[], metavar="BUNDLE_HASH",
                        help="bundle hash under legal hold "
                             "(repeatable)")
    parser.add_argument("--identity-key-env",
                        default="GS_TERMINAL_IDENTITY_KEY")
    parser.add_argument("--out", default=None,
                        help="output JSON path (default stdout)")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="mode", required=True)
    audit_parser = subparsers.add_parser(
        "audit", help="audit observed prune vs plan; read-only")
    _add_common(audit_parser)
    verify_parser = subparsers.add_parser(
        "verify", help="recompute an audit receipt, compare exact")
    _add_common(verify_parser)
    verify_parser.add_argument("--receipt", required=True,
                               help="retention audit receipt JSON")
    args = parser.parse_args(argv)
    excluded = {Path(p).resolve() for p in (
        args.plan, args.before_index, args.current_index,
        args.out, getattr(args, "receipt", None)) if p}
    try:
        before = _load_bundles(args.before_bundle, args.before_dir,
                               excluded, "before")
        current = _load_bundles(args.current_bundle,
                                args.current_dir, excluded,
                                "current")
        plan = _read_json(args.plan)
        if not isinstance(plan, dict):
            raise InputRefused(f"plan_not_object:{args.plan}")
        before_index = _read_json(args.before_index) \
            if args.before_index else None
        if before_index is not None \
                and not isinstance(before_index, dict):
            raise InputRefused(
                f"before_index_not_object:{args.before_index}")
        current_index = _read_json(args.current_index) \
            if args.current_index else None
        if current_index is not None \
                and not isinstance(current_index, dict):
            raise InputRefused(
                f"current_index_not_object:{args.current_index}")
        receipt = None
        if args.mode == "verify":
            receipt = _read_json(args.receipt)
            if not isinstance(receipt, dict):
                raise InputRefused(
                    f"receipt_not_object:{args.receipt}")
    except InputRefused as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2

    identity_key = os.environ.get(args.identity_key_env) or None
    try:
        if args.mode == "audit":
            result = audit_retention(
                plan, before, current, before_index=before_index,
                current_index=current_index,
                policy=_policy_from_args(args),
                identity_key=identity_key)
        else:
            result = verify_retention_audit(
                receipt, plan, before, current,
                before_index=before_index,
                current_index=current_index,
                policy=_policy_from_args(args),
                identity_key=identity_key)
    except ValueError as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2
    _emit(args, result)
    if args.mode == "audit":
        print(f"status={result['status']} ok={result['ok']} "
              f"phase={result['phase']} "
              f"counts={result['counts']} "
              f"deleted={result['deleted']} "
              f"findings={result['findings']} "
              f"owed={result['owed']}", file=sys.stderr)
    else:
        print(f"status={result['status']} ok={result['ok']} "
              f"receipt_status={result['receipt_status']} "
              f"phase={result['phase']} "
              f"deleted={result['deleted']} "
              f"findings={result['findings']}", file=sys.stderr)
    return 0 if result["ok"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
