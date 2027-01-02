"""Verify a fresh MT5 export bundle against its ingest manifest.

Independent of the manifest's own claims: hashes, row counts,
spans, cadence, gaps, duplicates, OHLC, spread, cross-timeframe
alignment, fresh coverage, warmup and potential blocks are all
recomputed from the bundle bytes. The only positive verdict is
fit-for-remeasure; live_allowed and promotion_authorized are
always false and no gate number is produced here.

Usage:
  python scripts/forecast_export_verify.py \
      --export DIR --manifest PATH --identity IDENTITY.json
      [--out PATH]

Fit requires the bound export identity to re-derive from the
private --identity file under GS_TERMINAL_IDENTITY_KEY;
without it verification blocks export_identity_unverified.

Exit codes: 0 = verified fit for remeasure; 3 = verification
completed and blocked (tamper, forgery, divergence or readiness
blockers, each named -- including NaN/Inf manifest claims);
2 = cannot verify (bundle or manifest unreadable, or --out
refused). Promotes nothing.

--out is an allowlist, not a suffix blocklist: the target must be
a ``.json`` path outside the export bundle directory, must not
alias an input, a symlink/hardlink/directory/non-regular file, or
sit under a symlinked directory, and an existing file is
overwritten only when it already holds a prior
forecast-fresh-export-verify report.  Pointing --out at ci.yml,
README, evidence.json, run.sh or config.toml is refused before
verification and the file is left byte-identical.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from goldenswing.forecast.export_verify import (
    VERIFY_SCHEMA,
    load_manifest,
    verify_export_bundle,
)
from goldenswing.forecast.ingest import load_export_identity

_MAX_EXISTING_BYTES = 16 * 1024 * 1024
_HEX64 = re.compile(r"[0-9a-f]{64}")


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


def _is_prior_report(path: Path) -> bool:
    """True only for an existing verify report (safe to replace)."""
    try:
        fd = os.open(path, os.O_RDONLY
                     | getattr(os, "O_NOFOLLOW", 0)
                     | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return False
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1 \
                or info.st_size > _MAX_EXISTING_BYTES:
            return False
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
        return False
    return isinstance(payload, dict) \
        and payload.get("artifact") == VERIFY_SCHEMA \
        and isinstance(payload.get("fit_for_remeasure"), bool) \
        and isinstance(payload.get("verification_hash"), str) \
        and bool(_HEX64.fullmatch(payload["verification_hash"]))


def _validate_out(out: Path, inputs, export_dir: Path) -> None:
    """Allowlist guard for --out; raises ValueError by name."""
    if out.suffix.lower() != ".json" or ".git" in out.parts:
        raise ValueError(
            "--out must be a .json report path; refusing to "
            f"overwrite non-report target {out}")
    if out.is_symlink() or out.is_dir() \
            or any(a.is_symlink()
                   for a in out.absolute().parents):
        raise ValueError(
            "--out must not be a symlink/directory or sit under "
            "a symlinked directory")
    resolved = out.resolve()
    if resolved in {Path(p).resolve() for p in inputs}:
        raise ValueError("--out aliases an input file")
    export_resolved = Path(export_dir).resolve()
    if resolved == export_resolved \
            or export_resolved in resolved.parents:
        raise ValueError(
            "--out must not write inside the export bundle "
            "directory")
    if out.exists():
        info = out.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink > 1:
            raise ValueError(
                "--out is not a single-link regular file")
        if any(Path(p).exists() and os.path.samefile(out, p)
               for p in inputs):
            raise ValueError("--out is a hardlink alias of an input")
        if not _is_prior_report(out):
            raise ValueError(
                "--out resolves to an existing non-report file; "
                "refusing to overwrite it")


def _write_out(out: Path, text: str, inputs,
               export_dir: Path) -> None:
    """Revalidate at write time, then atomic-write the report."""
    _validate_out(out, inputs, export_dir)
    out.parent.mkdir(parents=True, exist_ok=True)
    _validate_out(out, inputs, export_dir)
    from goldenswing.forecast._guard import atomic_write_text
    atomic_write_text(out, text, refuse_parent_symlink=True)


class _OnceAction(argparse.Action):
    """Duplicate flag refusal: argparse last-wins silently
    replaced the first stated manifest/identity/out."""

    def __call__(self, parser, namespace, values,
                 option_string=None):
        seen = getattr(namespace, "_once_seen", None)
        if seen is None:
            seen = namespace._once_seen = set()
        if self.dest in seen:
            parser.error(f"{option_string} given more than once")
        seen.add(self.dest)
        setattr(namespace, self.dest,
                self.const if self.nargs == 0 else values)


def _parse_args(parser, argv):
    """Parse without echoing the offending token to stderr
    (a secret-shaped flag must not land in logs verbatim);
    --help still prints to stdout, exit codes preserved."""
    import contextlib
    import io
    # Exact argv snapshot + help sole door (hostile21,
    # mirrors fresh ingest/remeasure): non-list/non-str
    # argv crashed in argparse, --help swallowed junk.
    if argv is not None:
        if type(argv) not in (list, tuple) or any(
                type(tok) is not str for tok in argv):
            print("invalid arguments (see --help)",
                  file=sys.stderr)
            raise SystemExit(2)
        argv = list(argv)
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(tok.split("=", 1)[0] in ("-h", "--help")
           for tok in toks) and len(toks) > 1:
        print("invalid arguments (see --help)",
              file=sys.stderr)
        raise SystemExit(2)
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            return parser.parse_args(toks)
    except SystemExit as exc:
        if exc.code:
            print("invalid arguments (see --help)",
                  file=sys.stderr)
        raise SystemExit(int(exc.code or 0)) from None


def _inside(path, directory) -> bool:
    resolved = Path(path).resolve()
    base = Path(directory).resolve()
    return resolved == base or base in resolved.parents


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, allow_abbrev=False)
    parser.add_argument("--export", action=_OnceAction,
                        type=Path, required=True)
    parser.add_argument("--manifest", action=_OnceAction,
                        type=Path, required=True)
    parser.add_argument("--out", action=_OnceAction,
                        type=Path, default=None)
    parser.add_argument(
        "--identity", action=_OnceAction,
        type=Path, default=None,
        help="private JSON raw export identity; required "
             "for fit, bound under GS_TERMINAL_IDENTITY_KEY")
    args = _parse_args(parser, argv)
    for _label, _path in (("--identity", args.identity),
                          ("--manifest", args.manifest)):
        if _path is not None and _inside(_path, args.export):
            print(f"cannot verify: {_label} must not be "
                  "inside the export directory",
                  file=sys.stderr)
            return 2
    inputs = sorted(args.export.glob("mt5-*.csv")) \
        + [args.manifest] \
        + ([args.identity] if args.identity else [])
    try:
        if args.out is not None:
            # Refuse a destructive --out before doing any work.
            _validate_out(args.out, inputs, args.export)
        manifest = load_manifest(args.manifest)
        identity = load_export_identity(args.identity) \
            if args.identity is not None else None
        report = verify_export_bundle(
            args.export, manifest, identity=identity)
        text = json.dumps(report, indent=2, allow_nan=False) + "\n"
        if args.out is not None:
            _write_out(args.out, text, inputs, args.export)
            print(f"wrote {args.out}")
    except (OSError, ValueError, KeyError, TypeError,
            RecursionError, MemoryError) as exc:
        print(f"cannot verify: {exc}", file=sys.stderr)
        return 2
    _env = (report.get("export_identity") or {}).get(
        "account", {}).get("environment")
    _sym = (report.get("export_identity") or {}).get(
        "symbol", {})
    _build = (report.get("export_identity") or {}).get(
        "terminal", {}).get("build")
    print(f"fit={report['fit_for_remeasure']} "
          f"account_environment="
          f"{_env if _env in ('demo', 'real', 'contest') else None} "
          f"symbol={_sym.get('name') if _sym.get('name') in ('XAUUSD', 'XAUUSDm') else None} "
          f"symbol_digits={_sym.get('digits')} "
          f"symbol_point={_sym.get('point')} "
          f"terminal_build="
          f"{_build if type(_build) is int and 0 < _build <= 999999999 else None} "
          f"fresh_h1={report['recomputed']['fresh_h1_rows']} "
          f"potential_blocks="
          f"{report['recomputed']['potential_complete_blocks']} "
          f"blockers={','.join(report['blockers']) or 'none'}")
    if args.out is None:
        print(text)
    return 0 if report["fit_for_remeasure"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
