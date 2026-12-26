"""Terminal health scorecard: score / verify, read-only.

    set GS_TERMINAL_IDENTITY_KEY=<same secret as capture>
    python scripts/terminal_health.py score \
        --current-dir terminal-archive \
        --index terminal-archive/index.json \
        --plan terminal-archive/retention-plan.json \
        --audit-receipt terminal-archive/retention-audit.json \
        --before-dir terminal-archive-before \
        --before-index terminal-archive-before/index.json \
        --audit-index terminal-archive-audit-time-index.json \
        --continuity-receipt terminal-archive/continuity.json \
        --archive-verdict terminal-archive/archive-verdict.json \
        --require-retention-chain \
        --require-continuity-receipt --require-archive-verdict \
        --out terminal-archive/health.json

    python scripts/terminal_health.py verify \
        --receipt terminal-archive/health.json \
        --current-dir terminal-archive \
        --index terminal-archive/index.json \
        --plan terminal-archive/retention-plan.json \
        --audit-receipt terminal-archive/retention-audit.json \
        --before-dir terminal-archive-before \
        --before-index terminal-archive-before/index.json \
        --audit-index terminal-archive-audit-time-index.json \
        --continuity-receipt terminal-archive/continuity.json \
        --archive-verdict terminal-archive/archive-verdict.json

There is no delete, rotate, rewrite, or send mode and no such
flag: the scorecard recomputes the continuity receipt and the
archive verdict from the bundles presented, consumes supplied
verdicts only on exact agreement at the scored instant,
consumes the retention-audit receipt through the continuity
chain recomputation, and grades archive integrity, cadence,
staleness, identity drift, demo-to-real chronology, and the
retention chain in the closed vocabulary healthy / degraded /
critical / unknown, each score named by its counted basis.
Alerts are never sent externally.  The identity key is read
from the named environment variable, never argv.  Exit 0 =
evidence complete / receipt verified complete (the grade may
still be degraded -- read it); exit 3 = blocked/inconsistent;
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

from goldenswing.execution.terminal_health import (
    score_terminal_health, verify_terminal_health)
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
    """Build a policy dict from supplied flags, or None.

    None means: score uses the documented daily defaults;
    verify reuses the receipt's declared policy.  Any supplied
    flag builds a partial policy merged over those defaults.
    """
    policy = {}
    for name in ("expected_cadence_seconds", "max_gap_seconds",
                 "stale_after_seconds", "expected_symbol"):
        value = getattr(args, name)
        if value is not None:
            policy[name] = value
    for name in ("require_live_demo", "require_retention_chain",
                 "allow_symbol_variant_change",
                 "require_continuity_receipt",
                 "require_archive_verdict"):
        if getattr(args, name):
            policy[name] = True
    if args.no_require_index:
        policy["require_index"] = False
    return policy or None


def _add_common(parser):
    parser.add_argument("--current-dir", default=None,
                        help="directory of current bundles")
    parser.add_argument("--current-bundle", action="append",
                        default=[],
                        help="current bundle JSON (repeatable)")
    parser.add_argument("--index", default=None,
                        help="current archive index JSON")
    parser.add_argument("--plan", default=None,
                        help="retention plan JSON")
    parser.add_argument("--audit-receipt", default=None,
                        help="retention audit receipt JSON")
    parser.add_argument("--before-dir", default=None,
                        help="directory of bundles as planned")
    parser.add_argument("--before-bundle", action="append",
                        default=[],
                        help="before bundle JSON (repeatable)")
    parser.add_argument("--before-index", default=None,
                        help="exact index the plan was made "
                             "against")
    parser.add_argument("--audit-index", default=None,
                        help="index as it stood at retention "
                             "audit time (omit only when no "
                             "capture was added since)")
    parser.add_argument("--continuity-receipt", default=None,
                        help="continuity receipt JSON, consumed "
                             "only on exact agreement at the "
                             "scored instant")
    parser.add_argument("--archive-verdict", default=None,
                        help="archive verdict JSON, consumed "
                             "only on exact agreement at the "
                             "scored instant")
    parser.add_argument("--expected-cadence-seconds", type=int,
                        default=None)
    parser.add_argument("--max-gap-seconds", type=int,
                        default=None)
    parser.add_argument("--stale-after-seconds", type=int,
                        default=None)
    parser.add_argument("--expected-symbol", default=None)
    parser.add_argument("--require-live-demo",
                        action="store_true")
    parser.add_argument("--require-retention-chain",
                        action="store_true")
    parser.add_argument("--require-continuity-receipt",
                        action="store_true")
    parser.add_argument("--require-archive-verdict",
                        action="store_true")
    parser.add_argument("--allow-symbol-variant-change",
                        action="store_true")
    parser.add_argument("--no-require-index",
                        action="store_true",
                        help="do not block on a missing "
                             "archive index")
    parser.add_argument("--identity-key-env",
                        default="GS_TERMINAL_IDENTITY_KEY")
    parser.add_argument("--out", default=None,
                        help="output JSON path (default stdout)")


def _read_optional(path, label):
    if not path:
        return None
    value = _read_json(path)
    if not isinstance(value, dict):
        raise InputRefused(f"{label}_not_object:{path}")
    return value


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, allow_abbrev=False)
    subparsers = parser.add_subparsers(dest="mode", required=True)
    score_parser = subparsers.add_parser(
        "score", allow_abbrev=False, help="score terminal health; read-only, "
                      "never deletes or sends")
    _add_common(score_parser)
    verify_parser = subparsers.add_parser(
        "verify", allow_abbrev=False, help="recompute a health receipt, "
                       "compare exact")
    _add_common(verify_parser)
    verify_parser.add_argument("--receipt", required=True,
                               help="health receipt JSON")
    args = parser.parse_args(argv)
    excluded = {Path(p).resolve() for p in (
        args.index, args.plan, args.audit_receipt,
        args.before_index, args.audit_index,
        args.continuity_receipt, args.archive_verdict, args.out,
        getattr(args, "receipt", None)) if p}
    try:
        current = _load_bundles(args.current_bundle,
                                args.current_dir, excluded,
                                "current")
        before = None
        if args.before_dir or args.before_bundle:
            before = _load_bundles(args.before_bundle,
                                   args.before_dir, excluded,
                                   "before")
        index = _read_optional(args.index, "index")
        plan = _read_optional(args.plan, "plan")
        audit_receipt = _read_optional(args.audit_receipt,
                                       "audit_receipt")
        before_index = _read_optional(args.before_index,
                                      "before_index")
        audit_index = _read_optional(args.audit_index,
                                     "audit_index")
        continuity_receipt = _read_optional(
            args.continuity_receipt, "continuity_receipt")
        archive_verdict = _read_optional(
            args.archive_verdict, "archive_verdict")
        receipt = None
        if args.mode == "verify":
            receipt = _read_optional(args.receipt, "receipt")
    except InputRefused as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2

    identity_key = os.environ.get(args.identity_key_env) or None
    common = dict(
        index=index, retention_plan=plan,
        retention_audit=audit_receipt, before_bundles=before,
        before_index=before_index, audit_index=audit_index,
        continuity_receipt=continuity_receipt,
        archive_verdict=archive_verdict,
        policy=_policy_from_args(args),
        identity_key=identity_key)
    try:
        if args.mode == "score":
            result = score_terminal_health(current, **common)
        else:
            result = verify_terminal_health(receipt, current,
                                            **common)
    except ValueError as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2
    _emit(args, result)
    if args.mode == "score":
        print(f"status={result['status']} ok={result['ok']} "
              f"health_grade={result['health_grade']} "
              f"score_bps={result['score_bps']} "
              f"weakest={result['weakest_components']} "
              f"deleted={result['deleted']} "
              f"findings={result['findings']} "
              f"warnings={result['warnings']} "
              f"owed={result['owed']}", file=sys.stderr)
    else:
        print(f"status={result['status']} ok={result['ok']} "
              f"receipt_status={result['receipt_status']} "
              f"health_grade={result['health_grade']} "
              f"score_bps={result['score_bps']} "
              f"deleted={result['deleted']} "
              f"sent={result['sent']} "
              f"findings={result['findings']}", file=sys.stderr)
    return 0 if result["ok"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
