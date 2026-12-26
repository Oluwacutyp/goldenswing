"""Terminal health alert delivery audit-watch escalation delivery+ack audit.

    set GS_TERMINAL_IDENTITY_KEY=<same secret as capture>
    python scripts/terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery.py audit \
        --watch-receipt terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch.json \
        --authorize \
        --delivery-record terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-record.json \
        --ack terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-ack.json \
        --prior-receipt terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-prior.json \
        --out terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery.json

    python scripts/terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery.py verify \
        --receipt terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery.json \
        --watch-receipt terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch.json

The CLI contains no transport and never sends: dispatch is
library-only through an owner-injected sender under
strict-bool authorization (see the module).  ``audit`` grades
declared attempt/ack records against a hash-verified
audit-watch receipt (dedupe/cooldown, bounded
retry/dead-letter, page-ack SLA, fixture is not live, ack is
not fixed); ``verify`` recomputes a receipt exact under its
sealed policy.  There is no send, notify, page, ack, retry,
delete, rotate, or rewrite mode and no such flag; inputs are
never deleted or rewritten, and
sent/external_send/deleted/live_allowed/
promotion_authorized/delivery_proven/condition_fixed are
always False.  The identity key is read from the named
environment variable, never argv; only its presence is bound
into the receipt.  Exit 0 = audit complete (escalation
delivered-declared and ack SLA met, suppressed duplicate, or
none required; verified likewise); exit 3 = blocked or
inconsistent; exit 2 = usage/unreadable input.  Inputs are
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

from goldenswing.execution.terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery import (
    audit_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery,
    verify_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery)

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
                raise InputRefused(
                    f"duplicate_json_key:{path}:{key}")
            obj[key] = value
        return obj

    def no_constants(name):
        raise InputRefused(
            f"nonfinite_json_constant:{path}:{name}")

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


def _read_items(paths, label):
    """Each file holds one object or a list of objects."""
    items = []
    for path in paths or []:
        value = _read_json(path)
        if isinstance(value, dict):
            items.append(value)
        elif isinstance(value, list) and all(
                isinstance(item, dict) for item in value):
            items.extend(value)
        else:
            raise InputRefused(f"{label}_not_object_or_list:{path}")
    return items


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


_POLICY_ARGS = (
    "max_attempts", "cooldown_seconds",
    "retry_backoff_seconds", "max_watch_age_seconds",
    "max_delivery_delay_seconds", "page_ack_sla_seconds",
    "escalate_ack_sla_seconds", "ack_max_seconds")


def _policy_from_args(args):
    policy = {}
    for name in _POLICY_ARGS:
        value = getattr(args, name)
        if value is not None:
            policy[name] = value
    if args.require_ack_for_escalate:
        policy["require_ack_for_escalate"] = True
    if args.allow_accepted_as_delivered:
        policy["allow_accepted_as_delivered"] = True
    return policy or None


def _add_common(parser):
    parser.add_argument("--watch-receipt", required=True,
                        help="audit-watch JSON, hash-verified")
    parser.add_argument("--delivery-record", action="append",
                        default=[],
                        help="declared attempt record JSON "
                             "(object or list); repeatable")
    parser.add_argument("--ack", action="append", default=[],
                        help="acknowledgement JSON; repeatable")
    parser.add_argument("--prior-receipt", action="append",
                        default=[],
                        help="prior audit-watch delivery receipt "
                             "JSON for dedupe/cooldown; "
                             "repeatable")
    parser.add_argument("--authorize", action="store_true",
                        help="declare delivery was authorized "
                             "(strict bool; never sends)")
    for name in _POLICY_ARGS:
        parser.add_argument(
            "--" + name.replace("_", "-"), type=int,
            default=None)
    parser.add_argument("--require-ack-for-escalate",
                        action="store_true")
    parser.add_argument("--allow-accepted-as-delivered",
                        action="store_true")
    parser.add_argument("--identity-key-env",
                        default="GS_TERMINAL_IDENTITY_KEY")
    parser.add_argument("--out", default=None,
                        help="output JSON path (default stdout)")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, allow_abbrev=False)
    subparsers = parser.add_subparsers(dest="mode",
                                       required=True)
    audit_parser = subparsers.add_parser(
        "audit", allow_abbrev=False,
        help="audit declared audit-watch escalation delivery/ack "
             "evidence; never sends")
    _add_common(audit_parser)
    verify_parser = subparsers.add_parser(
        "verify", allow_abbrev=False,
        help="recompute an audit-watch delivery receipt, compare "
             "exact")
    _add_common(verify_parser)
    verify_parser.add_argument("--receipt", required=True,
                               help="audit-watch delivery JSON")
    args = parser.parse_args(argv)
    try:
        watch = _read_receipt(args.watch_receipt, "watch_receipt")
        records = _read_items(args.delivery_record,
                              "delivery_record")
        acks = _read_items(args.ack, "ack")
        priors = _read_items(args.prior_receipt, "prior_receipt")
        receipt = None
        if args.mode == "verify":
            receipt = _read_receipt(args.receipt, "receipt")
    except InputRefused as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2
    identity_key = os.environ.get(args.identity_key_env) or None
    try:
        if args.mode == "audit":
            result = \
                audit_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery(
                    watch, records or None, acks or None,
                    priors or None, authorize=args.authorize,
                    policy=_policy_from_args(args),
                    identity_key=identity_key)
        else:
            result = \
                verify_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery(
                    receipt, watch,
                    records if records else None,
                    acks or None, priors or None,
                    authorize=True if args.authorize else None,
                    policy=_policy_from_args(args),
                    identity_key=identity_key)
    except ValueError as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2
    _emit(args, result)
    state = result.get("state") or \
        result["delivery"]["state"]
    print(f"status={result['status']} ok={result['ok']} "
          f"state={state} sent={result['sent']} "
          f"external_send={result['external_send']} "
          f"findings={result['findings']}", file=sys.stderr)
    return 0 if result["ok"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
