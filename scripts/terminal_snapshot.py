"""Capture a live terminal snapshot manifest (read-only).

Run on the Windows host where the MT5 terminal is logged in:

    set GS_TERMINAL_IDENTITY_KEY=<long random secret, 32+ bytes>
    python scripts/terminal_snapshot.py --symbol XAUUSD \
        --initialize --server-utc-offset-seconds 7200 \
        --out terminal-manifest.json --require-live

Attach-only: there is deliberately no login/password option; the
owner logs the terminal in by hand.  The identity key is read from
the named environment variable, never argv.  Exit 0 = manifest
written (and, with --require-live, proof_level=live_terminal,
verification ok, and the receipt/manifest pair binding
authenticated under the identity key); exit 3 = blocked / not
live; exit 2 = usage or refused output path.  The raw snapshot
(login/server) is written only with the explicit --snapshot-out
flag, always mode 0600.

``--terminal-path`` pins ``initialize(path=...)``, which
launches/executes that binary: pin only a trusted MT5 terminal
executable.

Output paths are guarded before any terminal contact: each must
be a ``.json`` path, must not alias another output or the pinned
terminal executable, must not be a symlink / hardlink / directory
/ non-regular file or sit under a symlinked directory, and an
existing file is overwritten only when it already holds the same
kind of JSON artifact (manifest / receipt / snapshot).  Writes go
through unique O_EXCL temp files in the destination directory
(never a predictable ``.tmp`` name a planted symlink can redirect)
with fsync + rename; all outputs are staged before any rename.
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
    SCHEMA as _MANIFEST_SCHEMA)
from goldenswing.execution.terminal_snapshot import (
    MAX_OFFSET_SECONDS, produce_manifest, verify_pair)
_RECEIPT_SCHEMA = "goldenswing-terminal-snapshot-producer/1"
_MAX_EXISTING_BYTES = 16 * 1024 * 1024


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


def _strict_loads(text):
    """JSON refusing duplicate keys / non-finite numbers.

    Duplicate keys read last-wins: a snapshot stating
    environment demo then live (or a gate verdict fail
    then pass) was silently the second value, and NaN /
    Infinity limits parsed as numbers.  Ambiguous or
    non-finite input is malformed, named generically.
    """
    def _no_dupes(pairs):
        doc = {}
        for key, value in pairs:
            if key in doc:
                raise ValueError("duplicate JSON key")
            doc[key] = value
        return doc

    def _no_constant(_name):
        raise ValueError("non-finite JSON constant")

    def _bounded_float(token):
        # 1e999 mints inf without spelling Infinity.
        value = float(token)
        if value - value != 0:
            raise ValueError("non-finite JSON number")
        return value

    def _bounded_int(token):
        if len(token.lstrip("-")) > 30:
            raise ValueError("JSON integer out of range")
        return int(token)

    return _no_lone_surrogates(json.loads(text, object_pairs_hook=_no_dupes,
                      parse_constant=_no_constant,
                      parse_float=_bounded_float,
                      parse_int=_bounded_int))


def _existing_kind(path: Path):
    """Artifact kind of an existing JSON file, or None."""
    fd = os.open(path, os.O_RDONLY
                 | getattr(os, "O_NOFOLLOW", 0)
                 | getattr(os, "O_NONBLOCK", 0))
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1 \
                or info.st_size > _MAX_EXISTING_BYTES:
            return None
        chunks = []
        with os.fdopen(os.dup(fd), "rb") as handle:
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                chunks.append(chunk)
    finally:
        os.close(fd)
    try:
        payload = _strict_loads(b"".join(chunks).decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("schema") == _MANIFEST_SCHEMA:
        return "manifest"
    if payload.get("schema") == _RECEIPT_SCHEMA:
        return "receipt"
    if payload.get("source") in ("live_terminal", "fake_terminal") \
            and "positions" in payload and "orders" in payload:
        return "snapshot"
    return None


def _validate_out(path: Path, kind: str) -> Path:
    """Refuse an output path that could destroy non-artifact data."""
    if path.suffix.lower() != ".json" or ".git" in path.parts:
        raise ValueError(
            f"--{kind}-out must be a .json artifact path: {path}")
    if path.is_symlink() or path.is_dir():
        raise ValueError(f"output is a symlink/directory: {path}")
    for ancestor in path.absolute().parents:
        if ancestor.is_symlink():
            raise ValueError(
                f"output under a symlinked directory: {path}")
    if path.exists():
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
            raise ValueError(
                f"output is not a single-link regular file: {path}")
        if _existing_kind(path) != kind:
            raise ValueError(
                f"refusing to overwrite existing non-{kind} "
                f"file: {path}")
    return path


def _validate_outputs(outputs, terminal_path) -> None:
    """All output guards, before any terminal contact.

    ``outputs`` is a list of (kind, Path, mode).  Aliasing between
    outputs (same resolved path or same file) and aliasing the
    pinned terminal executable are refused by name.
    """
    seen = {}
    for kind, path, _mode in outputs:
        _validate_out(path, kind)
        resolved = path.resolve()
        if resolved in seen:
            raise ValueError(
                f"output paths alias each other: "
                f"{seen[resolved]} and {kind} -> {path}")
        seen[resolved] = kind
        if terminal_path is not None \
                and resolved == Path(terminal_path).resolve():
            raise ValueError(
                f"output aliases the pinned terminal executable: "
                f"{path}")
    paths = [path for _kind, path, _mode in outputs]
    for i, first in enumerate(paths):
        for second in paths[i + 1:]:
            if first.exists() and second.exists() \
                    and os.path.samefile(first, second):
                raise ValueError(
                    f"output paths alias each other: "
                    f"{first} and {second}")


def _write_all_atomic(outputs) -> None:
    """Stage every output to a unique O_EXCL temp, then rename all.

    ``outputs`` is a list of (kind, Path, payload, mode).  A
    planted predictable ``<name>.tmp`` symlink is never followed;
    the raw snapshot lands mode 0600 regardless of umask or the
    mode of any file it replaces.
    """
    staged = []
    try:
        for kind, path, payload, mode in outputs:
            _validate_out(path, kind)  # recheck at write time
            path.parent.mkdir(parents=True, exist_ok=True)
            for ancestor in path.absolute().parents:
                if ancestor.is_symlink():
                    raise ValueError(
                        f"output under a symlinked directory: "
                        f"{path}")
            text = json.dumps(payload, indent=2, sort_keys=True,
                              allow_nan=False) + "\n"
            if kind != "snapshot" and path.exists():
                # Never widen an existing artifact's permissions;
                # the raw snapshot is always forced to 0600.
                mode = stat.S_IMODE(path.lstat().st_mode)
            fd, tmp_name = tempfile.mkstemp(
                dir=str(path.parent), prefix=path.name + ".",
                suffix=".tmp")
            tmp = Path(tmp_name)
            staged.append((tmp, path))
            try:
                os.fchmod(fd, mode)
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(text)
                    handle.flush()
                    os.fsync(handle.fileno())
            except BaseException:
                tmp.unlink(missing_ok=True)
                staged.pop()
                raise
        for tmp, path in staged:
            os.replace(tmp, path)
    except BaseException:
        for tmp, _path in staged:
            tmp.unlink(missing_ok=True)
        raise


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
    parser = _Parser(description=__doc__,
                                     allow_abbrev=False)
    parser.add_argument("--symbol", required=True)
    parser.add_argument("--initialize", action="store_true",
                        help="attach to the logged-in terminal")
    parser.add_argument(
        "--terminal-path", default=None,
        help="pin initialize(path=...) to this exe; WARNING: "
             "this launches/executes that binary, pin only a "
             "trusted MT5 terminal executable")
    parser.add_argument("--select-symbol", action="store_true",
                        help="allow symbol_select if symbol missing")
    parser.add_argument("--server-utc-offset-seconds", type=int,
                        default=0)
    parser.add_argument("--identity-key-env",
                        default="GS_TERMINAL_IDENTITY_KEY")
    parser.add_argument("--out", default=None,
                        help="manifest JSON path (default stdout)")
    parser.add_argument("--receipt-out", default=None)
    parser.add_argument("--snapshot-out", default=None,
                        help="explicitly also write the raw snapshot "
                             "(mode 0600)")
    parser.add_argument("--require-live", action="store_true")
    parser.add_argument(
        "--build-sha", default=None,
        help="exact head stamped into the receipt "
             "(default: GS_BUILD_SHA env)")
    parser.add_argument(
        "--expected-build-sha", default=None,
        help="require the stamped build sha to match "
             "(default: GS_BUILD_SHA env)")
    if tokens in (["-h"], ["--help"]):
        parser.parse_args(tokens)
        return 0
    if any(t in ("-h", "--help") for t in tokens):
        print("usage: bad_input", file=sys.stderr)
        return 2
    args = parser.parse_args(tokens)

    # Usage + output guards first: a refused path or bad argument
    # must never launch/execute the pinned terminal binary.
    planned = []
    if args.out:
        planned.append(("manifest", Path(args.out), 0o644))
    if args.receipt_out:
        planned.append(("receipt", Path(args.receipt_out), 0o644))
    if args.snapshot_out:
        planned.append(("snapshot", Path(args.snapshot_out), 0o600))
    try:
        if not args.symbol.strip():
            raise ValueError("symbol must be a non-empty string")
        if abs(args.server_utc_offset_seconds) > MAX_OFFSET_SECONDS:
            raise ValueError(
                "server_utc_offset_seconds must be an int within "
                f"+/-{MAX_OFFSET_SECONDS}")
        if args.terminal_path is not None and (
                not args.terminal_path.strip()
                or not args.terminal_path.strip().lower()
                .endswith(".exe")):
            raise ValueError(
                "terminal_path must pin a trusted MT5 terminal "
                ".exe; initialize(path=...) launches/executes "
                "that binary")
        _validate_outputs(planned, args.terminal_path)
    except (OSError, ValueError) as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2

    identity_key = os.environ.get(args.identity_key_env) or None
    try:
        result = produce_manifest(
            symbol=args.symbol, identity_key=identity_key,
            initialize=args.initialize,
            terminal_path=args.terminal_path,
            select_symbol=args.select_symbol,
            server_utc_offset_seconds=args.server_utc_offset_seconds,
            build_sha=args.build_sha
            or os.environ.get("GS_BUILD_SHA") or None)
    except ValueError as exc:
        print(f"usage: {exc}", file=sys.stderr)
        return 2

    manifest, receipt = result["manifest"], result["receipt"]
    payloads = {"manifest": manifest, "receipt": receipt,
                "snapshot": result["snapshot"]}
    try:
        if planned:
            _write_all_atomic([
                (kind, path, payloads[kind], mode)
                for kind, path, mode in planned])
        if not args.out:
            print(json.dumps(manifest, indent=2, sort_keys=True,
                             allow_nan=False))
    except (OSError, ValueError) as exc:
        print(f"cannot write output: {exc}", file=sys.stderr)
        return 2
    pair = verify_pair(
        receipt, manifest, identity_key=identity_key,
        expected_build_sha=args.expected_build_sha
        or os.environ.get("GS_BUILD_SHA") or None)
    print(f"proof_level={manifest['proof_level']} "
          f"verify_ok={result['verification']['ok']} "
          f"pair_ok={pair['ok']} "
          f"pair_authenticated={pair['authenticated']} "
          f"producer_findings={receipt['producer_findings']} "
          f"manifest_findings={manifest['findings']}",
          file=sys.stderr)
    if args.require_live and not (
            manifest["proof_level"] == "live_terminal"
            and result["verification"]["ok"]
            and pair["ok"] and pair["authenticated"]):
        return 3
    return 0 if manifest["proof_level"] != "blocked" else 3


if __name__ == "__main__":
    raise SystemExit(main())
