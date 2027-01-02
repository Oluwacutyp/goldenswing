"""Terminal snapshot bundle archive: build index / audit archive.

Kept bundles are one combined JSON file each
(manifest + receipt, optionally the private snapshot):

    python scripts/terminal_snapshot_archive.py \
        --archive-dir terminal-archive --build-index \
        --out terminal-archive/index.json

    set GS_TERMINAL_IDENTITY_KEY=<same secret as capture>
    python scripts/terminal_snapshot_archive.py \
        --archive-dir terminal-archive \
        --index terminal-archive/index.json --require-index

Completeness is by accounting, never by filename opt-out:
every entry under --archive-dir (recursively) must be a
regular ``.json``/``.JSON`` bundle, the exact ``--index``
file, or the audit/build refuses by name (subdirectory
contents are accounted by relative path; empty directories,
non-JSON files, symlinks, FIFOs and other non-regular files
are ``unaccounted_archive_entry:<relpath>:<kind>``, exit 2).
Index entries bind that relative path (explicit ``--bundle``
files outside the archive are bound and named
``external:<basename>``), so renaming/swapping a kept bundle
after indexing is a named mismatch.

The audit is read-only: it never deletes, rotates, or rewrites
a bundle or the index.  ``--out`` must not already exist and
must not resolve to any input; it is written via a unique
O_EXCL temp file in the destination directory and linked into
place without overwriting, so a planted ``<out>.tmp`` symlink
is never followed.  Audit-only flags (``--require-*``,
``--expected-symbol``, gap/retention bounds) are refused in
``--build-index`` mode instead of ignored.  A rehearsal-only
archive does not exit 0: a complete live demo is required
unless the caller explicitly passes ``--allow-rehearsal-only``.
Demo proof expires (``--max-demo-age-seconds``, default 7d)
and is bound by symbol/server/login HMAC unless
``--allow-demo-identity-change`` declares the demo/real
account change.  The identity key is read from the named
environment variable, never argv.  Exit 0 = archive complete
(index built from complete bundles with live demo, or
explicitly rehearsal-only); exit 3 = blocked/inconsistent;
exit 2 = usage/unreadable input.  Inputs are count-, size- and
total-size-capped before loading, regular-file, no-follow
where supported; where O_NOFOLLOW is unavailable (Windows)
symlink/reparse points are refused by lstat plus opened-file
identity check, which narrows but does not eliminate the
race -- keep the archive directory trusted there.  Duplicate
JSON keys and NaN/Infinity are refused, and secret-shaped
values are never echoed in findings or errors.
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

from goldenswing.execution.terminal_evidence import (
    identity_key_map)
from goldenswing.execution.terminal_snapshot_archive import (
    MAX_ARCHIVE_BUNDLES, MAX_DEMO_AGE_SECONDS, MAX_POLICY_SECONDS,
    audit_archive, build_archive_index)

MAX_INPUT_BYTES = 5_000_000
MAX_TOTAL_INPUT_BYTES = 64_000_000
MAX_ARCHIVE_ENTRIES = 2000


class InputRefused(Exception):
    pass


def _is_link(path):
    try:
        info = os.lstat(path)
    except OSError:
        return Path(path).is_symlink()
    if stat.S_ISLNK(info.st_mode):
        return True
    # Windows reparse point (symlink/junction) without O_NOFOLLOW.
    attrs = getattr(info, "st_file_attributes", 0)
    return bool(attrs & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT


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
    if stat.S_ISLNK(before.st_mode) or _is_link(path):
        raise InputRefused(f"symlink_refused:{path}")
    if not stat.S_ISREG(before.st_mode):
        # FIFO/device/socket: named from lstat, never opened,
        # so a FIFO cannot hang the audit.
        raise InputRefused(f"not_regular_file:{path}")
    if before.st_size > MAX_INPUT_BYTES:
        raise InputRefused(
            f"input_too_large:{path}:{before.st_size}"
            f">{MAX_INPUT_BYTES}")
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
        if not stat.S_ISREG(info.st_mode):
            raise InputRefused(f"not_regular_file:{path}")
        if (info.st_dev, info.st_ino) != (before.st_dev,
                                          before.st_ino):
            raise InputRefused(f"input_changed_during_open:{path}")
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
                # Key name is not echoed: it may be secret-shaped.
                raise InputRefused(f"duplicate_json_key:{path}")
            obj[key] = value
        return obj

    def no_constants(name):
        raise InputRefused(f"nonfinite_json_constant:{path}:{name}")

    def finite_float(text):
        value = float(text)
        if not math.isfinite(value):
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
                          parse_float=finite_float,
                          parse_int=bounded_int))
    except InputRefused:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError,
            RecursionError, ValueError, MemoryError) as exc:
        # Deep nesting / huge integers are named usage errors,
        # never tracebacks.
        raise InputRefused(
            f"malformed_json:{path}:{type(exc).__name__}") from exc


def _collect_inputs(args):
    """Account every archive entry before reading any content.

    Returns (bundle_inputs, accounted) where bundle_inputs is a
    list of (path, label) and accounted counts index/out files
    recognised inside the archive directory.
    """
    inputs = []
    accounted = 0
    index_resolved = Path(args.index).resolve() if args.index \
        else None
    anchor_resolved = Path(args.index_anchor).resolve() \
        if getattr(args, "index_anchor", None) else None
    prev_anchor_resolved = Path(
        args.prev_index_anchor).resolve() \
        if getattr(args, "prev_index_anchor", None) else None
    out_resolved = Path(args.out).resolve() if args.out else None
    archive_root = None
    if args.archive_dir:
        directory = Path(args.archive_dir)
        if _is_link(directory) or not directory.is_dir():
            raise InputRefused(
                f"archive_dir_not_directory:{directory}")
        archive_root = directory.resolve()
        seen_entries = 0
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
            if current != directory and not children:
                rel = current.relative_to(directory).as_posix()
                raise InputRefused(
                    f"unaccounted_archive_entry:{rel}"
                    ":empty_directory")
            for child in children:
                seen_entries += 1
                if seen_entries > MAX_ARCHIVE_ENTRIES:
                    raise InputRefused(
                        f"archive_too_many_entries:"
                        f">{MAX_ARCHIVE_ENTRIES}")
                rel = child.relative_to(directory).as_posix()
                resolved = child.resolve()
                if index_resolved is not None \
                        and resolved == index_resolved:
                    if _is_link(child):
                        raise InputRefused(
                            f"unaccounted_archive_entry:{rel}"
                            ":symlink")
                    accounted += 1
                    continue
                if resolved in (anchor_resolved,
                                prev_anchor_resolved) \
                        and resolved is not None:
                    if _is_link(child):
                        raise InputRefused(
                            f"unaccounted_archive_entry:{rel}"
                            ":symlink")
                    accounted += 1
                    continue
                if out_resolved is not None \
                        and resolved == out_resolved:
                    # Existing --out inside the archive: refused
                    # by _validate_out, never excluded-then-
                    # overwritten.
                    accounted += 1
                    continue
                if _is_link(child):
                    raise InputRefused(
                        f"unaccounted_archive_entry:{rel}:symlink")
                try:
                    info = os.lstat(child)
                except OSError as exc:
                    raise InputRefused(
                        f"unaccounted_archive_entry:{rel}:"
                        f"{type(exc).__name__}") from exc
                if stat.S_ISDIR(info.st_mode):
                    stack.append(child)
                    continue
                if not stat.S_ISREG(info.st_mode):
                    raise InputRefused(
                        f"unaccounted_archive_entry:{rel}"
                        ":not_regular_file")
                if child.suffix.lower() != ".json":
                    raise InputRefused(
                        f"unaccounted_archive_entry:{rel}"
                        ":non_json_file")
                inputs.append((child, rel))
        inputs.sort(key=lambda item: item[1])
    label_paths = {label: Path(path).resolve()
                   for path, label in inputs}
    for raw in args.bundle:
        path = Path(raw)
        resolved = path.resolve()
        if index_resolved is not None \
                and resolved == index_resolved:
            raise InputRefused(f"index_resolves_to_bundle:{path}")
        if resolved in (anchor_resolved,
                        prev_anchor_resolved) \
                and resolved is not None:
            raise InputRefused(
                f"index_anchor_resolves_to_bundle:{path}")
        if archive_root is not None:
            try:
                label = resolved.relative_to(
                    archive_root).as_posix()
            except ValueError:
                label = f"external:{path.name}"
        else:
            label = f"external:{path.name}"
        if label.startswith("external:") \
                and label in label_paths \
                and label_paths[label] != resolved:
            raise InputRefused(
                f"duplicate_explicit_bundle_name:{path.name}")
        label_paths[label] = resolved
        inputs.append((path, label))
    if not inputs:
        raise InputRefused(
            "no bundles: --archive-dir or --bundle required")
    if len(inputs) > MAX_ARCHIVE_BUNDLES:
        raise InputRefused(
            f"archive_too_large:{len(inputs)}"
            f">{MAX_ARCHIVE_BUNDLES}")
    return inputs, accounted


def _validate_out(args, inputs):
    if not args.out:
        return
    out = Path(args.out)
    input_resolved = {Path(p).resolve() for p, _ in inputs}
    if args.index:
        input_resolved.add(Path(args.index).resolve())
    if getattr(args, "index_anchor", None):
        input_resolved.add(Path(args.index_anchor).resolve())
    if getattr(args, "prev_index_anchor", None):
        input_resolved.add(
            Path(args.prev_index_anchor).resolve())
    if args.archive_dir:
        input_resolved.add(Path(args.archive_dir).resolve())
    if out.resolve() in input_resolved:
        raise InputRefused(f"out_resolves_to_input:{out}")
    if args.archive_dir and os.path.lexists(out):
        try:
            out.resolve().relative_to(
                Path(args.archive_dir).resolve())
        except ValueError:
            pass
        else:
            # Any existing file inside the archive is an
            # accounted input entry, never an output target.
            raise InputRefused(f"out_resolves_to_input:{out}")
    if os.path.lexists(out):
        raise InputRefused(f"out_already_exists:{out}")
    parent = out.parent if str(out.parent) else Path(".")
    if _is_link(parent):
        raise InputRefused(f"out_parent_symlink:{parent}")
    if not parent.is_dir():
        raise InputRefused(f"out_parent_not_directory:{parent}")


def _check_total_size(args, inputs):
    """Caps before load: stat everything, read nothing yet."""
    total = 0
    paths = [p for p, _ in inputs]
    if args.index:
        paths.append(Path(args.index))
    if getattr(args, "index_anchor", None):
        paths.append(Path(args.index_anchor))
    if getattr(args, "prev_index_anchor", None):
        paths.append(Path(args.prev_index_anchor))
    for path in paths:
        try:
            info = os.lstat(path)
        except OSError as exc:
            raise InputRefused(
                f"cannot_open:{path}:{type(exc).__name__}") \
                from exc
        if stat.S_ISREG(info.st_mode):
            total += info.st_size
            if total > MAX_TOTAL_INPUT_BYTES:
                raise InputRefused(
                    f"input_total_too_large:{total}"
                    f">{MAX_TOTAL_INPUT_BYTES}")


def _load_bundles(args):
    inputs, accounted = _collect_inputs(args)
    _validate_out(args, inputs)
    _check_total_size(args, inputs)
    bundles = []
    labels = []
    for path, label in inputs:
        bundle = _read_json(path)
        if not isinstance(bundle, dict):
            raise InputRefused(f"bundle_not_object:{path}")
        bundles.append(bundle)
        labels.append(label)
    return bundles, labels, accounted


def _write_atomic(path, payload):
    path = Path(path)
    parent = path.parent if str(path.parent) else Path(".")
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=str(parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            # Link, never replace: fails if --out appeared
            # since validation instead of overwriting it.
            os.link(tmp, path)
        except FileExistsError as exc:
            raise InputRefused(
                f"out_already_exists:{path}") from exc
        except OSError:
            if os.path.lexists(path):
                raise InputRefused(f"out_already_exists:{path}")
            os.replace(tmp, path)
            tmp = None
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


def _emit(args, payload):
    if args.out:
        _write_atomic(args.out, payload)
    else:
        print(json.dumps(payload, indent=2, sort_keys=True))


def _rebuild_refusal(args, old_index, built):
    """Named refusal if rebuilding would silently lose or
    swap indexed evidence, else None (summary on stderr).

    Entries compare by bundle_path: a path in the old index
    missing from the rebuild is a drop (bundle pruned or
    renamed since), the same path with a different
    bundle_hash is a change (bundle swapped since). Both
    refuse unless the operator explicitly allows that
    class; additions are the normal recap case and pass.
    The old index itself is never overwritten -- the new
    index lands at --out and the operator swaps by hand,
    so a refused or interrupted rebuild loses nothing.
    """
    if not isinstance(old_index, dict) \
            or not isinstance(old_index.get("entries"), list):
        return "rebuild_old_index_not_index"
    def by_path(entries):
        result = {}
        for entry in entries:
            if not isinstance(entry, dict) \
                    or not isinstance(
                        entry.get("bundle_path"), str):
                return None
            if entry["bundle_path"] in result:
                return None
            result[entry["bundle_path"]] = entry
        return result
    old_by = by_path(old_index["entries"])
    new_by = by_path(built["entries"])
    if old_by is None or new_by is None:
        return "rebuild_index_entries_malformed"
    dropped = sorted(set(old_by) - set(new_by))
    added = sorted(set(new_by) - set(old_by))
    def _spec(entry):
        if "symbol_digits" not in entry:
            return None
        return (entry.get("symbol_digits"),
                entry.get("symbol_point"))
    changed = sorted(
        path for path in set(old_by) & set(new_by)
        if old_by[path].get("bundle_hash")
        != new_by[path].get("bundle_hash")
        or old_by[path].get("status_at_capture")
        != new_by[path].get("status_at_capture")
        or _spec(old_by[path]) is not None
        and _spec(new_by[path]) is not None
        and _spec(old_by[path]) != _spec(new_by[path]))
    spec_upgraded = sorted(
        path for path in set(old_by) & set(new_by)
        if _spec(old_by[path]) is None
        and _spec(new_by[path]) is not None)
    print(f"rebuild old_entries={len(old_by)} "
          f"new_entries={len(new_by)} added={len(added)} "
          f"dropped={len(dropped)} changed={len(changed)} "
          f"old_head={old_index.get('head_entry_hash')} "
          f"new_head={built['head_entry_hash']} "
          f"symbol_spec_upgraded={len(spec_upgraded)}",
          file=sys.stderr)
    if dropped and not args.allow_entry_drop:
        return ("rebuild_entry_drop_refused:"
                + ",".join(dropped[:8]))
    if changed and not args.allow_entry_change:
        return ("rebuild_entry_change_refused:"
                + ",".join(changed[:8]))
    return None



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
    repeatable = {'bundle','rebind-proof'}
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
    parser.add_argument("--archive-dir", default=None,
                        help="directory of combined bundle JSON")
    parser.add_argument("--bundle", action="append", default=[],
                        help="combined bundle JSON (repeatable); "
                        "outside --archive-dir it is named "
                        "external:<basename>")
    parser.add_argument("--index", default=None,
                        help="archive index JSON to audit against")
    parser.add_argument("--build-index", action="store_true",
                        help="build the hash-chained index instead "
                        "of auditing")
    parser.add_argument("--rebuild-index", action="store_true",
                        help="rebuild the index against the "
                        "existing --index: old entries are "
                        "accounted, dropped/changed entries "
                        "refuse unless explicitly allowed, "
                        "new index goes to --out (never "
                        "overwrites the old index)")
    parser.add_argument("--allow-entry-drop", action="store_true",
                        help="rebuild only: allow entries in "
                        "the old index to disappear (bundle "
                        "pruned since)")
    parser.add_argument("--allow-entry-change",
                        action="store_true",
                        help="rebuild only: allow an entry's "
                        "bundle_hash to change at the same "
                        "bundle_path (bundle swapped since)")
    parser.add_argument("--require-index", action="store_true")
    parser.add_argument("--expected-index-hash", default=None,
                        help="audit only: externally recorded "
                        "index_hash; declared match only "
                        "(externality not proven), mismatch "
                        "blocks in the verdict")
    parser.add_argument("--index-anchor", default=None,
                        metavar="PATH",
                        help="audit only: anchor record JSON "
                        "retrieved from external keeping "
                        "(scripts/terminal_index_anchor.py); "
                        "exact/prefix declared match")
    parser.add_argument("--prev-index-anchor", default=None,
                        metavar="PATH",
                        help="audit only: previous current-role "
                             "anchor record JSON (chain link)")
    parser.add_argument("--external-proof", default=None,
                        metavar="PATH",
                        help="audit only: external proof JSON "
                             "(RFC 3161 / transparency); "
                             "invalid proof blocks, never "
                             "falls back to declared")
    parser.add_argument("--external-trust", default=None,
                        metavar="PATH",
                        help="audit only: OPERATOR-pinned "
                             "trust JSON; never "
                             "presenter-supplied proof data")
    parser.add_argument("--require-live-demo", action="store_true",
                        help="require a complete live demo "
                        "(default unless --allow-rehearsal-only)")
    parser.add_argument("--allow-rehearsal-only",
                        action="store_true",
                        help="explicitly allow a rehearsal-only "
                        "archive to exit 0; live capture still owed")
    parser.add_argument("--require-snapshot-recompute",
                        action="store_true")
    parser.add_argument("--expected-symbol", default=None)
    parser.add_argument("--expected-symbol-digits", type=int,
                        default=None,
                        help="expected quoting-spec digits; "
                             "pair with --expected-symbol-point")
    parser.add_argument("--expected-symbol-point", type=float,
                        default=None,
                        help="expected quoting-spec point; "
                             "pair with --expected-symbol-digits")
    parser.add_argument("--max-gap-seconds", type=int, default=None)
    parser.add_argument("--max-retention-seconds", type=int,
                        default=None)
    parser.add_argument("--max-demo-age-seconds", type=int,
                        default=MAX_DEMO_AGE_SECONDS,
                        help="demo proof expiry before the real "
                        "capture it proves (default 7 days)")
    parser.add_argument("--allow-demo-identity-change",
                        action="store_true",
                        help="declare that demo/real server and "
                        "login legitimately differ; symbol and "
                        "expiry binding still enforced")
    parser.add_argument("--identity-key-env",
                        default="GS_TERMINAL_IDENTITY_KEY")
    parser.add_argument("--rebind-proof", action="append",
                        default=[], metavar="PATH",
                        help="dual-signed key rebind proof JSON "
                             "(repeatable)")
    parser.add_argument("--prev-identity-key-env",
                        default="GS_TERMINAL_PREV_IDENTITY_KEY")
    parser.add_argument("--out", default=None,
                        help="output JSON path; must not exist "
                        "or resolve to an input (default stdout)")
    if tokens in (["-h"], ["--help"]) or (
            len(tokens) == 2 and not tokens[0].startswith("-")
            and tokens[1] in ("-h", "--help")):
        parser.parse_args(tokens)
        return 0
    if any(t in ("-h", "--help") for t in tokens):
        print("usage: bad_input", file=sys.stderr)
        return 2
    args = parser.parse_args(tokens)
    if args.build_index and args.index:
        print("usage: --build-index cannot combine with --index",
              file=sys.stderr)
        return 2
    if args.build_index and args.rebuild_index:
        print("usage: --build-index cannot combine with "
              "--rebuild-index", file=sys.stderr)
        return 2
    if args.rebuild_index and not args.index:
        print("usage: --rebuild-index requires --index "
              "(the existing index to rebuild against)",
              file=sys.stderr)
        return 2
    if args.rebuild_index and not args.out:
        print("usage: --rebuild-index requires --out "
              "(the new index path; the old index is never "
              "overwritten)", file=sys.stderr)
        return 2
    if (args.allow_entry_drop or args.allow_entry_change) \
            and not args.rebuild_index:
        print("usage: --allow-entry-drop/--allow-entry-change "
              "are rebuild-only", file=sys.stderr)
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
    if args.build_index or args.rebuild_index:
        audit_only = [
            name for name, present in (
                ("--require-index", args.require_index),
                ("--expected-index-hash",
                 args.expected_index_hash is not None),
                ("--index-anchor",
                 args.index_anchor is not None),
                ("--prev-index-anchor",
                 args.prev_index_anchor is not None),
                ("--external-proof",
                 args.external_proof is not None),
                ("--external-trust",
                 args.external_trust is not None),
                ("--require-live-demo", args.require_live_demo),
                ("--require-snapshot-recompute",
                 args.require_snapshot_recompute),
                ("--expected-symbol",
                 args.expected_symbol is not None),
                ("--expected-symbol-digits",
                 args.expected_symbol_digits is not None),
                ("--expected-symbol-point",
                 args.expected_symbol_point is not None),
                ("--max-gap-seconds",
                 args.max_gap_seconds is not None),
                ("--max-retention-seconds",
                 args.max_retention_seconds is not None),
            ) if present]
        if audit_only:
            print("usage: audit-only flags refused in "
                  "build/rebuild-index mode: "
                  + ",".join(audit_only),
                  file=sys.stderr)
            return 2
    if (args.expected_index_hash is not None
            or args.index_anchor
            or args.prev_index_anchor
            or args.external_proof
            or args.external_trust) and not args.index \
            and not (args.build_index or args.rebuild_index):
        print("usage: index_anchor_requires_index",
              file=sys.stderr)
        return 2
    if args.require_live_demo and args.allow_rehearsal_only:
        print("usage: --require-live-demo cannot combine with "
              "--allow-rehearsal-only", file=sys.stderr)
        return 2
    for name in ("max_gap_seconds", "max_retention_seconds",
                 "max_demo_age_seconds"):
        value = getattr(args, name)
        if value is not None and value <= 0:
            print(f"usage: --{name.replace('_', '-')} must be "
                  "positive", file=sys.stderr)
            return 2
        if value is not None and value > MAX_POLICY_SECONDS:
            print(f"usage: --{name.replace('_', '-')} "
                  f"exceeds_max_seconds:{MAX_POLICY_SECONDS}",
                  file=sys.stderr)
            return 2
    if not hasattr(os, "O_NOFOLLOW"):
        print("note: O_NOFOLLOW unavailable; symlink defence is "
              "lstat+identity check, keep archive dir trusted",
              file=sys.stderr)
    try:
        bundles, labels, accounted = _load_bundles(args)
        index = _read_json(args.index) if args.index else None
        if index is not None and not isinstance(index, dict):
            raise InputRefused(f"index_not_object:{args.index}")
        index_anchor = _read_json(args.index_anchor) \
            if args.index_anchor else None
        if index_anchor is not None \
                and not isinstance(index_anchor, dict):
            raise InputRefused(
                f"index_anchor_not_object:{args.index_anchor}")
        prev_index_anchor = _read_json(
            args.prev_index_anchor) \
            if args.prev_index_anchor else None
        external_proof = _read_json(args.external_proof) \
            if args.external_proof else None
        if external_proof is not None \
                and not isinstance(external_proof, dict):
            raise InputRefused(
                f"external_proof_not_object:"
                f"{args.external_proof}")
        external_trust = _read_json(args.external_trust) \
            if args.external_trust else None
        if external_trust is not None \
                and not isinstance(external_trust, dict):
            raise InputRefused(
                f"external_trust_not_object:"
                f"{args.external_trust}")
        if prev_index_anchor is not None \
                and not isinstance(prev_index_anchor, dict):
            raise InputRefused(
                "prev_index_anchor_not_object:"
                f"{args.prev_index_anchor}")
    except InputRefused as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2
    external = sum(1 for label in labels
                   if label.startswith("external:"))
    print(f"accounted bundles={len(bundles)} "
          f"archive_non_bundle={accounted} "
          f"external={external}", file=sys.stderr)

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
    if rebind_proofs and identity_keys is None:
        print("usage: rebind_proof_without_prev_identity_key",
              file=sys.stderr)
        return 2
    if args.build_index or args.rebuild_index:
        try:
            built = build_archive_index(
                bundles, identity_key=identity_key,
                identity_keys=identity_keys,
                rebind_proofs=rebind_proofs,
                bundle_paths=labels,
                max_demo_age_seconds=args.max_demo_age_seconds,
                allow_demo_identity_change=
                args.allow_demo_identity_change)
            if args.rebuild_index:
                refusal = _rebuild_refusal(args, index, built)
                if refusal:
                    print(f"usage: {refusal}", file=sys.stderr)
                    return 2
            _emit(args, built)
        except ValueError as exc:
            print(f"usage: {exc}", file=sys.stderr)
            return 2
        except InputRefused as exc:
            print(f"usage: {exc}", file=sys.stderr)
            return 2
        statuses = [e["status_at_capture"] for e in built["entries"]]
        has_live_demo = any(
            e["status_at_capture"] == "complete"
            and e["proof_level"] == "live_terminal"
            and e["environment"] == "demo"
            for e in built["entries"])
        print(f"index entries={built['entry_count']} "
              f"complete={statuses.count('complete')} "
              f"blocked={statuses.count('blocked')} "
              f"inconsistent={statuses.count('inconsistent')} "
              f"live_demo={has_live_demo} "
              f"head={built['head_entry_hash']} "
              f"index_hash={built['index_hash']} "
              f"created_at={built['created_at']}",
              file=sys.stderr)
        if args.out:
            print(f"index_written={args.out} "
                  f"(written even when blocked; exit code "
                  f"names completeness)", file=sys.stderr)
        if not identity_key and not identity_keys and any(
                e.get("login_hmac") or e.get("server_hmac")
                or e.get("key_id") for e in built["entries"]):
            print("blocked: archive_identity_key_required "
                  "(keyless index build never blesses "
                  "identity-bearing bundles)", file=sys.stderr)
            return 3
        if not has_live_demo and not args.allow_rehearsal_only:
            print("blocked: live_demo_required_missing "
                  "(rehearsal-only index; pass "
                  "--allow-rehearsal-only to accept explicitly)",
                  file=sys.stderr)
            return 3
        return 0 if statuses and all(
            s == "complete" for s in statuses) else 3

    try:
        verdict = audit_archive(
            bundles, index=index, identity_key=identity_key,
            identity_keys=identity_keys,
            rebind_proofs=rebind_proofs,
            expected_symbol=args.expected_symbol,
            expected_symbol_digits=args.expected_symbol_digits,
            expected_symbol_point=args.expected_symbol_point,
            max_gap_seconds=args.max_gap_seconds,
            max_retention_seconds=args.max_retention_seconds,
            require_index=args.require_index,
            require_live_demo=not args.allow_rehearsal_only,
            require_snapshot_recompute=args.require_snapshot_recompute,
            bundle_paths=labels,
            max_demo_age_seconds=args.max_demo_age_seconds,
            allow_demo_identity_change=
            args.allow_demo_identity_change,
            expected_index_hash=args.expected_index_hash,
            index_anchor=index_anchor,
            prev_index_anchor=prev_index_anchor,
            external_proof=external_proof,
            external_trust=external_trust)
    except ValueError as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2
    try:
        _emit(args, verdict)
    except InputRefused as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2
    _anchor = verdict.get("index_anchor") or {}
    if args.expected_index_hash is not None \
            or args.index_anchor or args.prev_index_anchor:
        print(f"index_anchor_declared_match="
              f"{_anchor.get('declared_match')} "
              f"scope={_anchor.get('scope')} "
              "externality=declared_not_proven",
              file=sys.stderr)
    print(f"status={verdict['status']} ok={verdict['ok']} "
          f"bundles={verdict['bundle_count']} "
          f"complete_at_capture={verdict['complete_at_capture']} "
          f"expired_at_audit={verdict['expired_at_audit']} "
          f"findings={verdict['findings']} owed={verdict['owed']}",
          file=sys.stderr)
    return 0 if verdict["ok"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
