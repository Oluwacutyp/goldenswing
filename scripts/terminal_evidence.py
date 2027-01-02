#!/usr/bin/env python3
"""Build/verify a terminal evidence manifest from a snapshot.

No snapshot -> an honest blocked manifest (nothing claimed).
--require-live-terminal exits 3 unless proof_level is live_terminal,
on both the build and --verify paths.  Identity HMAC key comes from
GOLDENSWING_EVIDENCE_HMAC_KEY; unset, empty, or whitespace-only is
missing (identity unbound, manifest blocks named
identity_key_missing), and a short key blocks identity_key_too_short.
Malformed or missing input JSON is a named finding with exit 3 on
both paths, never a traceback.
"""
import argparse
import json
import os
import stat
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goldenswing.execution.terminal_evidence import (  # noqa: E402
    build_manifest, verify_manifest)

INPUT_ERROR = "input_unreadable_or_malformed_json"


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


def _load(path):
    """(data, error_finding); unreadable/malformed JSON never crashes."""
    try:
        return _strict_loads(Path(path).read_text()), None
    except (OSError, ValueError, RecursionError):
        return None, INPUT_ERROR


def _write_refused(path, protected=()):
    """True when writing path could truncate through a link.

    hostile30: these were the last bare write_text tails -- a
    symlinked/hardlinked --out overwrote its victim, an --out
    aliasing an input artifact destroyed the evidence just
    read, a symlinked parent redirected the write, and a FIFO
    would block forever. Refuse all of those, named.
    """
    try:
        if path.is_symlink():
            return True
        if any(parent.is_symlink()
               for parent in path.absolute().parents):
            return True
        if path.exists():
            if not path.is_file() \
                    or path.stat().st_nlink > 1:
                return True
        for other in protected:
            if other is None:
                continue
            other = Path(other)
            try:
                if path.resolve() == other.resolve():
                    return True
            except OSError:
                pass
            try:
                if path.exists() and other.exists() \
                        and os.path.samefile(path, other):
                    return True
            except OSError:
                pass
    except OSError:
        return True
    return False


def _write_text_exact(path, text):
    """write_text that cannot follow a swapped-in symlink."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC
                 | getattr(os, "O_NOFOLLOW", 0), 0o666)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
            raise OSError("output_refused")
        with os.fdopen(fd, "w", encoding="utf-8",
                       newline="\n") as fh:
            fd = None
            fh.write(text)
    finally:
        if fd is not None:
            os.close(fd)


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # Named codes only; argv values are never echoed.
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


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
            if name in seen:
                print("usage: bad_input", file=sys.stderr)
                return 2
            seen.add(name)
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--snapshot", type=Path)
    parser.add_argument("--verify", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--require-live-terminal", action="store_true")
    if tokens in (["-h"], ["--help"]):
        parser.print_help()
        return 0
    if any(t in ("-h", "--help") for t in tokens):
        print("usage: bad_input", file=sys.stderr)
        return 2
    args = parser.parse_args(tokens)
    if args.verify:
        data, error = _load(args.verify)
        result = {"ok": False, "findings": [error],
                  "proof_level": None} if error \
            else verify_manifest(data)
        print(json.dumps(result, indent=2, sort_keys=True))
        if not result["ok"]:
            return 3
        if args.require_live_terminal \
                and result["proof_level"] != "live_terminal":
            return 3
        return 0
    if args.snapshot:
        snapshot, error = _load(args.snapshot)
        if error:
            print(json.dumps(
                {"ok": False, "findings": [error],
                 "proof_level": "blocked"},
                indent=2, sort_keys=True))
            return 3
    else:
        snapshot = {}
    key = os.environ.get("GOLDENSWING_EVIDENCE_HMAC_KEY")
    if key is not None and not key.strip():
        key = None
    manifest = build_manifest(snapshot, identity_key=key)
    text = json.dumps(manifest, indent=2, sort_keys=True)
    if args.out:
        try:
            if _write_refused(args.out,
                              protected=(args.snapshot,)):
                raise OSError("output_refused")
            _write_text_exact(args.out, text + "\n")
        except OSError:
            print(json.dumps(
                {"ok": False, "findings": ["output_unwritable"],
                 "proof_level": manifest["proof_level"]},
                indent=2, sort_keys=True))
            return 3
    print(text)
    if args.require_live_terminal \
            and manifest["proof_level"] != "live_terminal":
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
