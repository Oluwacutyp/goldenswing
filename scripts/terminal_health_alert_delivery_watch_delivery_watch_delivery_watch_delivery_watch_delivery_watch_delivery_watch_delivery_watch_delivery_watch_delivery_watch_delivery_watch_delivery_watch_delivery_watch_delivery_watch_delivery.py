"""Terminal health alert delivery audit-watch escalation delivery+ack audit.

    set GS_TERMINAL_IDENTITY_KEY=<same secret as capture>
    python scripts/terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery.py audit \
        --watch-receipt terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch.json \
        --authorize \
        --delivery-record terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-record.json \
        --ack terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-ack.json \
        --prior-receipt terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-prior.json \
        --out terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery.json

    python scripts/terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery.py verify \
        --receipt terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery.json \
        --watch-receipt terminal-archive/watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch-delivery-watch.json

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
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.execution.terminal_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery import (
    audit_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery,
    verify_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery,
    SCHEMA, VERIFY_SCHEMA)

MAX_INPUT_BYTES = 5_000_000
_REPORT_SCHEMAS = {SCHEMA, VERIFY_SCHEMA}

def _bounded_int(text):
    """argparse int that never echoes an unbounded value."""
    if len(text) > 19:
        raise argparse.ArgumentTypeError("integer too large")
    try:
        return int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(
            "invalid integer") from None




class InputRefused(Exception):
    pass


def _no_lone_surrogates(value):
    """Refuse lone-surrogate strings anywhere in a strict
    JSON value: a "\\ud800" escape parses in Python but
    crashes every UTF-8 consumer downstream and re-emits
    as JSON text no strict parser reads the same.  A
    valid surrogate pair already combined into one code
    point at parse time and stays accepted."""
    stack = [value]
    while stack:
        node = stack.pop()
        if type(node) is str:
            if any(0xD800 <= ord(ch) <= 0xDFFF
                   for ch in node):
                raise ValueError(
                    "lone surrogate in strict JSON")
        elif type(node) is dict:
            stack.extend(node.keys())
            stack.extend(node.values())
        elif type(node) is list:
            stack.extend(node)
    return value


def _read_json(path):
    flags = (os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
             | getattr(os, "O_NONBLOCK", 0))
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
                raise InputRefused(f"duplicate_json_key:{path}")
            obj[key] = value
        return obj

    def no_constants(name):
        raise InputRefused(
            f"nonfinite_json_constant:{path}:{name}")

    def bounded_float(text):
        # 1e999 mints inf without spelling Infinity.
        value = float(text)
        if value - value != 0:
            raise InputRefused(
                f"nonfinite_json_number:{path}")
        return value

    def bounded_int(text):
        if len(text.lstrip("-")) > 30:
            raise InputRefused(
                f"integer_too_large:{path}")
        return int(text)

    depth = 0
    in_string = False
    escaped = False
    for byte in raw:
        char = chr(byte)
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in "[{":
            depth += 1
            if depth > 200:
                raise InputRefused(
                    f"json_nesting_too_deep:{path}")
        elif char in "]}":
            depth -= 1
    try:
        return _no_lone_surrogates(json.loads(raw.decode("utf-8"),
                          object_pairs_hook=no_duplicates,
                          parse_constant=no_constants,
                          parse_float=bounded_float,
                          parse_int=bounded_int))
    except InputRefused:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError,
            RecursionError, ValueError, MemoryError) as exc:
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
    parent = path.parent if str(path.parent) else Path(".")
    if not parent.is_dir():
        raise InputRefused(f"out_dir_not_directory:{parent}")
    if path.is_dir() and not path.is_symlink():
        raise InputRefused(f"out_is_directory:{path}")
    try:
        text = json.dumps(payload, indent=2, sort_keys=True,
                          allow_nan=False) + "\n"
    except (ValueError, RecursionError, MemoryError) as exc:
        raise InputRefused(
            f"out_not_serializable:{path}:"
            f"{type(exc).__name__}") from exc
    # Unique O_EXCL temp in the destination directory: a
    # pre-planted predictable "<out>.tmp" symlink is never
    # followed, and os.replace swaps the destination name
    # itself (a symlinked --out is refused earlier).
    try:
        fd, tmp_name = tempfile.mkstemp(
            dir=str(parent), prefix=path.name + ".",
            suffix=".tmp")
    except OSError as exc:
        raise InputRefused(
            f"out_write_failed:{path}:"
            f"{type(exc).__name__}") from exc
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except OSError as exc:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise InputRefused(
            f"out_write_failed:{path}:"
            f"{type(exc).__name__}") from exc
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _refuse_out_over_input(args):
    """Refuse --out resolving to any input evidence file.

    Every string/list argument except --out and the named
    non-path flags is treated as an input path; directories
    are walked for JSON evidence.  An existing --out is
    replaced only when it is a prior report of this same
    tool (schema-checked); evidence is never destroyed.
    """
    if not getattr(args, "out", None):
        return
    out = Path(args.out)
    if out.is_symlink():
        raise InputRefused(f"out_is_symlink:{args.out}")
    out_resolved = out.resolve()
    skip = {"out", "mode", "expected_symbol",
            "identity_key_env"}
    inputs = []
    for name, value in vars(args).items():
        if name in skip:
            continue
        values = value if isinstance(value, list) else [value]
        for raw in values:
            if isinstance(raw, str) and raw:
                inputs.append(raw)
    for raw in inputs:
        candidate = Path(raw)
        if candidate.is_dir() and not candidate.is_symlink():
            children = [str(child) for child in
                        candidate.rglob("*")
                        if child.suffix.lower() == ".json"
                        and not child.is_dir()]
            for child_raw in children:
                child = Path(child_raw)
                same = child.resolve() == out_resolved
                if not same and child.exists() and out.exists():
                    try:
                        same = os.path.samefile(child, out)
                    except OSError:
                        same = False
                if same:
                    # Allowed only as prior same-tool report,
                    # schema-checked below.
                    pass
            if candidate.resolve() == out_resolved:
                raise InputRefused(
                    f"out_resolves_to_input:{args.out}:{raw}")
            continue
        same = candidate.resolve() == out_resolved
        if not same and candidate.exists() and out.exists():
            try:
                same = os.path.samefile(candidate, out)
            except OSError:
                same = False
        if same:
            raise InputRefused(
                f"out_resolves_to_input:{args.out}:{raw}")
    if out.exists():
        if not out.is_file():
            raise InputRefused(
                f"out_resolves_to_existing_non_report:"
                f"{args.out}")
        try:
            existing = _read_json(out)
        except InputRefused:
            existing = None
        if not isinstance(existing, dict) or existing.get(
                "schema") not in _REPORT_SCHEMAS:
            raise InputRefused(
                f"out_resolves_to_existing_non_report:"
                f"{args.out}")

def _emit(args, payload):
    if args.out:
        _write_atomic(args.out, payload)
    else:
        try:
            print(json.dumps(payload, indent=2, sort_keys=True,
                             allow_nan=False))
        except (ValueError, RecursionError,
                MemoryError) as exc:
            raise InputRefused(
                f"out_not_serializable:stdout:"
                f"{type(exc).__name__}") from exc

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
            "--" + name.replace("_", "-"), type=_bounded_int,
            default=None)
    parser.add_argument("--require-ack-for-escalate",
                        action="store_true")
    parser.add_argument("--allow-accepted-as-delivered",
                        action="store_true")
    parser.add_argument("--identity-key-env",
                        default="GS_TERMINAL_IDENTITY_KEY")
    parser.add_argument("--out", default=None,
                        help="output JSON path (default stdout)")


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # Named codes only; argv values are never echoed
        # (hostile27: bare argparse echoed secret tokens).
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


_REPEATABLE = {'ack', 'prior-receipt', 'delivery-record'}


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
            if name not in _REPEATABLE:
                if name in seen:
                    print("usage: bad_input", file=sys.stderr)
                    return 2
                seen.add(name)
    parser = _Parser(
        description=__doc__, allow_abbrev=False)
    subparsers = parser.add_subparsers(
        dest="mode", required=True, parser_class=_Parser)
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
    if tokens in (["-h"], ["--help"]):
        parser.print_help()
        return 0
    if len(tokens) == 2 and tokens[0] in ("audit", "verify") \
            and tokens[1] in ("-h", "--help"):
        (audit_parser if tokens[0] == "audit"
         else verify_parser).print_help()
        return 0
    if any(t in ("-h", "--help") for t in tokens):
        print("usage: bad_input", file=sys.stderr)
        return 2
    args = parser.parse_args(tokens)
    if getattr(args, "identity_key_env", "GS_TERMINAL_IDENTITY_KEY") != "GS_TERMINAL_IDENTITY_KEY":
        print("usage: identity_key_env_not_allowed", file=sys.stderr)
        return 2
    try:
        _refuse_out_over_input(args)
    except InputRefused as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2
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
                audit_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery(
                    watch, records or None, acks or None,
                    priors or None, authorize=args.authorize,
                    policy=_policy_from_args(args),
                    identity_key=identity_key)
        else:
            result = \
                verify_health_alert_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery_watch_delivery(
                    receipt, watch,
                    records if records else None,
                    acks or None, priors or None,
                    authorize=True if args.authorize else None,
                    policy=_policy_from_args(args),
                    identity_key=identity_key)
    except (ValueError, OverflowError, RecursionError,
            MemoryError) as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2
    try:
        _emit(args, result)
    except (InputRefused, OSError) as exc:
        print(f"usage: out_unwritable:{args.out}:{exc}",
              file=sys.stderr)
        return 2
    state = result.get("state") or \
        result["delivery"]["state"]
    print(f"status={result['status']} ok={result['ok']} "
          f"state={state} sent={result['sent']} "
          f"external_send={result['external_send']} "
          f"findings={result['findings']}", file=sys.stderr)
    return 0 if result["ok"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
