#!/usr/bin/env python3
"""Mint/verify an external anchor record for an archive index.

    python scripts/terminal_index_anchor.py mint \
        --index archive-index.json --role current \
        --anchor-source git --out index-anchor.json
    # record index-anchor.json somewhere the archive
    # writer cannot rewrite, then later:
    python scripts/terminal_index_anchor.py verify \
        --index archive-index.json --role current \
        --anchor index-anchor.json
    # chained successor: mint --prev-anchor <previous>
    # and verify --prev-anchor <previous>; whole kept
    # sequence: chain --role current --anchor a1 --anchor a2

Mint always emits the /3 record binding role +
prev_anchor_hash + the retention context its role
allows (--role is required: no default role to
confuse). Role matrix: current/before bind neither
hash; audit binds the plan (mint --retention-plan
<plan.json>, after the plan, before the audit);
retention binds plan + audit + discontinuity (mint
--retention-plan <plan.json> --retention-audit
<audit.json> --before-index <before-index.json>,
after the audit receipt exists -- present it to
continuity, never back into the audit). Bound values
are derived from the documents, never typed hashes.
Verify scope exact (before/audit/retention) or
exact|prefix (current grown append-only); verify with
the same document flags to judge the binding, without
them the binding is declared-but-unjudged and named
owed. A bound prev link without the predecessor
record presented blocks by name. Exit 0 = minted /
declared match, 3 = no declared match, 2 = usage.
Declared match alone is never proven external
keeping: anchored stays false without a verifiable
external proof (verify --external-proof with
operator-pinned --external-trust; imprint mode prints
the digest to timestamp/log). live_allowed stays
false, capture authenticity unproven.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import stat
import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.execution.terminal_external_proof import (  # noqa: E402
    anchor_imprint)
from goldenswing.execution.terminal_snapshot_archive import (  # noqa: E402
    ANCHOR_ROLES, ANCHOR_SOURCES, build_index_anchor,
    retention_discontinuity_descriptor,
    verify_anchor_chain, verify_index_anchor)

MAX_INPUT_BYTES = 5_000_000


class InputRefused(Exception):
    pass


def _is_link(path):
    try:
        info = os.lstat(path)
    except OSError:
        return Path(path).is_symlink()
    if stat.S_ISLNK(info.st_mode):
        return True
    return bool(getattr(info, "st_file_attributes", 0) & 0x400)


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
    path = Path(path)
    try:
        before = os.lstat(path)
    except OSError as exc:
        raise InputRefused(
            f"cannot_open:{path}:{type(exc).__name__}") from exc
    if _is_link(path):
        raise InputRefused(f"symlink_refused:{path}")
    if not stat.S_ISREG(before.st_mode):
        raise InputRefused(f"not_regular_file:{path}")
    if before.st_size > MAX_INPUT_BYTES:
        raise InputRefused(f"input_too_large:{path}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) \
        | getattr(os, "O_NONBLOCK", 0) \
        | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise InputRefused(
            f"cannot_open:{path}:{type(exc).__name__}") from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) \
                or (info.st_dev, info.st_ino) != (
                    before.st_dev, before.st_ino):
            raise InputRefused(
                f"input_changed_during_open:{path}")
        chunks, remaining = [], MAX_INPUT_BYTES + 1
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

    def finite_float(text):
        value = float(text)
        if not math.isfinite(value):
            raise InputRefused(f"nonfinite_json_number:{path}")
        return value

    def bounded_int(text):
        if len(text.lstrip("-")) > 30:
            raise InputRefused(
                f"integer_too_large:{path}")
        return int(text)

    try:
        return _no_lone_surrogates(json.loads(
            raw.decode("utf-8"), object_pairs_hook=no_duplicates,
            parse_constant=lambda name: (_ for _ in ()).throw(
                InputRefused(
                    f"nonfinite_json_constant:{path}:{name}")),
            parse_float=finite_float,
            parse_int=bounded_int))
    except InputRefused:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError,
            RecursionError, ValueError, MemoryError) as exc:
        raise InputRefused(
            f"malformed_json:{path}:{type(exc).__name__}") from exc


def _write_atomic(path, payload):
    path = Path(path)
    parent = path.parent if str(path.parent) else Path(".")
    if _is_link(parent) or not parent.is_dir():
        raise InputRefused(f"out_parent_invalid:{parent}")
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=str(parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o600)
        try:
            # Link, never replace: a proof is never
            # overwritten, and a link failure refuses
            # instead of reopening a clobber race.
            os.link(tmp, path)
        except FileExistsError as exc:
            raise InputRefused(
                f"out_already_exists:{path}") from exc
        except OSError as exc:
            raise InputRefused(
                f"out_link_failed:{path}:"
                f"{type(exc).__name__}") from exc
    except InputRefused:
        raise
    except OSError as exc:
        raise InputRefused(
            f"out_unwritable:{path}:{type(exc).__name__}") from exc
    finally:
        if tmp is not None:
            try:
                tmp.unlink()
            except OSError:
                pass



class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _tokens(argv):
    if argv is not None and type(argv) not in (list, tuple):
        return None
    tokens = list(sys.argv[1:] if argv is None else argv)
    if any(type(t) is not str for t in tokens):
        return None
    repeatable = {'anchor'} if tokens[:1] == ['chain'] else set()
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
    sub = parser.add_subparsers(dest="mode", required=True, parser_class=_Parser)
    mint = sub.add_parser("mint", allow_abbrev=False)
    mint.add_argument("--index", required=True)
    mint.add_argument("--role", required=True,
                      choices=sorted(ANCHOR_ROLES),
                      help="which index slot this anchors")
    mint.add_argument("--prev-anchor", default=None,
                      metavar="PATH",
                      help="previous same-role anchor record "
                           "JSON to chain from")
    mint.add_argument("--anchor-source",
                      default="operator_record",
                      choices=sorted(ANCHOR_SOURCES))
    mint.add_argument("--anchored-at", default=None,
                      help="ISO tz-aware instant the external "
                           "recording happened (default now)")
    mint.add_argument("--out", default=None,
                      help="anchor JSON; must not exist or "
                           "resolve to the index")
    for _parser in (mint,):
        _parser.add_argument(
            "--retention-plan", default=None, metavar="PATH",
            help="retention plan JSON whose plan_hash an "
                 "audit/retention anchor binds (derived, "
                 "never typed)")
        _parser.add_argument(
            "--retention-audit", default=None, metavar="PATH",
            help="retention audit receipt JSON whose "
                 "audit_hash a retention anchor binds")
        _parser.add_argument(
            "--before-index", default=None, metavar="PATH",
            help="pre-prune index JSON the discontinuity "
                 "descriptor is recomputed from")
    verify = sub.add_parser("verify", allow_abbrev=False)
    verify.add_argument("--index", required=True)
    verify.add_argument("--role", required=True,
                        choices=sorted(ANCHOR_ROLES))
    verify.add_argument("--anchor", required=True)
    verify.add_argument("--prev-anchor", default=None,
                        metavar="PATH",
                        help="predecessor anchor record JSON "
                             "(required when the anchor "
                             "binds a prev link)")
    verify.add_argument("--expected-index-hash", default=None,
                        help="externally recorded index_hash; "
                             "must agree with the anchor")
    verify.add_argument(
        "--retention-plan", default=None, metavar="PATH",
        help="retention plan JSON to judge the bound "
             "plan_hash against")
    verify.add_argument(
        "--retention-audit", default=None, metavar="PATH",
        help="retention audit receipt JSON to judge the "
             "bound audit_hash against")
    verify.add_argument(
        "--before-index", default=None, metavar="PATH",
        help="pre-prune index JSON to recompute the "
             "discontinuity descriptor from")
    verify.add_argument(
        "--external-proof", default=None, metavar="PATH",
        help="external proof JSON (RFC 3161 token or "
             "transparency inclusion+STH); invalid proof "
             "blocks, never falls back to declared")
    verify.add_argument(
        "--external-trust", default=None, metavar="PATH",
        help="OPERATOR-pinned trust JSON (TSA root "
             "fingerprint and/or log key pin+SPKI); "
             "never presenter-supplied proof data")
    imprint = sub.add_parser("imprint", allow_abbrev=False)
    imprint.add_argument("--anchor", required=True,
                         metavar="PATH",
                         help="anchor record JSON; prints "
                              "the SHA-256 imprint to "
                              "submit to a TSA / log")
    chain = sub.add_parser("chain", allow_abbrev=False)
    chain.add_argument("--role", required=True,
                       choices=sorted(ANCHOR_ROLES))
    chain.add_argument("--anchor", action="append",
                       required=True, metavar="PATH",
                       help="anchor record JSON in kept "
                            "order (repeatable)")
    if tokens in (["-h"], ["--help"]) or (
            len(tokens) == 2 and not tokens[0].startswith("-")
            and tokens[1] in ("-h", "--help")):
        parser.parse_args(tokens)
        return 0
    if any(t in ("-h", "--help") for t in tokens):
        print("usage: bad_input", file=sys.stderr)
        return 2
    args = parser.parse_args(tokens)
    try:
        if args.mode == "chain":
            anchors = []
            for path in args.anchor:
                record = _read_json(path)
                if not isinstance(record, dict):
                    raise InputRefused(
                        f"anchor_not_object:{path}")
                anchors.append(record)
            verdict = verify_anchor_chain(
                anchors, role=args.role)
            print(json.dumps(verdict, indent=2,
                             sort_keys=True))
            print(f"chain_declared_match="
                  f"{verdict['declared_match']} "
                  f"anchored={verdict['anchored']} "
                  f"length={verdict['chain_length']} "
                  f"findings={verdict['findings']} "
                  "external_chain_head_owed",
                  file=sys.stderr)
            return 0 if verdict["declared_match"] else 3
        if args.mode == "imprint":
            anchor = _read_json(args.anchor)
            if not isinstance(anchor, dict):
                raise InputRefused("anchor_not_object")
            print(anchor_imprint(anchor.get("anchor_hash")))
            print("submit_imprint_to_tsa_or_log_owed",
                  file=sys.stderr)
            return 0
        index = _read_json(args.index)
        if not isinstance(index, dict):
            raise InputRefused("index_not_object")
        if args.mode == "mint":
            anchored_at = None
            if args.anchored_at:
                anchored_at = datetime.fromisoformat(
                    args.anchored_at.replace("Z", "+00:00"))
                if anchored_at.tzinfo is None:
                    raise InputRefused(
                        "anchored_at_must_be_tz_aware")
            prev_anchor = None
            if args.prev_anchor:
                prev_anchor = _read_json(args.prev_anchor)
                if not isinstance(prev_anchor, dict):
                    raise InputRefused(
                        "prev_anchor_not_object:"
                        f"{args.prev_anchor}")
            documents = {}
            for flag, label in (
                    (args.retention_plan, "retention_plan"),
                    (args.retention_audit, "retention_audit"),
                    (args.before_index, "before_index")):
                if flag:
                    document = _read_json(flag)
                    if not isinstance(document, dict):
                        raise InputRefused(
                            f"{label}_not_object:{flag}")
                    documents[label] = document
            anchor = build_index_anchor(
                index, anchored_at=anchored_at,
                anchor_source=args.anchor_source,
                role=args.role, prev_anchor=prev_anchor,
                schema_v3=True,
                retention_plan=documents.get(
                    "retention_plan"),
                retention_audit=documents.get(
                    "retention_audit"),
                before_index=documents.get("before_index"))
            if args.out:
                inputs = {Path(args.index).resolve()}
                for flag in (args.prev_anchor,
                             args.retention_plan,
                             args.retention_audit,
                             args.before_index):
                    if flag:
                        inputs.add(Path(flag).resolve())
                if Path(args.out).resolve() in inputs:
                    raise InputRefused("out_resolves_to_input")
                _write_atomic(args.out, anchor)
            else:
                print(json.dumps(anchor, indent=2,
                                 sort_keys=True))
            print(f"anchor role={anchor['role']} "
                  f"index_hash={anchor['index_hash']} "
                  f"head={anchor['head_entry_hash']} "
                  f"entries={anchor['entry_count']} "
                  f"prev_anchor_hash="
                  f"{anchor['prev_anchor_hash']} "
                  f"retention_plan_hash="
                  f"{anchor['retention_plan_hash']} "
                  f"retention_audit_hash="
                  f"{anchor['retention_audit_hash']} "
                  f"source={anchor['anchor_source']} "
                  "record_externally_owed", file=sys.stderr)
            return 0
        anchor = _read_json(args.anchor)
        if args.expected_index_hash is not None and (
                not isinstance(anchor, dict)
                or anchor.get("index_hash")
                != args.expected_index_hash):
            print("blocked: index_anchor_disagreement",
                  file=sys.stderr)
            return 3
        prev_anchor = None
        if args.prev_anchor:
            prev_anchor = _read_json(args.prev_anchor)
            if not isinstance(prev_anchor, dict):
                raise InputRefused(
                    f"prev_anchor_not_object:{args.prev_anchor}")
        # Expected binding derived from presented
        # documents, never typed hashes.
        expected_plan_hash = None
        expected_audit_hash = None
        expected_discontinuity = None
        discontinuity_owed = False
        plan_document = audit_document = None
        if args.retention_plan:
            plan_document = _read_json(args.retention_plan)
            if not isinstance(plan_document, dict):
                raise InputRefused(
                    "retention_plan_not_object:"
                    f"{args.retention_plan}")
            expected_plan_hash = plan_document.get(
                "plan_hash")
        if args.retention_audit:
            audit_document = _read_json(
                args.retention_audit)
            if not isinstance(audit_document, dict):
                raise InputRefused(
                    "retention_audit_not_object:"
                    f"{args.retention_audit}")
            expected_audit_hash = audit_document.get(
                "audit_hash")
            if expected_plan_hash is None:
                expected_plan_hash = audit_document.get(
                    "plan_hash")
        if args.role == "retention" and (
                audit_document is not None
                or args.before_index):
            if audit_document is None \
                    or not args.before_index:
                discontinuity_owed = True
            else:
                before_document = _read_json(
                    args.before_index)
                if not isinstance(before_document, dict):
                    raise InputRefused(
                        "before_index_not_object:"
                        f"{args.before_index}")
                try:
                    expected_discontinuity = \
                        retention_discontinuity_descriptor(
                            before_document, index,
                            audit_document)
                except ValueError:
                    discontinuity_owed = True
        external_proof = None
        external_trust = None
        if args.external_proof:
            external_proof = _read_json(args.external_proof)
            if not isinstance(external_proof, dict):
                raise InputRefused(
                    "external_proof_not_object:"
                    f"{args.external_proof}")
        if args.external_trust:
            external_trust = _read_json(args.external_trust)
            if not isinstance(external_trust, dict):
                raise InputRefused(
                    "external_trust_not_object:"
                    f"{args.external_trust}")
        verdict = verify_index_anchor(
            index, anchor, role=args.role,
            external_proof=external_proof,
            external_trust=external_trust,
            prev_anchor=prev_anchor,
            expected_retention_plan_hash=
            expected_plan_hash,
            expected_retention_audit_hash=
            expected_audit_hash,
            expected_discontinuity=
            expected_discontinuity,
            discontinuity_recompute_owed=
            discontinuity_owed)
        print(json.dumps(verdict, indent=2, sort_keys=True))
        print(f"declared_match={verdict['declared_match']} "
              f"anchored={verdict['anchored']} "
              f"scope={verdict['scope']} "
              f"binding_status={verdict['binding_status']} "
              f"findings={verdict['findings']}",
              file=sys.stderr)
        return 0 if verdict["declared_match"] else 3
    except InputRefused as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2
    except (ValueError, OverflowError, RecursionError,
            MemoryError) as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
