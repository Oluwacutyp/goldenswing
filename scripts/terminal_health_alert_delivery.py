"""Terminal health alert delivery/ack audit: audit / verify, never sends.

    set GS_TERMINAL_IDENTITY_KEY=<same secret as capture>
    python scripts/terminal_health_alert_delivery.py audit \
        --alert-receipt terminal-archive/alert.json \
        --health-receipt terminal-archive/health-2.json \
        --current-dir terminal-archive \
        --index terminal-archive/index.json \
        --delivery-record terminal-archive/delivery-1.json \
        --ack terminal-archive/ack.json \
        --out terminal-archive/delivery-audit.json

    python scripts/terminal_health_alert_delivery.py verify \
        --receipt terminal-archive/delivery-audit.json \
        --alert-receipt terminal-archive/alert.json \
        --health-receipt terminal-archive/health-2.json \
        --current-dir terminal-archive \
        --index terminal-archive/index.json \
        --delivery-record terminal-archive/delivery-1.json

The alert decision is recomputation-verified against the
bundles; delivery records and acknowledgements are declared
hash-bound inputs audited against it.  Fixture delivery is
not live delivery, an acknowledgement is not a fix, and
there is no send, notify, page, ack, delete, rotate, or
rewrite mode and no such flag: dispatch exists only as an
owner-injected sender callable in library code, never in
this CLI (sent/external_send always False).  The identity
key is read from the named environment variable, never argv.
Exit 0 = delivery evidence complete (delivered as required,
or none required; verified likewise); exit 3 = blocked or
inconsistent (undelivered, fixture-only, failed, unacked
page, tampered evidence); exit 2 = usage/unreadable input.
Inputs are size-capped, regular-file, no-follow where
supported; duplicate JSON keys and NaN/Infinity are refused.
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

from goldenswing.execution.terminal_health_alert_delivery import (
    audit_health_alert_delivery,
    verify_health_alert_delivery,
    SCHEMA, VERIFY_SCHEMA)
from goldenswing.execution.terminal_evidence import (
    identity_key_map)
from goldenswing.execution.terminal_snapshot_archive import (
    MAX_ARCHIVE_BUNDLES)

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
        raise InputRefused(f"nonfinite_json_constant:{path}:{name}")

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


def _load_bundles(bundle_paths, archive_dir, excluded, label):
    """Load bundles with the labels the archive index binds.

    Directory bundles are walked recursively and labelled by
    archive-relative path (``.json``/``.JSON``), exactly as the
    archive CLI binds them; explicit bundles inside the
    directory take their relative label, others
    ``external:<basename>``.  Returns ``(bundles, labels)`` so
    a renamed/swapped bundle mismatches its index by name.
    """
    inputs = []  # (path, label)
    skipped = 0
    archive_root = None
    if archive_dir:
        directory = Path(archive_dir)
        if directory.is_symlink() or not directory.is_dir():
            raise InputRefused(
                f"{label}_archive_dir_not_directory:{directory}")
        archive_root = directory.resolve()
        stack = [directory]
        while stack:
            current = stack.pop()
            try:
                children = sorted(current.iterdir(),
                                  key=lambda p: p.name)
            except OSError as exc:
                raise InputRefused(
                    f"{label}_archive_dir_unreadable:{current}:"
                    f"{type(exc).__name__}") from exc
            for child in children:
                if child.resolve() in excluded:
                    continue
                if child.is_dir() and not child.is_symlink():
                    stack.append(child)
                    continue
                if child.suffix.lower() != ".json":
                    skipped += 1
                    continue
                inputs.append((
                    child,
                    child.relative_to(directory).as_posix()))
        inputs.sort(key=lambda item: item[1])
    label_paths = {lbl: Path(path).resolve()
                   for path, lbl in inputs}
    for raw in bundle_paths:
        path = Path(raw)
        resolved = path.resolve()
        lbl = None
        if archive_root is not None:
            try:
                lbl = resolved.relative_to(
                    archive_root).as_posix()
            except ValueError:
                lbl = None
        if lbl is None:
            lbl = f"external:{path.name}"
            if lbl in label_paths and label_paths[lbl] != resolved:
                raise InputRefused(
                    f"duplicate_explicit_bundle_name:{path.name}")
        label_paths[lbl] = resolved
        inputs.append((path, lbl))
    if skipped:
        print(f"note: skipped {skipped} non-bundle entries",
              file=sys.stderr)
    if not inputs:
        raise InputRefused(
            f"no {label} bundles: --{label}-dir or "
            f"--{label}-bundle required")
    if len(inputs) > MAX_ARCHIVE_BUNDLES:
        raise InputRefused(
            f"{label}_archive_too_large:"
            f"{len(inputs)}>{MAX_ARCHIVE_BUNDLES}")
    bundles = []
    for path, _lbl in inputs:
        bundle = _read_json(path)
        if not isinstance(bundle, dict):
            raise InputRefused(f"bundle_not_object:{path}")
        bundles.append(bundle)
    return bundles, [lbl for _path, lbl in inputs]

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
            "expected_symbol_digits",
            "expected_symbol_point",
            "identity_key_env", "prev_identity_key_env"}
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

def _read_optional(path, label):
    if not path:
        return None
    value = _read_json(path)
    if not isinstance(value, dict):
        raise InputRefused(f"{label}_not_object:{path}")
    return value




def _health_policy_from_args(args):
    policy = {}
    for name in ("expected_cadence_seconds", "max_gap_seconds",
                 "stale_after_seconds", "expected_symbol",
                 "expected_symbol_digits",
                 "expected_symbol_point"):
        value = getattr(args, name)
        if value is not None:
            policy[name] = value
    for name in ("require_live_demo", "require_retention_chain",
                 "allow_symbol_variant_change",
                 "allow_demo_identity_change",
                 "require_continuity_receipt",
                 "require_archive_verdict"):
        if getattr(args, name):
            policy[name] = True
    if args.no_require_index:
        policy["require_index"] = False
    return policy or None


def _alert_policy_from_args(args):
    policy = {}
    for name in ("degraded_escalate_after",
                 "critical_escalate_after",
                 "unknown_escalate_after",
                 "score_drop_escalate_bps",
                 "renotify_after_seconds",
                 "max_current_receipt_age_seconds",
                 "ack_max_seconds"):
        value = getattr(args, name)
        if value is not None:
            policy[name] = value
    if args.ack_can_suppress_page:
        policy["ack_can_suppress_page"] = True
    if args.require_history:
        policy["require_history"] = True
    return policy or None


def _delivery_policy_from_args(args):
    policy = {}
    for name in ("max_delivery_delay_seconds",
                 "page_ack_sla_seconds",
                 "escalate_ack_sla_seconds",
                 "delivery_ack_max_seconds"):
        value = getattr(args, name)
        if value is not None:
            key = "ack_max_seconds" if name == \
                "delivery_ack_max_seconds" else name
            policy[key] = value
    if args.require_ack_for_escalate:
        policy["require_ack_for_escalate"] = True
    if args.allow_accepted_as_delivered:
        policy["allow_accepted_as_delivered"] = True
    return policy or None


def _add_common(parser):
    parser.add_argument("--alert-receipt", required=True,
                        help="alert decision JSON, "
                             "recomputation-verified")
    parser.add_argument("--health-receipt", action="append",
                        default=[], required=True,
                        help="health receipt JSON, oldest to "
                             "latest (repeatable)")
    parser.add_argument("--current-dir", default=None)
    parser.add_argument("--current-bundle", action="append",
                        default=[])
    parser.add_argument("--index", default=None)
    parser.add_argument("--plan", default=None)
    parser.add_argument("--audit-receipt", default=None)
    parser.add_argument("--before-dir", default=None)
    parser.add_argument("--before-bundle", action="append",
                        default=[])
    parser.add_argument("--before-index", default=None)
    parser.add_argument("--audit-index", default=None)
    parser.add_argument("--continuity-receipt", default=None)
    parser.add_argument("--archive-verdict", default=None)
    parser.add_argument("--prior-alert", default=None,
                        help="prior alert decision JSON the "
                             "decision was made with")
    parser.add_argument("--alert-ack", action="append",
                        default=[],
                        help="ack JSON the decision was made "
                             "with (repeatable)")
    parser.add_argument("--delivery-record", action="append",
                        default=[],
                        help="declared delivery record JSON "
                             "(repeatable), hash-bound")
    parser.add_argument("--ack", action="append", default=[],
                        help="post-delivery acknowledgement "
                             "JSON (repeatable), digest-only")
    parser.add_argument("--expected-cadence-seconds", type=_bounded_int,
                        default=None)
    parser.add_argument("--max-gap-seconds", type=_bounded_int,
                        default=None)
    parser.add_argument("--stale-after-seconds", type=_bounded_int,
                        default=None)
    parser.add_argument("--expected-symbol", default=None)
    parser.add_argument("--expected-symbol-digits",
                        type=int, default=None)
    parser.add_argument("--expected-symbol-point",
                        type=float, default=None)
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
    parser.add_argument("--allow-demo-identity-change",
                        action="store_true",
                        help="declare demo/real account "
                             "change (rotation still needs "
                             "its dual-signed proof)")
    parser.add_argument("--no-require-index",
                        action="store_true")
    parser.add_argument("--degraded-escalate-after", type=_bounded_int,
                        default=None)
    parser.add_argument("--critical-escalate-after", type=_bounded_int,
                        default=None)
    parser.add_argument("--unknown-escalate-after", type=_bounded_int,
                        default=None)
    parser.add_argument("--score-drop-escalate-bps", type=_bounded_int,
                        default=None)
    parser.add_argument("--renotify-after-seconds", type=_bounded_int,
                        default=None)
    parser.add_argument("--max-current-receipt-age-seconds",
                        type=_bounded_int, default=None)
    parser.add_argument("--ack-max-seconds", type=_bounded_int,
                        default=None,
                        help="ack bound the decision used")
    parser.add_argument("--ack-can-suppress-page",
                        action="store_true")
    parser.add_argument("--require-history",
                        action="store_true")
    parser.add_argument("--max-delivery-delay-seconds",
                        type=_bounded_int, default=None)
    parser.add_argument("--page-ack-sla-seconds", type=_bounded_int,
                        default=None)
    parser.add_argument("--escalate-ack-sla-seconds",
                        type=_bounded_int, default=None)
    parser.add_argument("--delivery-ack-max-seconds",
                        type=_bounded_int, default=None,
                        help="ack bound this audit applies")
    parser.add_argument("--require-ack-for-escalate",
                        action="store_true")
    parser.add_argument("--allow-accepted-as-delivered",
                        action="store_true")
    parser.add_argument("--identity-key-env",
                        default="GS_TERMINAL_IDENTITY_KEY")
    parser.add_argument("--prev-identity-key-env",
                        default="GS_TERMINAL_PREV_IDENTITY_KEY",
                        help="env var holding retired identity "
                             "key (verify-old only)")
    parser.add_argument("--rebind-proof", action="append",
                        default=[], metavar="PATH",
                        help="dual-signed key rebind proof JSON "
                             "(repeatable)")
    parser.add_argument("--expected-index-hash", default=None,
                        help="externally recorded current "
                             "index_hash (declared match)")
    parser.add_argument("--index-anchor", default=None,
                        metavar="PATH",
                        help="anchor record JSON from "
                             "external keeping")
    parser.add_argument("--prev-index-anchor", default=None,
                        metavar="PATH",
                        help="previous current-role anchor "
                             "record JSON (chain link)")
    parser.add_argument("--expected-before-index-hash",
                        default=None,
                        help="externally recorded before "
                             "index_hash (declared, weaker "
                             "than a /2 anchor record)")
    parser.add_argument("--before-index-anchor", default=None,
                        metavar="PATH",
                        help="before-role /2 anchor record JSON")
    parser.add_argument("--prev-before-index-anchor",
                        default=None, metavar="PATH",
                        help="previous before-role anchor JSON")
    parser.add_argument("--expected-audit-index-hash",
                        default=None,
                        help="externally recorded audit "
                             "index_hash (declared hash only)")
    parser.add_argument("--audit-index-anchor", default=None,
                        metavar="PATH",
                        help="audit-role /2 anchor record JSON")
    parser.add_argument("--prev-audit-index-anchor",
                        default=None, metavar="PATH",
                        help="previous audit-role anchor JSON")
    parser.add_argument("--expected-retention-index-hash",
                        default=None,
                        help="externally recorded retention "
                             "index_hash (declared hash only)")
    parser.add_argument("--retention-index-anchor",
                        default=None, metavar="PATH",
                        help="retention-role /2 anchor JSON")
    parser.add_argument("--prev-retention-index-anchor",
                        default=None, metavar="PATH",
                        help="previous retention-role anchor JSON")
    parser.add_argument("--index-external-proof",
                        default=None, metavar="PATH",
                        help="current-role external proof JSON "
                             "(RFC 3161 / transparency); "
                             "invalid proof blocks, never "
                             "falls back to declared")
    parser.add_argument("--before-index-external-proof",
                        default=None, metavar="PATH",
                        help="before-role external proof JSON")
    parser.add_argument("--audit-index-external-proof",
                        default=None, metavar="PATH",
                        help="audit-role external proof JSON")
    parser.add_argument("--retention-index-external-proof",
                        default=None, metavar="PATH",
                        help="retention-role external proof JSON")
    parser.add_argument("--external-trust", default=None,
                        metavar="PATH",
                        help="OPERATOR-pinned trust JSON (TSA "
                             "root fingerprint and/or log "
                             "key pin+SPKI); never "
                             "presenter-supplied proof data")
    parser.add_argument("--out", default=None,
                        help="output JSON path (default stdout)")


def _keymap_from_args(args, identity_key):
    """Verify-old key map + rebind proofs from CLI inputs.

    Retired key is env-only, never argv; proofs are JSON
    objects. Raises InputRefused on unreadable proofs or a
    key map that cannot be built (short/colliding keys).
    """
    prev_key = os.environ.get(
        getattr(args, "prev_identity_key_env", "") or "") or None
    if prev_key and not identity_key:
        raise InputRefused(
            "prev_identity_key_without_active_key")
    if prev_key and prev_key == identity_key:
        raise InputRefused(
            "prev_identity_key_equals_active_key")
    identity_keys = None
    if identity_key and prev_key:
        try:
            identity_keys = identity_key_map(
                identity_key, prev_key)
        except ValueError as exc:
            raise InputRefused(str(exc))
    if getattr(args, "rebind_proof", None) \
            and identity_keys is None:
        raise InputRefused(
            "rebind_proof_without_prev_identity_key")
    proofs = []
    for proof_path in getattr(args, "rebind_proof", []) or []:
        proof = _read_optional(proof_path, "rebind_proof")
        if proof is None:
            raise InputRefused(
                f"rebind_proof_not_object:{proof_path}")
        proofs.append(proof)
    return identity_keys, proofs or None


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _tokens(argv):
    # Exact argv snapshot (hostile26): argv=123 crashed
    # list(), str char-split dispatched, dict/generator
    # keys/items dispatched as tokens.
    if argv is not None and type(argv) not in (list, tuple):
        return None
    tokens = list(sys.argv[1:] if argv is None else argv)
    if any(type(t) is not str for t in tokens):
        return None
    repeatable = {'health-receipt','current-bundle','before-bundle','alert-ack','delivery-record','ack','rebind-proof'}
    seen = set()
    for tok in tokens:
        if tok.startswith("--"):
            flag = tok[2:].split("=", 1)[0]
            if flag in seen and flag not in repeatable:
                return None
            seen.add(flag)
    return tokens


def main(argv=None) -> int:
    tokens = _tokens(argv)
    if tokens is None:
        print("usage: bad_input", file=sys.stderr)
        return 2
    parser = _Parser(
        description=__doc__, allow_abbrev=False)
    subparsers = parser.add_subparsers(dest="mode", required=True, parser_class=_Parser)
    audit_parser = subparsers.add_parser(
        "audit", allow_abbrev=False,
        help="audit declared delivery/ack; never sends")
    _add_common(audit_parser)
    verify_parser = subparsers.add_parser(
        "verify", allow_abbrev=False,
        help="recompute a delivery audit, compare exact")
    _add_common(verify_parser)
    verify_parser.add_argument("--receipt", required=True,
                               help="delivery audit JSON")
    if tokens in (["-h"], ["--help"]) or (
            len(tokens) == 2 and not tokens[0].startswith("-")
            and tokens[1] in ("-h", "--help")):
        parser.parse_args(tokens)
        return 0
    if any(t in ("-h", "--help") for t in tokens):
        print("usage: bad_input", file=sys.stderr)
        return 2
    args = parser.parse_args(tokens)
    if getattr(args, "identity_key_env", "GS_TERMINAL_IDENTITY_KEY") != "GS_TERMINAL_IDENTITY_KEY":
        print("usage: identity_key_env_not_allowed", file=sys.stderr)
        return 2
    if getattr(args, "prev_identity_key_env",
               "GS_TERMINAL_PREV_IDENTITY_KEY") \
            != "GS_TERMINAL_PREV_IDENTITY_KEY":
        print("usage: prev_identity_key_env_not_allowed",
              file=sys.stderr)
        return 2
    try:
        _refuse_out_over_input(args)
    except InputRefused as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2
    excluded = {Path(p).resolve() for p in (
        args.index, args.index_anchor,
        args.prev_index_anchor, args.before_index_anchor,
        args.prev_before_index_anchor,
        args.audit_index_anchor, args.prev_audit_index_anchor,
        args.retention_index_anchor,
        args.prev_retention_index_anchor,
        args.index_external_proof, args.before_index_external_proof,
        args.audit_index_external_proof, args.retention_index_external_proof,
        args.external_trust, args.plan,
        args.audit_receipt,
        args.before_index, args.audit_index,
        args.continuity_receipt, args.archive_verdict, args.out,
        args.prior_alert, args.out, args.alert_receipt,
        getattr(args, "receipt", None),
        *args.health_receipt, *args.ack, *args.alert_ack,
        *args.delivery_record,
        *args.rebind_proof) if p}
    try:
        current, current_labels = _load_bundles(args.current_bundle,
                                args.current_dir, excluded,
                                "current")
        before = None
        before_labels = None
        if args.before_dir or args.before_bundle:
            before, before_labels = _load_bundles(args.before_bundle,
                                   args.before_dir, excluded,
                                   "before")
        health_receipts = [
            _read_optional(p, "health_receipt")
            for p in args.health_receipt]
        acknowledgements = [
            _read_optional(p, "ack") for p in args.ack]
        alert_acks = [
            _read_optional(p, "alert_ack")
            for p in args.alert_ack]
        delivery_records = [
            _read_optional(p, "delivery_record")
            for p in args.delivery_record]
        alert_receipt = _read_optional(
            args.alert_receipt, "alert_receipt")
        common = dict(
            index=_read_optional(args.index, "index"),
            retention_plan=_read_optional(args.plan, "plan"),
            retention_audit=_read_optional(
                args.audit_receipt, "audit_receipt"),
            before_bundles=before,
            before_index=_read_optional(
                args.before_index, "before_index"),
            audit_index=_read_optional(
                args.audit_index, "audit_index"),
            continuity_receipt=_read_optional(
                args.continuity_receipt, "continuity_receipt"),
            archive_verdict=_read_optional(
                args.archive_verdict, "archive_verdict"),
            prior_alert=_read_optional(
                args.prior_alert, "prior_alert"),
            alert_acknowledgements=alert_acks or None,
            policy=_delivery_policy_from_args(args),
            alert_policy=_alert_policy_from_args(args),
            health_policy=_health_policy_from_args(args),
            identity_key=os.environ.get(
                args.identity_key_env) or None,
            bundle_paths=current_labels,
            before_bundle_paths=before_labels,
            expected_index_hash=args.expected_index_hash,
            index_anchor=_read_optional(
                args.index_anchor, "index_anchor"),
            prev_index_anchor=_read_optional(
                args.prev_index_anchor, "prev_index_anchor"),
            expected_before_index_hash=
            args.expected_before_index_hash,
            before_index_anchor=_read_optional(
                args.before_index_anchor,
                "before_index_anchor"),
            prev_before_index_anchor=_read_optional(
                args.prev_before_index_anchor,
                "prev_before_index_anchor"),
            expected_audit_index_hash=
            args.expected_audit_index_hash,
            audit_index_anchor=_read_optional(
                args.audit_index_anchor, "audit_index_anchor"),
            prev_audit_index_anchor=_read_optional(
                args.prev_audit_index_anchor,
                "prev_audit_index_anchor"),
            expected_retention_index_hash=
            args.expected_retention_index_hash,
            retention_index_anchor=_read_optional(
                args.retention_index_anchor,
                "retention_index_anchor"),
            prev_retention_index_anchor=_read_optional(
                args.prev_retention_index_anchor,
                "prev_retention_index_anchor"),
        index_external_proof=_read_optional(
                args.index_external_proof,
                "index_external_proof"),
            before_index_external_proof=_read_optional(
                args.before_index_external_proof,
                "before_index_external_proof"),
            audit_index_external_proof=_read_optional(
                args.audit_index_external_proof,
                "audit_index_external_proof"),
            retention_index_external_proof=_read_optional(
                args.retention_index_external_proof,
                "retention_index_external_proof"),
            external_trust=_read_optional(
                args.external_trust, "external_trust"))
        (common["identity_keys"],
         common["rebind_proofs"]) = _keymap_from_args(
            args, common["identity_key"])
        receipt = None
        if args.mode == "verify":
            receipt = _read_optional(args.receipt, "receipt")
    except InputRefused as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2
    try:
        if args.mode == "audit":
            result = audit_health_alert_delivery(
                alert_receipt, health_receipts, current,
                delivery_records, acknowledgements or None,
                **common)
        else:
            result = verify_health_alert_delivery(
                receipt, alert_receipt, health_receipts,
                current, delivery_records,
                acknowledgements or None, **common)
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
    state = result.get("delivery_state") or \
        result["delivery"]["state"]
    print(f"status={result['status']} ok={result['ok']} "
          f"delivery_state={state} "
          f"action={result.get('action') or result['alert']['action']} "
          f"sent={result['sent']} "
          f"external_send={result['external_send']} "
          f"findings={result['findings']}", file=sys.stderr)
    return 0 if result["ok"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
