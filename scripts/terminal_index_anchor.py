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

Mint always emits the /2 record binding role +
prev_anchor_hash (--role is required: no default role
to confuse). Verify scope exact (before/audit/retention)
or exact|prefix (current grown append-only). A bound
prev link without the predecessor record presented
blocks by name. Exit 0 = minted / declared match,
3 = no declared match, 2 = usage. Declared match is
never proven external keeping: anchored stays false,
live_allowed stays false, capture authenticity unproven.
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

from goldenswing.execution.terminal_snapshot_archive import (  # noqa: E402
    ANCHOR_ROLES, ANCHOR_SOURCES, build_index_anchor,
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

    try:
        return json.loads(
            raw.decode("utf-8"), object_pairs_hook=no_duplicates,
            parse_constant=lambda name: (_ for _ in ()).throw(
                InputRefused(
                    f"nonfinite_json_constant:{path}:{name}")),
            parse_float=finite_float)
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



def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="mode", required=True)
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
    chain = sub.add_parser("chain", allow_abbrev=False)
    chain.add_argument("--role", required=True,
                       choices=sorted(ANCHOR_ROLES))
    chain.add_argument("--anchor", action="append",
                       required=True, metavar="PATH",
                       help="anchor record JSON in kept "
                            "order (repeatable)")
    args = parser.parse_args(argv)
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
            anchor = build_index_anchor(
                index, anchored_at=anchored_at,
                anchor_source=args.anchor_source,
                role=args.role, prev_anchor=prev_anchor,
                schema_v2=True)
            if args.out:
                if Path(args.out).resolve() in (
                        Path(args.index).resolve(),
                        Path(args.prev_anchor).resolve()
                        if args.prev_anchor else None):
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
        verdict = verify_index_anchor(
            index, anchor, role=args.role,
            prev_anchor=prev_anchor)
        print(json.dumps(verdict, indent=2, sort_keys=True))
        print(f"declared_match={verdict['declared_match']} "
              f"anchored={verdict['anchored']} "
              f"scope={verdict['scope']} "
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
