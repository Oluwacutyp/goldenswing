"""Causal-invariance matrix + verdict reproducibility audit.

Runs the multi-cut/multi-mutation causal matrix on the
committed repo frames and verifies the committed remeasure
artifact (by exact recomputation) and gate-verdict artifact
(thresholds frozen, status justified by its own measured
values). Promotes nothing.

Usage:
  python scripts/forecast_causal_audit.py [--out PATH]
      [--require-pass]

Exit codes: 0 = audit produced (pass/fail is in the output,
or enforced with --require-pass -> 3 on fail); 2 = cannot
audit.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import stat
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from goldenswing.forecast.causal import causal_audit
from goldenswing.forecast.remeasure import load_repo_frames

_FLAGS = ("--out", "--require-pass", "-h", "--help")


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


def main(argv=None, root=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, allow_abbrev=False)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--require-pass", action="store_true",
                        help="exit 3 unless the audit passes")
    # Exact argv snapshot: bytes/str/non-str argv crashed or
    # char-split in argparse, and a lying list subclass could
    # answer the duplicate check and the parser differently.
    if argv is not None:
        if type(argv) not in (list, tuple) or any(
                type(tok) is not str for tok in argv):
            print("usage error -- refusing", file=sys.stderr)
            return 2
        argv = list(argv)
    toks = list(sys.argv[1:] if argv is None else argv)
    seen = set()
    for tok in toks:
        if tok == "--":
            break
        name = tok.split("=", 1)[0]
        if name in _FLAGS:
            if name in seen:
                # Argparse last-wins silently replaced the
                # first stated out path / pass requirement.
                print(f"duplicate flag {name} -- refusing",
                      file=sys.stderr)
                return 2
            seen.add(name)
    if seen & {"-h", "--help"} and len(toks) > 1:
        # --help swallowed the rest of the stated run.
        print("usage error -- refusing", file=sys.stderr)
        return 2
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            args = parser.parse_args(toks)
    except SystemExit as exc:
        if exc.code == 0:
            raise
        # Never echo an unknown/secret-shaped token.
        print("usage error -- refusing", file=sys.stderr)
        return 2
    if root is None:
        root = Path(__file__).resolve().parent.parent
    try:
        frames, sources = load_repo_frames(root)
        remeasure_artifact = _strict_loads(
            (root / "docs" / "forecast-fresh-remeasure.json")
            .read_text(encoding="utf-8"))
        gate_verdict = _strict_loads(
            (root / "docs" / "forecast-gate-verdict.json")
            .read_text(encoding="utf-8"))
        audit = causal_audit(frames, sources,
                             remeasure_artifact, gate_verdict)
        text = json.dumps(audit, indent=2,
                          allow_nan=False) + "\n"
        matrix = audit["causal_matrix"]
        status_line = (
            f"status={audit['status']} "
            f"matrix={matrix['status']} "
            f"cells={matrix.get('cells_total')} "
            f"failed={matrix.get('cells_failed')} "
            f"promotion_authorized="
            f"{audit['promotion_authorized']}")
        if args.out is not None:
            if _write_refused(args.out, protected=(
                    root / "docs"
                    / "forecast-fresh-remeasure.json",
                    root / "docs"
                    / "forecast-gate-verdict.json")):
                raise ValueError("output_refused")
            args.out.parent.mkdir(parents=True, exist_ok=True)
            if _write_refused(args.out):
                raise ValueError("output_refused")
            _write_text_exact(args.out, text)
            print(f"wrote {args.out}")
    except (OSError, ValueError, KeyError, TypeError,
            RecursionError, MemoryError) as exc:
        # Deeply nested artifact JSON raised RecursionError
        # past the old except and crashed with no verdict;
        # an unwritable --out crashed after the audit ran.
        print(f"cannot audit: {exc}", file=sys.stderr)
        return 2
    print(status_line)
    if args.out is None:
        print(text)
    if args.require_pass and audit["status"] != "pass":
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
