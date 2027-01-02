#!/usr/bin/env python3
"""Mint a dual-signed identity-key rebind proof from bundles.

    set GS_TERMINAL_PREV_IDENTITY_KEY=<retired secret>
    set GS_TERMINAL_IDENTITY_KEY=<active secret>
    python scripts/terminal_rebind_proof.py \
        --old-bundle demo-old.json --new-bundle demo-recap.json \
        --rebound-at 2026-12-27T10:00:00+00:00 \
        --out rebind-demo.json

    python scripts/terminal_rebind_proof.py --demo \
        --old-bundle demo-old.json --new-bundle real-new.json \
        --rebound-at ... --out rebind-demo-real.json

Proof fields derive from the exact bundles in hand, never
operator-typed hashes. Keys are read only from the pinned
environment variables (the --*-key-env flags exist for
parity with the other terminal CLIs and refuse any other
name, so roles cannot swap); a key never reaches argv, a
file, or an error message. ``--rebound-at`` is the
operator-declared rotation instant and must fall strictly
between the captures. ``--out`` must not exist and must
not resolve to an input; it is linked into place without
overwriting. Exit 0 = proof minted and self-verified;
exit 2 = usage/refusal, named, nothing written. Minting
attests operator key-holding only: capture authenticity
stays unproven and ``live_allowed`` stays false.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import stat
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.execution.terminal_rebind_proof import (  # noqa: E402
    mint_rebind_proof)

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
    repeatable = set()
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
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--old-bundle", required=True,
                        help="bundle captured under the "
                             "retired generation")
    parser.add_argument("--new-bundle", required=True,
                        help="bundle captured under the "
                             "active generation")
    parser.add_argument("--demo", action="store_true",
                        help="mint the demo(old) -> real(new) "
                             "schema instead of same-environment")
    parser.add_argument("--rebound-at", required=True,
                        help="operator-declared rotation "
                             "instant, ISO tz-aware, strictly "
                             "between the captures")
    parser.add_argument("--identity-key-env",
                        default="GS_TERMINAL_IDENTITY_KEY")
    parser.add_argument("--prev-identity-key-env",
                        default="GS_TERMINAL_PREV_IDENTITY_KEY")
    parser.add_argument("--archive-index", default=None,
                        help="kept archive index JSON; when "
                             "given, old/new must be "
                             "consecutive in it for this "
                             "transition or the mint refuses")
    parser.add_argument("--expected-index-hash", default=None,
                        help="externally anchored index_hash; "
                             "requires --archive-index, makes "
                             "bundle omission detectable")
    parser.add_argument("--out", default=None,
                        help="proof JSON path; must not exist "
                             "or resolve to an input "
                             "(default stdout)")
    if tokens in (["-h"], ["--help"]):
        parser.parse_args(tokens)
        return 0
    if any(t in ("-h", "--help") for t in tokens):
        print("usage: bad_input", file=sys.stderr)
        return 2
    args = parser.parse_args(tokens)
    # Env names pinned: swapping active/prev roles via
    # flags must refuse, never mint reversed generations.
    if args.identity_key_env != "GS_TERMINAL_IDENTITY_KEY":
        print("usage: identity_key_env_not_allowed",
              file=sys.stderr)
        return 2
    if args.prev_identity_key_env \
            != "GS_TERMINAL_PREV_IDENTITY_KEY":
        print("usage: prev_identity_key_env_not_allowed",
              file=sys.stderr)
        return 2
    new_key = os.environ.pop(args.identity_key_env, None) or None
    old_key = os.environ.pop(
        args.prev_identity_key_env, None) or None
    if not old_key or not new_key:
        print("usage: both_identity_keys_required_env_only",
              file=sys.stderr)
        return 2
    if old_key == new_key:
        print("usage: prev_identity_key_equals_active_key",
              file=sys.stderr)
        return 2
    if args.expected_index_hash and not args.archive_index:
        print("usage: expected_index_hash_requires_archive_index",
              file=sys.stderr)
        return 2
    inputs = [args.old_bundle, args.new_bundle]
    if args.archive_index:
        inputs.append(args.archive_index)
    try:
        if args.out:
            out_resolved = Path(args.out).resolve()
            if out_resolved in tuple(
                    Path(i).resolve() for i in inputs):
                raise InputRefused(
                    f"out_resolves_to_input:{args.out}")
            for _input in inputs:
                try:
                    if os.path.lexists(args.out) and \
                            os.path.samefile(args.out, _input):
                        raise InputRefused(
                            f"out_samefile_as_input:{args.out}")
                except OSError:
                    pass
            try:
                if os.path.samefile(args.old_bundle,
                                    args.new_bundle):
                    raise InputRefused(
                        "old_new_bundle_same_file")
            except OSError:
                pass
            if os.path.lexists(args.out):
                raise InputRefused(
                    f"out_already_exists:{args.out}")
        # Distinct inputs even without --out: one file
        # cannot be both sides, and the index cannot be a
        # bundle.
        for i, first in enumerate(inputs):
            for second in inputs[i + 1:]:
                try:
                    if os.path.samefile(first, second):
                        raise InputRefused(
                            "input_files_not_distinct")
                except OSError:
                    pass
        old_bundle = _read_json(args.old_bundle)
        new_bundle = _read_json(args.new_bundle)
        archive_index = _read_json(args.archive_index) \
            if args.archive_index else None
        proof = mint_rebind_proof(
            old_bundle, new_bundle, old_key=old_key,
            new_key=new_key, rebound_at=args.rebound_at,
            demo=args.demo, archive_index=archive_index,
            expected_index_hash=args.expected_index_hash)
        if args.out:
            _write_atomic(args.out, proof)
        else:
            print(json.dumps(proof, indent=2, sort_keys=True))
    except InputRefused as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2
    if args.archive_index:
        scope = "demo+real" if args.demo else "same_env"
        adjacency = (
            f"adjacency_in_supplied_index="
            f"{archive_index['index_hash']} "
            f"head={archive_index['head_entry_hash']} "
            f"scope={scope} "
            f"adjacency_anchor="
            f"{'expected' if args.expected_index_hash else 'unanchored'}"
            + " adjacency_signed_in_proof=true"
            + ("" if args.expected_index_hash
               else " external_index_anchor_owed"))
    else:
        adjacency = "adjacency_not_proven"
    print(f"proof schema={proof['schema']} "
          f"old={proof['old_key_id']} "
          f"new={proof['new_key_id']} "
          f"rebound_at_operator_attested=true "
          f"{adjacency} "
          f"live_allowed=false", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
