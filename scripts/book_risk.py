#!/usr/bin/env python3
"""Book-risk manifest CLI: snapshot in, verdict out, nothing placed.

With no snapshot argument this emits an honest blocked manifest
(every missing section named), never a fabricated empty book.
``--verify --require-ready`` exits 3 unless the manifest both
recomputes from its embedded inputs and is evidence_ready.  An
external-policy manifest verifies only with ``--policy`` supplied
again; deeply nested JSON is a named finding, never a traceback.
"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goldenswing.execution.book_risk import (  # noqa: E402
    build_manifest, verify_manifest)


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
    return _strict_loads(Path(path).read_text())



class _Parser(argparse.ArgumentParser):
    def error(self, message):
        # Named codes only; argv values are never echoed.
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
    seen = set()
    for tok in tokens:
        if tok.startswith("--"):
            name = tok[2:].split("=", 1)[0]
            if name in seen:
                return None
            seen.add(name)
    return tokens

def main(argv=None) -> int:
    tokens = _tokens(argv)
    if tokens is None:
        print("usage: bad_input", file=sys.stderr)
        return 2
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("snapshot", nargs="?",
                        help="JSON snapshot/manifest path; omit for "
                             "blocked manifest")
    parser.add_argument("--verify", action="store_true",
                        help="verify a manifest file instead of building")
    parser.add_argument("--require-ready", action="store_true",
                        help="exit 3 unless verdict is evidence_ready")
    parser.add_argument("--policy",
                        help="JSON limits file; authoritative over "
                             "snapshot limits")
    parser.add_argument("--now",
                        help="ISO timestamp for build/verify time")
    if tokens in (["-h"], ["--help"]):
        parser.print_help()
        return 0
    if any(t in ("-h", "--help") for t in tokens):
        print("usage: bad_input", file=sys.stderr)
        return 2
    args = parser.parse_args(tokens)
    data = {}
    if args.snapshot:
        try:
            data = _load(args.snapshot)
        except RecursionError:
            print(json.dumps(
                {"ok": False, "verdict": "blocked",
                 "findings": ["input_too_deeply_nested"]},
                indent=2, sort_keys=True))
            return 3
        except (OSError, ValueError) as exc:
            print(json.dumps(
                {"ok": False, "verdict": "blocked",
                 "findings": [f"input_unreadable:{type(exc).__name__}"]},
                indent=2, sort_keys=True))
            return 3
    policy = None
    if args.policy:
        try:
            policy = _load(args.policy)
        except RecursionError:
            print(json.dumps(
                {"ok": False, "verdict": "blocked",
                 "findings": ["policy_too_deeply_nested"]},
                indent=2, sort_keys=True))
            return 3
        except (OSError, ValueError) as exc:
            print(json.dumps(
                {"ok": False, "verdict": "blocked",
                 "findings": [f"policy_unreadable:{type(exc).__name__}"]},
                indent=2, sort_keys=True))
            return 3
    if args.verify:
        result = verify_manifest(data, now=args.now, policy=policy)
        print(json.dumps(result, indent=2, sort_keys=True))
        if not result["ok"]:
            return 3
        if args.require_ready and result["verdict"] != "evidence_ready":
            return 3
        return 0
    manifest = build_manifest(data, now=args.now, policy=policy)
    print(json.dumps(manifest, indent=2, sort_keys=True,
                     allow_nan=False))
    if args.require_ready and manifest["verdict"] != "evidence_ready":
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
