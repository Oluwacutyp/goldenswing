"""Terminal snapshot runbook + kept-bundle verifier.

Print the host runbook (alone; combining it with verify flags
is refused exit 2):

    python scripts/terminal_snapshot_runbook.py --runbook

Verify a kept bundle (producer outputs, demo first):

    set GS_TERMINAL_IDENTITY_KEY=<same secret as capture>
    python scripts/terminal_snapshot_runbook.py \
        --manifest terminal-manifest-demo.json \
        --receipt terminal-receipt-demo.json \
        --expected-environment demo --require-live

A real-environment live bundle additionally needs the demo
bundle re-verified (--demo-manifest/--demo-receipt, or a combined
--demo-bundle), preceding it within the demo gap window and
bound to the same exact symbol and server/login hashes; a demo
hash alone blocks exit 3, never proof.  ``complete`` is
consistency only -- it does not prove a snapshot was captured.
Rotation day: --rebind-proof <path> (repeatable, at most
16) supplies a dual-signed demo rebind proof binding a
demo bundle captured under the retired generation
(--prev-identity-key-env verify-old) to this real bundle
under the active generation; it also requires
--allow-demo-identity-change (the account-change waiver
is declared separately, never subsumed by the proof).
The verdict scope is named rebind-attested and an
active-generation demo capture stays owed -- archive
current-evidence and live-provenance minting still
require that re-capture. A proof that does not cover
this exact demo/real pair blocks by name.
The identity key is read only from a GS_*_IDENTITY_KEY
environment variable, never argv.  Exit 0 = complete (and live,
if required); exit 3 = blocked/inconsistent; exit 2 = usage /
unreadable input.  Inputs are size-capped regular files opened
O_NONBLOCK + O_NOFOLLOW where the platform supports them
(POSIX); on Windows (no O_NOFOLLOW) a pre-open symlink check
applies and a narrow swap race remains -- keep evidence in a
private directory.  Duplicate JSON keys (never echoed),
NaN/Infinity, deep nesting and huge integers are refused named.
--out refuses to overwrite any input or any existing
non-verdict file, and writes via a unique O_EXCL temp file.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import stat
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.execution.terminal_evidence import (
    identity_key_map)
from goldenswing.execution.terminal_snapshot import (
    validate_build_sha)
from goldenswing.execution.terminal_snapshot_runbook import (
    SCHEMA as VERDICT_SCHEMA, runbook, verify_bundle)

MAX_INPUT_BYTES = 5_000_000
_IDENTITY_ENV_RE = re.compile(r"^GS_[A-Z0-9_]*IDENTITY_KEY$")
_PREV_IDENTITY_ENV_RE = re.compile(
    r"^GS_[A-Z0-9_]*PREV_IDENTITY_KEY$")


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
    # Refuse symlinks by name everywhere; O_NOFOLLOW (POSIX)
    # also closes the check/open race.  O_NONBLOCK keeps a
    # FIFO from hanging the open before the regular-file check.
    try:
        if stat.S_ISLNK(os.lstat(path).st_mode):
            raise InputRefused(f"symlink_input_refused:{path}")
    except FileNotFoundError as exc:
        raise InputRefused(
            f"cannot_open:{path}:FileNotFoundError") from exc
    except OSError as exc:
        raise InputRefused(
            f"cannot_open:{path}:{type(exc).__name__}") from exc
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) \
        | getattr(os, "O_NONBLOCK", 0)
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
                # Never echo the key: it may itself be a secret.
                raise InputRefused(f"duplicate_json_key:{path}")
            obj[key] = value
        return obj

    def no_constants(name):
        raise InputRefused(f"nonfinite_json_constant:{path}")

    def bounded_int(text):
        if len(text.lstrip("-")) > 19:
            raise InputRefused(f"integer_too_large:{path}")
        return int(text)

    def bounded_float(text):
        value = float(text)
        if not math.isfinite(value):
            raise InputRefused(f"nonfinite_json_number:{path}")
        return value

    try:
        return _no_lone_surrogates(json.loads(raw.decode("utf-8"),
                          object_pairs_hook=no_duplicates,
                          parse_constant=no_constants,
                          parse_int=bounded_int,
                          parse_float=bounded_float))
    except InputRefused:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError,
            RecursionError, MemoryError) as exc:
        raise InputRefused(
            f"malformed_json:{path}:{type(exc).__name__}") from exc


def _bundle_from_args(args, prefix=""):
    combined = getattr(args, f"{prefix}bundle")
    manifest_path = getattr(args, f"{prefix}manifest")
    receipt_path = getattr(args, f"{prefix}receipt")
    snapshot_path = getattr(args, f"{prefix}snapshot", None) \
        if not prefix else None
    if combined:
        if manifest_path or receipt_path or snapshot_path:
            raise InputRefused(
                f"--{prefix}bundle cannot combine with separate "
                "manifest/receipt/snapshot inputs")
        bundle = _read_json(combined)
        if not isinstance(bundle, dict):
            raise InputRefused(f"bundle_not_object:{combined}")
        return bundle
    if manifest_path is None and receipt_path is None:
        return None
    if not manifest_path or not receipt_path:
        raise InputRefused(
            f"--{prefix}manifest and --{prefix}receipt are "
            "required together")
    bundle = {"manifest": _read_json(manifest_path),
              "receipt": _read_json(receipt_path)}
    if snapshot_path:
        bundle["snapshot"] = _read_json(snapshot_path)
    return bundle


def _input_paths(args):
    paths = [getattr(args, name) for name in (
        "bundle", "manifest", "receipt", "snapshot",
        "demo_bundle", "demo_manifest", "demo_receipt")
        if getattr(args, name)]
    paths += list(getattr(args, "rebind_proof", None) or [])
    return paths


def _check_out(args):
    """Refuse --out overwriting evidence or non-report files."""
    if not args.out:
        return
    out = Path(args.out)
    try:
        out_resolved = out.resolve()
    except OSError as exc:
        raise InputRefused(
            f"out_unresolvable:{type(exc).__name__}") from exc
    for raw in _input_paths(args):
        candidate = Path(raw)
        try:
            same = candidate.resolve() == out_resolved or (
                out.exists() and candidate.exists()
                and os.path.samefile(candidate, out))
        except OSError:
            same = False
        if same:
            raise InputRefused("out_resolves_to_input")
    if out.is_symlink():
        raise InputRefused("out_is_symlink_refused")
    if out.exists():
        if not out.is_file():
            raise InputRefused("out_exists_not_regular_file")
        try:
            existing = _read_json(str(out))
        except InputRefused:
            raise InputRefused(
                "out_exists_not_verdict_report") from None
        if not isinstance(existing, dict) \
                or existing.get("schema") != VERDICT_SCHEMA:
            raise InputRefused("out_exists_not_verdict_report")
    if not out.parent.exists() or not out.parent.is_dir():
        raise InputRefused("out_parent_missing")


def _write_atomic(path, payload):
    """Unique O_EXCL temp in the destination dir + replace.

    A planted predictable ``<out>.tmp`` symlink is never
    followed; mkstemp creates the temp with O_EXCL.
    """
    path = Path(path)
    try:
        fd, tmp = tempfile.mkstemp(
            dir=str(path.parent), prefix=path.name + ".",
            suffix=".tmp")
    except OSError as exc:
        raise InputRefused(
            f"out_unwritable:{type(exc).__name__}") from exc
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, indent=2,
                                    sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except OSError as exc:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise InputRefused(
            f"out_unwritable:{type(exc).__name__}") from exc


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
    repeatable = {'rebind-proof'}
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
    parser = _Parser(description=__doc__,
                                     allow_abbrev=False)
    parser.add_argument("--runbook", action="store_true",
                        help="print the ordered host runbook")
    parser.add_argument("--bundle", default=None,
                        help="combined manifest+receipt[+snapshot] JSON")
    parser.add_argument("--manifest", default=None)
    parser.add_argument("--receipt", default=None)
    parser.add_argument("--snapshot", default=None,
                        help="private raw snapshot (full recompute)")
    parser.add_argument("--demo-bundle", default=None)
    parser.add_argument("--demo-manifest", default=None)
    parser.add_argument("--demo-receipt", default=None)
    parser.add_argument("--demo-proof-hash", default=None,
                        help="hash only; blocks, never proof")
    parser.add_argument("--expected-environment", default=None,
                        choices=("demo", "contest", "real"))
    parser.add_argument("--require-live", action="store_true")
    parser.add_argument(
        "--expected-build-sha", default=None,
        help="require receipt build stamp to match this exact "
             "head (default: GS_BUILD_SHA env); mismatch/"
             "unconfigured blocks exit 3, garbage usage 2")
    parser.add_argument("--identity-key-env", default=None,
                        help="GS_*_IDENTITY_KEY variable name "
                             "(active generation; a PREV name "
                             "is refused)")
    parser.add_argument("--allow-demo-identity-change",
                        action="store_true",
                        help="declare demo/real server and "
                             "login legitimately differ; "
                             "required with --rebind-proof, "
                             "symbol/chronology still enforced")
    parser.add_argument("--rebind-proof", action="append",
                        default=None, metavar="PATH",
                        help="dual-signed demo rebind proof "
                             "JSON binding the retired-"
                             "generation demo bundle to this "
                             "real bundle (repeatable, max 16; "
                             "requires --prev-identity-key-env "
                             "key and --allow-demo-identity-"
                             "change)")
    parser.add_argument("--prev-identity-key-env", default=None,
                        help="GS_*_PREV_IDENTITY_KEY variable "
                             "name (retired generation, "
                             "verify-old only; default "
                             "GS_TERMINAL_PREV_IDENTITY_KEY)")
    parser.add_argument("--out", default=None,
                        help="verdict JSON path (default stdout)")
    if tokens in (["-h"], ["--help"]):
        parser.parse_args(tokens)
        return 0
    if any(t in ("-h", "--help") for t in tokens):
        print("usage: bad_input", file=sys.stderr)
        return 2
    args = parser.parse_args(tokens)

    if args.runbook:
        combined = [name for name in (
            "bundle", "manifest", "receipt", "snapshot",
            "demo_bundle", "demo_manifest", "demo_receipt",
            "demo_proof_hash", "expected_environment",
            "expected_build_sha",
            "identity_key_env", "prev_identity_key_env",
            "rebind_proof", "allow_demo_identity_change",
            "out") if getattr(args, name)]
        if args.require_live:
            combined.append("require_live")
        if combined:
            print("usage: runbook_combination_refused:"
                  + ",".join(sorted(combined)), file=sys.stderr)
            return 2
        print(json.dumps(runbook(), indent=2, sort_keys=True))
        return 0
    identity_env = args.identity_key_env \
        or "GS_TERMINAL_IDENTITY_KEY"
    prev_env = args.prev_identity_key_env \
        or "GS_TERMINAL_PREV_IDENTITY_KEY"
    if not _IDENTITY_ENV_RE.match(identity_env) \
            or "PREV" in identity_env:
        # A retired-key env name as the active key would
        # verify an all-prev pair as current evidence.
        print("usage: identity_key_env_name_refused",
              file=sys.stderr)
        return 2
    if not _PREV_IDENTITY_ENV_RE.match(prev_env) \
            or prev_env == identity_env:
        print("usage: prev_identity_key_env_name_refused",
              file=sys.stderr)
        return 2
    try:
        expected_build_sha = validate_build_sha(
            args.expected_build_sha
            if args.expected_build_sha is not None
            else os.environ.get("GS_BUILD_SHA") or None,
            "expected_build_sha")
    except ValueError:
        print("usage: bad_input:expected_build_sha",
              file=sys.stderr)
        return 2
    try:
        _check_out(args)
        bundle = _bundle_from_args(args)
        if bundle is None:
            raise InputRefused(
                "no bundle input: --bundle or "
                "--manifest + --receipt required")
        demo_bundle = _bundle_from_args(args, prefix="demo_")
        rebind_proofs = []
        for _proof_path in args.rebind_proof or []:
            _proof = _read_json(_proof_path)
            if not isinstance(_proof, dict):
                raise InputRefused(
                    f"rebind_proof_not_object:{_proof_path}")
            rebind_proofs.append(_proof)
        if len(rebind_proofs) > 16:
            raise InputRefused("rebind_proof_too_many:>16")
    except InputRefused as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2

    identity_key = os.environ.get(identity_env) or None
    prev_key = os.environ.get(prev_env) or None
    if prev_key and not identity_key:
        print("usage: prev_identity_key_without_active_key",
              file=sys.stderr)
        return 2
    if prev_key and prev_key == identity_key:
        print("usage: prev_identity_key_equals_active_key",
              file=sys.stderr)
        return 2
    identity_keys = None
    if identity_key and prev_key:
        try:
            identity_keys = identity_key_map(
                identity_key, prev_key)
        except ValueError as exc:
            print(f"usage: {exc}", file=sys.stderr)
            return 2
    if rebind_proofs and identity_keys is None:
        print("usage: rebind_proof_without_prev_identity_key",
              file=sys.stderr)
        return 2
    if rebind_proofs and demo_bundle is None:
        print("usage: rebind_proof_without_demo_bundle",
              file=sys.stderr)
        return 2
    try:
        verdict = verify_bundle(
            bundle, identity_key=identity_key,
            identity_keys=identity_keys,
            expected_environment=args.expected_environment,
            require_live=args.require_live,
            expected_build_sha=expected_build_sha,
            demo_bundle=demo_bundle,
            demo_proof_hash=args.demo_proof_hash,
            allow_demo_identity_change=
            args.allow_demo_identity_change,
            demo_rebind_proofs=rebind_proofs or None)
    except ValueError as exc:
        print(f"usage: verify_refused:{type(exc).__name__}",
              file=sys.stderr)
        return 2
    try:
        if args.out:
            _write_atomic(args.out, verdict)
        else:
            print(json.dumps(verdict, indent=2, sort_keys=True))
    except InputRefused as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2
    _demo = verdict.get("demo_first") or {}
    print(f"status={verdict['status']} ok={verdict['ok']} "
          f"proof_level={verdict['proof_level']} "
          f"environment={verdict['environment']} "
          f"demo_required={_demo.get('required')} "
          f"demo_satisfied={_demo.get('satisfied')} "
          f"demo_scope={_demo.get('scope')} "
          f"demo_gap_seconds={_demo.get('gap_seconds')} "
          f"demo_max_gap_seconds={_demo.get('max_gap_seconds')} "
          f"demo_bundle_hash={_demo.get('demo_bundle_hash')} "
          f"demo_captured_at={_demo.get('demo_captured_at')} "
          f"demo_key_id={_demo.get('demo_key_id')} "
          f"captured_at={verdict.get('captured_at')} "
          f"terminal_build="
          f"{verdict.get('terminal_build') if type(verdict.get('terminal_build')) is int and 0 < verdict['terminal_build'] <= 999999999 else None} "
          f"demo_identity_binding_version="
          f"{_demo.get('demo_identity_binding_version') if type(_demo.get('demo_identity_binding_version')) is int and _demo['demo_identity_binding_version'] in (0, 1, 2, 3) else None} "
          f"identity_binding_version="
          f"{verdict.get('identity_binding_version') if type(verdict.get('identity_binding_version')) is int and verdict['identity_binding_version'] in (0, 1, 2, 3) else None} "
          f"build_sha={verdict.get('build_sha')} "
          f"demo_identity_change_declared="
          f"{[o.split(':', 1)[1] for o in verdict['owed'] if o.startswith('demo_identity_change_declared:')]} "
          f"findings={verdict['findings']} owed={verdict['owed']}",
          file=sys.stderr)
    return 0 if verdict["ok"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
