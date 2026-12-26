"""Terminal health alert delivery audit-watch: watch / verify.

    set GS_TERMINAL_IDENTITY_KEY=<same secret as capture>
    python scripts/terminal_health_alert_delivery_watch.py watch \
        --current-receipt terminal-archive/delivery-audit-2.json \
        --previous-receipt terminal-archive/delivery-audit-1.json \
        --out terminal-archive/delivery-watch.json

    python scripts/terminal_health_alert_delivery_watch.py verify \
        --receipt terminal-archive/delivery-watch.json \
        --current-receipt terminal-archive/delivery-audit-2.json \
        --previous-receipt terminal-archive/delivery-audit-1.json

Read-only over delivery audit receipts: the previous (and
current) receipt is hash-verified, never trusted, and the
change between them is classified into the closed event
vocabulary (baseline/no_change/new_finding/finding_resolved/
dead_letter_growth/ack_rate_drop/fixture_as_live/recovered/
rung_down) under thresholds sealed into the watch receipt.
There is no send, notify, page, ack, delete, rotate, or
rewrite mode and no such flag: escalation is a named
recommendation only (sent/external_send always False), and
inputs are never deleted or rewritten.  The identity key is
read from the named environment variable, never argv; only
its presence is bound into the receipt.  Exit 0 = watch
complete (no escalation owed, current audit complete;
verified likewise); exit 3 = blocked or inconsistent
(escalation owed, tampered/unverified receipt, stale
current); exit 2 = usage/unreadable input.  Inputs are
size-capped, regular-file, no-follow where supported;
duplicate JSON keys and NaN/Infinity are refused.
"""
from __future__ import annotations

import argparse
import json
import os
import stat
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.execution.terminal_health_alert_delivery_watch import (
    verify_health_alert_delivery_watch,
    watch_health_alert_delivery)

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


def _read_receipt(path, label):
    if not path:
        return None
    value = _read_json(path)
    if not isinstance(value, dict):
        raise InputRefused(f"{label}_not_object:{path}")
    return value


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
    policy = {}
    for name in ("dead_letter_growth_threshold",
                 "dead_letter_page_threshold",
                 "ack_rate_drop_threshold_bps",
                 "max_current_age_seconds"):
        value = getattr(args, name)
        if value is not None:
            policy[name] = value
    if args.require_previous:
        policy["require_previous"] = True
    if args.no_fingerprint_change_baseline:
        policy["allow_fingerprint_change_baseline"] = False
    return policy or None


def _add_common(parser):
    parser.add_argument("--current-receipt", required=True,
                        help="current delivery audit JSON, "
                             "hash-verified")
    parser.add_argument("--previous-receipt", default=None,
                        help="previous delivery audit JSON, "
                             "hash-verified (omit = baseline)")
    parser.add_argument("--dead-letter-growth-threshold",
                        type=int, default=None)
    parser.add_argument("--dead-letter-page-threshold",
                        type=int, default=None)
    parser.add_argument("--ack-rate-drop-threshold-bps",
                        type=int, default=None)
    parser.add_argument("--max-current-age-seconds",
                        type=int, default=None)
    parser.add_argument("--require-previous",
                        action="store_true")
    parser.add_argument("--no-fingerprint-change-baseline",
                        action="store_true")
    parser.add_argument("--identity-key-env",
                        default="GS_TERMINAL_IDENTITY_KEY")
    parser.add_argument("--out", default=None,
                        help="output JSON path (default stdout)")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, allow_abbrev=False)
    subparsers = parser.add_subparsers(dest="mode", required=True)
    watch_parser = subparsers.add_parser(
        "watch", allow_abbrev=False,
        help="watch current vs previous delivery audit; "
             "never sends")
    _add_common(watch_parser)
    verify_parser = subparsers.add_parser(
        "verify", allow_abbrev=False,
        help="recompute a watch receipt, compare exact")
    _add_common(verify_parser)
    verify_parser.add_argument("--receipt", required=True,
                               help="delivery watch JSON")
    args = parser.parse_args(argv)
    try:
        current = _read_receipt(
            args.current_receipt, "current_receipt")
        previous = _read_receipt(
            args.previous_receipt, "previous_receipt")
        receipt = None
        if args.mode == "verify":
            receipt = _read_receipt(args.receipt, "receipt")
    except InputRefused as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2
    identity_key = os.environ.get(args.identity_key_env) or None
    try:
        if args.mode == "watch":
            result = watch_health_alert_delivery(
                current, previous,
                policy=_policy_from_args(args),
                identity_key=identity_key)
        else:
            result = verify_health_alert_delivery_watch(
                receipt, current, previous,
                policy=_policy_from_args(args),
                identity_key=identity_key)
    except ValueError as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2
    _emit(args, result)
    print(f"status={result['status']} ok={result['ok']} "
          f"events={result['events']} "
          f"primary_event={result['primary_event']} "
          f"recommended_action="
          f"{result.get('recommended_action') or result['escalation']['recommended_action']} "
          f"sent={result['sent']} "
          f"external_send={result['external_send']} "
          f"findings={result['findings']}", file=sys.stderr)
    return 0 if result["ok"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
