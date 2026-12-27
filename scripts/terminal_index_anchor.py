#!/usr/bin/env python3
"""Mint/verify an external anchor record for an archive index.

    python scripts/terminal_index_anchor.py mint \
        --index archive-index.json --anchor-source git \
        --out index-anchor.json
    # record index-anchor.json (or its index_hash) somewhere
    # the archive writer cannot rewrite, then later:
    python scripts/terminal_index_anchor.py verify \
        --index archive-index.json --anchor index-anchor.json

The record binds index_hash/head/entry_count/created_at.
It is unkeyed and proves nothing kept beside the archive;
externality is operator-asserted by recording it externally
and presenting it from there. Verify scope exact|prefix:
a grown append-only index still anchors its prefix.
Exit 0 = minted/anchored, 3 = not anchored, 2 = usage.
live_allowed stays false; capture authenticity unproven.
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
    ANCHOR_SOURCES, build_index_anchor, verify_index_anchor)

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
    verify.add_argument("--anchor", required=True)
    verify.add_argument("--expected-index-hash", default=None,
                        help="externally recorded index_hash; "
                             "must agree with the anchor")
    args = parser.parse_args(argv)
    try:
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
            anchor = build_index_anchor(
                index, anchored_at=anchored_at,
                anchor_source=args.anchor_source)
            if args.out:
                if Path(args.out).resolve() == \
                        Path(args.index).resolve():
                    raise InputRefused("out_resolves_to_input")
                _write_atomic(args.out, anchor)
            else:
                print(json.dumps(anchor, indent=2,
                                 sort_keys=True))
            print(f"anchor index_hash={anchor['index_hash']} "
                  f"head={anchor['head_entry_hash']} "
                  f"entries={anchor['entry_count']} "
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
        verdict = verify_index_anchor(index, anchor)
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
