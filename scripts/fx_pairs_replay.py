"""Measure the owner pairs method on an /export_fx ZIP.

Usage: python scripts/fx_pairs_replay.py <zip-or-dir> [--out f.json]
Per-symbol framework tables, charged each pair's measured spread.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from goldenswing.backtest.fx_pairs import measure_export



# Row basis stamping (delegate/journal stamp lane).
import importlib.util as _ilu_reg
from pathlib import Path as _Path_reg
_spec_reg = _ilu_reg.spec_from_file_location(
    "_gs_replay_basis_registry",
    _Path_reg(__file__).with_name(
        "replay_basis_registry.py"))
_reg_basis = _ilu_reg.module_from_spec(_spec_reg)
_spec_reg.loader.exec_module(_reg_basis)

class _OnceAction(argparse.Action):
    """Duplicate flag refusal (scripts7a): argparse last-wins
    silently replaced the first stated destination/window, and
    a duplicated store_true hid a doubled dispatch."""

    def __call__(self, parser, namespace, values,
                 option_string=None):
        seen = getattr(namespace, "_once_seen", None)
        if seen is None:
            seen = namespace._once_seen = set()
        if self.dest in seen:
            parser.error(f"{option_string} given more than once")
        seen.add(self.dest)
        # nargs=0: values is [] — the const IS the flag;
        # storing [] read every boolean flag as absent.
        setattr(namespace, self.dest,
                self.const if self.nargs == 0 else values)


def _ascii_int(value):
    """ASCII integer only: int() accepts 1_0, +3, 010 and
    unicode digits — a respelled window is not the typed one."""
    if (type(value) is not str or not value or len(value) > 100
            or not re.fullmatch(r"-?(0|[1-9][0-9]*)", value)):
        raise argparse.ArgumentTypeError(
            f"must be an ASCII integer, got {value!r}")
    return int(value)


def _write_report(path, text) -> bool:
    """Report write that cannot write through an alias
    (scripts7a): the pre-compute symlink check left hardlink
    truncation, ancestor-symlink and swap-to-symlink during
    the long measurement open.  O_NOFOLLOW + fstat nlink on
    the OPEN fd closes all three; False = refused, victim
    untouched."""
    import os as _os
    import stat as _stat
    p = Path(path)
    try:
        absolute = p if p.is_absolute() else Path.cwd() / p
        if p.is_symlink() or any(
                a.is_symlink() for a in absolute.parents):
            return False
        fd = _os.open(p, _os.O_WRONLY | _os.O_CREAT
                      | getattr(_os, "O_NOFOLLOW", 0) | getattr(_os, "O_NONBLOCK", 0), 0o644)
    except OSError:
        return False
    try:
        st = _os.fstat(fd)
        if not _stat.S_ISREG(st.st_mode) or st.st_nlink > 1:
            return False
        _os.ftruncate(fd, 0)
        view = memoryview(text.encode())
        while view:
            view = view[_os.write(fd, view):]
        return True
    except OSError:
        return False
    finally:
        _os.close(fd)



class _Parser(argparse.ArgumentParser):
    def error(self, message):
        print("usage: bad_input", file=sys.stderr)
        raise SystemExit(2)


def _argv_guard(parser, argv):
    """Hostile argv named generically, never echoed:
    non-str crash, --help-plus-junk exit 0 and unknown
    flag echo in bare parse_args (hostile15)."""
    if argv is None:
        tokens = list(sys.argv[1:])
    elif type(argv) not in (list, tuple):
        # Exact snapshot (hostile29): dict/generator/set
        # dispatched as tokens, generator consumed.
        parser.error("argv must be a token list")
    else:
        tokens = list(argv)
    seen = set()
    for tok in tokens:
        if type(tok) is not str:
            parser.error("argv must be plain strings")
        if tok == "--":
            break
        if tok.startswith("--") and len(tok) > 2:
            name = tok[2:].split("=", 1)[0]
            if name in seen:
                parser.error("duplicate flag")
            seen.add(name)
        elif tok.startswith("-") and tok != "-" \
                and not tok[1].isdigit():
            if tok != "-h":
                parser.error("unknown flag")
            if "h" in seen:
                parser.error("duplicate flag")
            seen.add("h")
    if ("help" in seen or "h" in seen) and len(tokens) > 1:
        parser.error("--help takes no other arguments")
    return tokens


def main(argv=None) -> int:
    ap = _Parser(allow_abbrev=False)
    ap.add_argument("path")
    ap.add_argument("--out", action=_OnceAction, default=None)
    args = ap.parse_args(_argv_guard(ap, argv))
    if args.out is not None and not args.out.strip():
        # Explicit blank --out silently meant "no report".
        print("--out must not be blank", file=sys.stderr)
        return 2
    if args.out and (Path(args.out).is_symlink()
                     or (Path(args.out).exists() and not Path(args.out).is_file())):
        print(f"--out {args.out} is a symlink/directory — refusing")
        return 2
    raw = measure_export(args.path)
    symbols = raw.get("symbols") if type(raw) is dict \
        else None
    if (type(symbols) is not dict or not symbols
            or not all(type(k) is str and type(v) is dict
                       for k, v in symbols.items())):
        # Zero/forged symbols used to overwrite --out, then
        # return 3 over the destroyed previous report; a
        # truthy string "symbols" returned 0. Validate
        # before stamping so inconclusive stays rc=3.
        print("INCONCLUSIVE: export carried no measured symbols")
        return 3
    try:
        result = _reg_basis.stamp_nested_basis(
            "fx_pairs_replay.py", raw)
    except ValueError as exc:
        print(f"basis stamp refused: {exc}")
        return 2
    try:
        text = json.dumps(result, indent=1, allow_nan=False)
    except (ValueError, TypeError):
        print("result contains non-finite values — refusing to "
              "print/write fabricated JSON")
        return 2
    print(text)
    if args.out and not _write_report(args.out, text):
        print(f"--out {args.out} aliased — refusing")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
