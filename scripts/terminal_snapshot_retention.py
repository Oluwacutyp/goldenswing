"""Terminal snapshot archive retention: plan / verify, never delete.

    python scripts/terminal_snapshot_retention.py plan \
        --archive-dir terminal-archive \
        --index terminal-archive/index.json \
        --max-age-seconds 7776000 \
        --keep-minimum-per-environment 2 \
        --legal-hold <bundle_hash> \
        --out terminal-archive/retention-plan.json

    set GS_TERMINAL_IDENTITY_KEY=<same secret as capture>
    python scripts/terminal_snapshot_retention.py verify \
        --archive-dir terminal-archive \
        --index terminal-archive/index.json \
        --plan terminal-archive/retention-plan.json

There is no delete mode and no delete flag: the planner names
protected / keep / prune_candidate bundles, proves the
remaining set still audits complete with demo-first chronology
preserved, and leaves execution to the owner personally,
followed by an index rebuild.  Candidates are actionable only
against an index that agrees exactly with the bundles.  The
identity key is read from the named environment variable,
never argv.  Exit 0 = plan complete / plan verified complete;
exit 3 = blocked/inconsistent; exit 2 = usage/unreadable
input.  Inputs are size-capped, regular-file, no-follow where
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

from goldenswing.execution.terminal_evidence import (
    identity_key_map)
from goldenswing.execution.terminal_snapshot_archive import (
    MAX_ARCHIVE_BUNDLES, MAX_DEMO_AGE_SECONDS)
from goldenswing.execution.terminal_snapshot_retention import (
    SCHEMA, VERIFY_SCHEMA, plan_retention,
    verify_retention_plan)

MAX_INPUT_BYTES = 5_000_000


def _bounded_int(text):
    """argparse int that never echoes an unbounded value."""
    if len(text) > 19:
        raise argparse.ArgumentTypeError("integer too large")
    try:
        return int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(
            "invalid integer") from None
_REPORT_SCHEMAS = {SCHEMA, VERIFY_SCHEMA}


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
    except OSError as exc:
        raise InputRefused(
            f"cannot_read:{path}:{type(exc).__name__}") from exc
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
        # Deeply nested arrays raise RecursionError and an
        # integer past the conversion digit limit raises
        # ValueError; both are unreadable input (exit 2),
        # named, never a traceback.
        raise InputRefused(
            f"malformed_json:{path}:{type(exc).__name__}") from exc


def _load_bundles(args):
    """Load bundles with the labels the archive index binds.

    Archive-dir bundles are walked recursively and labelled by
    archive-relative path (``.json``/``.JSON``), exactly as the
    archive CLI binds them in the index; explicit ``--bundle``
    files inside the archive dir take their relative label,
    others ``external:<basename>``.  A renamed/swapped bundle
    therefore mismatches the index by name instead of planning
    against the wrong file.  Returns ``(bundles, labels)``.
    """
    excluded = {Path(p).resolve() for p in
                (args.index, args.out,
                 getattr(args, "before_index_anchor", None),
                 getattr(args, "prev_before_index_anchor",
                         None),
                 getattr(args, "plan", None)) if p}
    inputs = []  # (path, label)
    skipped = 0
    archive_root = None
    if args.archive_dir:
        directory = Path(args.archive_dir)
        if directory.is_symlink() or not directory.is_dir():
            raise InputRefused(
                f"archive_dir_not_directory:{directory}")
        archive_root = directory.resolve()
        stack = [directory]
        while stack:
            current = stack.pop()
            try:
                children = sorted(current.iterdir(),
                                  key=lambda p: p.name)
            except OSError as exc:
                raise InputRefused(
                    f"archive_dir_unreadable:{current}:"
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
                label = child.relative_to(directory).as_posix()
                inputs.append((child, label))
        inputs.sort(key=lambda item: item[1])
    label_paths = {label: Path(path).resolve()
                   for path, label in inputs}
    for raw in args.bundle:
        path = Path(raw)
        resolved = path.resolve()
        label = None
        if archive_root is not None:
            try:
                label = resolved.relative_to(
                    archive_root).as_posix()
            except ValueError:
                label = None
        if label is None:
            label = f"external:{path.name}"
            if label in label_paths \
                    and label_paths[label] != resolved:
                raise InputRefused(
                    f"duplicate_explicit_bundle_name:{path.name}")
        label_paths[label] = resolved
        inputs.append((path, label))
    if skipped:
        print(f"note: skipped {skipped} non-bundle entries",
              file=sys.stderr)
    if not inputs:
        raise InputRefused(
            "no bundles: --archive-dir or --bundle required")
    if len(inputs) > MAX_ARCHIVE_BUNDLES:
        raise InputRefused(
            f"archive_too_large:{len(inputs)}>{MAX_ARCHIVE_BUNDLES}")
    bundles = []
    for path, _label in inputs:
        bundle = _read_json(path)
        if not isinstance(bundle, dict):
            raise InputRefused(f"bundle_not_object:{path}")
        bundles.append(bundle)
    return bundles, [label for _path, label in inputs]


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


def _refuse_out_over_input(args, inputs, directories):
    """Refuse --out resolving to input / existing non-report.

    Overwriting a prior report of this same tool (same schema
    family) is the one allowed replacement; every other
    existing file is evidence until proven otherwise, and a
    symlinked --out is refused outright.
    """
    if not args.out:
        return
    out = Path(args.out)
    if out.is_symlink():
        raise InputRefused(f"out_is_symlink:{args.out}")
    out_resolved = out.resolve()
    candidates = [(raw, False) for raw in inputs]
    for directory in directories:
        if directory:
            candidates.append((directory, True))
            dir_path = Path(directory)
            if dir_path.is_dir() and not dir_path.is_symlink():
                candidates += [
                    (str(child), True)
                    for child in dir_path.rglob("*")
                    if child.suffix.lower() == ".json"
                    and not child.is_dir()]
    for raw, from_directory in candidates:
        if not raw:
            continue
        candidate = Path(raw)
        same = candidate.resolve() == out_resolved
        if not same and candidate.exists() and out.exists():
            try:
                same = os.path.samefile(candidate, out)
            except OSError:
                same = False
        if same:
            # A prior report of this same tool inside the
            # archive dir is the one allowed replacement
            # (schema-checked below); a bundle/index/plan
            # there is evidence and stays refused.
            if from_directory \
                    and candidate.resolve() == out_resolved \
                    and out.is_file() and not out.is_symlink():
                try:
                    existing = _read_json(out)
                except InputRefused:
                    existing = None
                if isinstance(existing, dict) and existing.get(
                        "schema") in _REPORT_SCHEMAS:
                    continue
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


def _policy_from_args(args, *, required):
    """Build a policy dict, or None to reuse the plan's policy."""
    supplied = any(value is not None for value in (
        args.max_age_seconds, args.keep_minimum_per_environment,
        args.keep_minimum_per_proof_level)) or bool(args.legal_hold)
    if not supplied and not required:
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
    parser.add_argument("--archive-dir", default=None,
                        help="directory of combined bundle JSON")
    parser.add_argument("--bundle", action="append", default=[],
                        help="combined bundle JSON (repeatable)")
    parser.add_argument("--index", default=None,
                        help="archive index JSON to plan against")
    parser.add_argument("--max-age-seconds", type=_bounded_int,
                        default=None)
    parser.add_argument("--keep-minimum-per-environment",
                        type=_bounded_int, default=None)
    parser.add_argument("--keep-minimum-per-proof-level",
                        type=_bounded_int, default=None)
    parser.add_argument("--legal-hold", action="append",
                        default=[], metavar="BUNDLE_HASH",
                        help="bundle hash under legal hold "
                        "(repeatable)")
    parser.add_argument("--max-demo-age-seconds",
                        type=_bounded_int, default=None,
                        help="demo-proof expiry bound before "
                             "the first real capture "
                             "(archive default 7d)")
    parser.add_argument("--allow-demo-identity-change",
                        action="store_true",
                        help="declare the normal demo/real "
                             "account change (symbol + demo "
                             "expiry still enforced)")
    parser.add_argument("--identity-key-env",
                        default="GS_TERMINAL_IDENTITY_KEY",
                        help="env var holding the identity key "
                             "(>= 32 bytes)")
    parser.add_argument("--rebind-proof", action="append",
                        default=[], metavar="PATH",
                        help="dual-signed key rebind proof JSON "
                             "(repeatable)")
    parser.add_argument("--prev-identity-key-env",
                        default="GS_TERMINAL_PREV_IDENTITY_KEY",
                        help="env var holding retired identity "
                             "key (verify-old only)")
    parser.add_argument("--expected-before-index-hash",
                        default=None)
    parser.add_argument("--before-index-anchor", default=None,
                        metavar="PATH",
                        help="before-role /2 anchor record JSON "
                             "for the planning index")
    parser.add_argument("--prev-before-index-anchor",
                        default=None, metavar="PATH")
    parser.add_argument("--out", default=None,
                        help="output JSON path (default stdout)")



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
    repeatable = {'bundle','legal-hold','rebind-proof'}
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
    subparsers = parser.add_subparsers(dest="mode", required=True, parser_class=_Parser)
    plan_parser = subparsers.add_parser("plan", allow_abbrev=False, help="classify bundles; deletes nothing")
    _add_common(plan_parser)
    verify_parser = subparsers.add_parser("verify", allow_abbrev=False, help="recompute a plan and compare exact")
    _add_common(verify_parser)
    verify_parser.add_argument("--plan", required=True,
                               help="retention plan JSON")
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
        _refuse_out_over_input(
            args,
            [args.index, args.before_index_anchor,
             args.prev_before_index_anchor,
             getattr(args, "plan", None)]
            + list(args.bundle or []),
            [args.archive_dir])
        bundles, labels = _load_bundles(args)
        index = _read_json(args.index) if args.index else None
        if index is not None and not isinstance(index, dict):
            raise InputRefused(f"index_not_object:{args.index}")
        def _anchor(path, label):
            value = _read_json(path) if path else None
            if value is not None \
                    and not isinstance(value, dict):
                raise InputRefused(f"{label}_not_object:{path}")
            return value
        before_anchor = _anchor(
            args.before_index_anchor, "before_index_anchor")
        prev_before_anchor = _anchor(
            args.prev_before_index_anchor,
            "prev_before_index_anchor")
        plan = None
        if args.mode == "verify":
            plan = _read_json(args.plan)
            if not isinstance(plan, dict):
                raise InputRefused(f"plan_not_object:{args.plan}")
    except InputRefused as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2

    # Env names pinned: swapping active/prev roles via
    # flags must refuse, never verify all-prev as current.
    if getattr(args, "identity_key_env",
               "GS_TERMINAL_IDENTITY_KEY") \
            != "GS_TERMINAL_IDENTITY_KEY":
        print("usage: identity_key_env_not_allowed",
              file=sys.stderr)
        return 2
    if getattr(args, "prev_identity_key_env",
               "GS_TERMINAL_PREV_IDENTITY_KEY") \
            != "GS_TERMINAL_PREV_IDENTITY_KEY":
        print("usage: prev_identity_key_env_not_allowed",
              file=sys.stderr)
        return 2
    identity_key = os.environ.get(args.identity_key_env) or None
    _prev_key = os.environ.get(
        getattr(args, "prev_identity_key_env", "") or "") or None
    if _prev_key and not identity_key:
        print("usage: prev_identity_key_without_active_key",
              file=sys.stderr)
        return 2
    if _prev_key and _prev_key == identity_key:
        print("usage: prev_identity_key_equals_active_key",
              file=sys.stderr)
        return 2
    identity_keys = None
    if identity_key and _prev_key:
        try:
            identity_keys = identity_key_map(
                identity_key, _prev_key)
        except ValueError as exc:
            print(f"usage: {exc}", file=sys.stderr)
            return 2
    rebind_proofs = []
    for _proof_path in getattr(args, "rebind_proof", []) or []:
        try:
            _proof = _read_json(_proof_path)
        except Exception as exc:
            print(f"usage: rebind_proof_unreadable:{exc}",
                  file=sys.stderr)
            return 2
        if not isinstance(_proof, dict):
            print("usage: rebind_proof_not_object",
                  file=sys.stderr)
            return 2
        rebind_proofs.append(_proof)
    rebind_proofs = rebind_proofs or None
    if rebind_proofs and identity_keys is None:
        print("usage: "
              "rebind_proof_without_prev_identity_key",
              file=sys.stderr)
        return 2
    try:
        if args.mode == "plan":
            result = plan_retention(
                bundles, index=index,
                policy=_policy_from_args(args, required=True),
                identity_key=identity_key,
                identity_keys=identity_keys,
                rebind_proofs=rebind_proofs, bundle_paths=labels,
                max_demo_age_seconds=(
                    args.max_demo_age_seconds
                    if args.max_demo_age_seconds is not None
                    else MAX_DEMO_AGE_SECONDS),
                allow_demo_identity_change=(
                    args.allow_demo_identity_change),
                expected_before_index_hash=
                args.expected_before_index_hash,
                before_index_anchor=before_anchor,
                prev_before_index_anchor=prev_before_anchor)
        else:
            result = verify_retention_plan(
                plan, bundles, index=index,
                policy=_policy_from_args(args, required=False),
                identity_key=identity_key,
                identity_keys=identity_keys,
                rebind_proofs=rebind_proofs, bundle_paths=labels,
                max_demo_age_seconds=(
                    args.max_demo_age_seconds
                    if args.max_demo_age_seconds is not None
                    else MAX_DEMO_AGE_SECONDS),
                allow_demo_identity_change=(
                    args.allow_demo_identity_change),
                expected_before_index_hash=
                args.expected_before_index_hash,
                before_index_anchor=before_anchor,
                prev_before_index_anchor=prev_before_anchor)
    except (ValueError, OverflowError, RecursionError,
            MemoryError) as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2
    try:
        _emit(args, result)
    except InputRefused as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2
    if args.mode == "plan":
        print(f"status={result['status']} ok={result['ok']} "
              f"bundles={result['bundle_count']} "
              f"counts={result['counts']} "
              f"deleted={result['deleted']} "
              f"findings={result['findings']} "
              f"owed={result['owed']}", file=sys.stderr)
    else:
        print(f"status={result['status']} ok={result['ok']} "
              f"plan_status={result['plan_status']} "
              f"deleted={result['deleted']} "
              f"findings={result['findings']}", file=sys.stderr)
    return 0 if result["ok"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
