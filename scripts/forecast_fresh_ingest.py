"""Fresh-data ingestion manifest for forecast remeasurement.

Default audits the committed repo OANDA data (honest result
today: blocked, zero fresh rows — the data ends before
FRESH_START). Point --export at an MT5 export directory to audit
a fresh export before remeasuring it; source hashes are bound
to the exact bytes the loader parsed either way.

Usage:
  python scripts/forecast_fresh_ingest.py [--out PATH]
  python scripts/forecast_fresh_ingest.py --export DIR
      --identity IDENTITY.json [--out PATH] [--require-ready]

Readiness requires the bound export identity: --identity is a
private JSON file (terminal_build/server/login/environment/
currency/symbol/digits/point) bound under the
GS_TERMINAL_IDENTITY_KEY env key; only HMACs reach the
manifest. Without it the manifest blocks export_identity_absent.

Exit codes: 0 = manifest produced; 2 = cannot ingest;
3 = --require-ready and ingestion blockers remain.
Promotes nothing; live_allowed is always false in the manifest.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from goldenswing.forecast.ingest import audit_frames, load_export_identity
from goldenswing.forecast.mtf import MTF_TFS
from goldenswing.forecast.remeasure import REPO_SOURCES, load_repo_frames


def _write_out(out: Path, text: str, inputs) -> None:
    """Write only to a NEW .json path; atomic write.

    Allowlist, not denylist: the old suffix denylist let
    --out overwrite ci.yml/README.md/pyproject.toml and
    existing evidence.json. Any existing path (repo-tracked
    or prior output), any non-.json suffix, symlinks and
    input aliases are refused before anything is created;
    regenerating an artifact means naming a fresh path.
    """
    if out.suffix.lower() != ".json" or not out.stem \
            or ".git" in out.parts or out.is_symlink() \
            or os.path.lexists(out) \
            or any(a.is_symlink() for a in out.absolute().parents):
        raise ValueError(
            "--out must be a new .json path that does not "
            "already exist")
    if out.absolute() in {Path(p).absolute() for p in inputs}:
        raise ValueError("--out aliases an input file")
    out.parent.mkdir(parents=True, exist_ok=True)
    if any(a.is_symlink() for a in out.absolute().parents) \
            or os.path.lexists(out):
        raise ValueError("--out under a symlinked directory")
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
    # Exact argv snapshot: bytes/str/non-str argv crashed
    # or char-split in argparse; --help swallowed junk.
    if argv is not None:
        if type(argv) not in (list, tuple) or any(
                type(tok) is not str for tok in argv):
            print("invalid arguments (see --help)",
                  file=sys.stderr)
            return None
        argv = list(argv)
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(tok.split("=", 1)[0] in ("-h", "--help")
           for tok in toks) and len(toks) > 1:
        print("invalid arguments (see --help)",
              file=sys.stderr)
        return None
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            return parser.parse_args(toks)
    except SystemExit as exc:
        if not exc.code:
            raise
        print("invalid arguments (see --help)",
              file=sys.stderr)
        return None


def _inside(path, directory) -> bool:
    resolved = Path(path).resolve()
    base = Path(directory).resolve()
    return resolved == base or base in resolved.parents


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, allow_abbrev=False)
    parser.add_argument("--export", action=_OnceAction,
                        type=Path, default=None)
    parser.add_argument("--out", action=_OnceAction,
                        type=Path, default=None)
    parser.add_argument("--require-ready",
                        action=_OnceAction, nargs=0,
                        const=True, default=False)
    parser.add_argument(
        "--identity", action=_OnceAction,
        type=Path, default=None,
        help="private JSON raw export identity (terminal/"
             "account/symbol/point); bound under "
             "GS_TERMINAL_IDENTITY_KEY, never committed")
    args = _parse_args(parser, argv)
    if args is None:
        return 2
    root = Path(__file__).resolve().parent.parent
    if args.identity is not None and args.export is None:
        # Binding an identity to the committed repo data
        # dressed an anonymous audit as an export bundle.
        print("cannot ingest: --identity requires --export",
              file=sys.stderr)
        return 2
    if args.export is not None:
        for _label, _path in (("--identity", args.identity),
                              ("--out", args.out)):
            if _path is not None and _inside(_path, args.export):
                print(f"cannot ingest: {_label} must not be "
                      "inside the export directory",
                      file=sys.stderr)
                return 2
    try:
        if args.export is not None:
            import importlib.util
            spec = importlib.util.spec_from_file_location(
                "forecast_fresh_pipeline",
                root / "scripts" / "forecast_fresh_pipeline.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            frames, loaded = module.load_frames_with_sources(
                args.export)
            sources = [s for s in loaded
                       if s["timeframe"] in MTF_TFS]
            inputs = sorted(args.export.glob("mt5-*.csv"))
            # Re-derive provenance from the exact export
            # files the loader hashed; a file swapped after
            # the load mismatches and blocks unverified.
            source_paths = {}
            for tf in MTF_TFS:
                matches = sorted(
                    args.export.glob(f"mt5-{tf}-*.csv"))
                if len(matches) == 1:
                    source_paths[tf] = matches[0]
        else:
            frames, loaded = load_repo_frames(root)
            sources = [{
                "timeframe": s["timeframe"], "path": s["path"],
                "sha256": s["sha256"], "bytes": s["bytes"],
            } for s in loaded]
            inputs = [root / rel for rel in REPO_SOURCES.values()]
            source_paths = {tf: root / rel
                            for tf, rel in REPO_SOURCES.items()}
        identity = load_export_identity(args.identity) \
            if args.identity is not None else None
        if args.identity is not None:
            inputs = inputs + [args.identity]
        ignored = [tf for tf in ("M30", "H2")
                   if args.export is not None and any(
                       args.export.glob(f"mt5-{tf}-*.csv"))]
        manifest = audit_frames(
            frames, sources, source_paths=source_paths,
            identity=identity, ignored_timeframes=ignored)
        text = json.dumps(manifest, indent=2, allow_nan=False) + "\n"
        if args.out is not None:
            _write_out(args.out, text, inputs)
            print(f"wrote {args.out}")
    except (OSError, ValueError, KeyError, TypeError,
            RecursionError, MemoryError) as exc:
        print(f"cannot ingest: {exc}", file=sys.stderr)
        return 2
    _env = (manifest.get("export_identity") or {}).get(
        "account", {}).get("environment")
    _sym = (manifest.get("export_identity") or {}).get(
        "symbol", {})
    _build = (manifest.get("export_identity") or {}).get(
        "terminal", {}).get("build")
    print(f"ready={manifest['ready_for_remeasure']} "
          f"account_environment="
          f"{_env if _env in ('demo', 'real', 'contest') else None} "
          f"symbol={_sym.get('name') if _sym.get('name') in ('XAUUSD', 'XAUUSDm') else None} "
          f"symbol_digits={_sym.get('digits')} "
          f"symbol_point={_sym.get('point')} "
          f"terminal_build="
          f"{_build if type(_build) is int and 0 < _build <= 999999999 else None} "
          f"fresh_h1={manifest['fresh_h1_rows']} "
          f"potential_blocks={manifest['potential_complete_blocks']} "
          f"blockers={','.join(manifest['blockers']) or 'none'}")
    if args.out is None:
        print(text)
    if args.require_ready and not manifest["ready_for_remeasure"]:
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
