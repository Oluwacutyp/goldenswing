"""Repo-reproducible fresh-window forecast remeasurement.

Default: measure the committed repo OANDA data and print the
artifact (docs/forecast-fresh-remeasure.json is its committed
output). The repo data ends before FRESH_START, so the honest
result today is inconclusive_zero_blocks — recorded, not
dressed as a measurement. When fresh bars land, point --export
at an MT5 export directory for the full-stack measurement.
Source hashes are bound to the exact bytes the loader parsed.

Usage:
  python scripts/forecast_fresh_remeasure.py [--out PATH]
  python scripts/forecast_fresh_remeasure.py --export DIR
      [--manifest PATH --identity IDENTITY.json] [--out PATH]

The required stack is M5/M15/H1/H4/D1; M30/H2 are ignored
extras. --identity/--manifest/--out must live outside the
export directory.

Exit codes: 0 = artifact produced (blocked or live is in the
artifact); 2 = cannot measure. Promotes nothing.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from goldenswing.forecast.remeasure import (
    REPO_SOURCES,
    load_repo_frames,
    remeasure,
)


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
                        type=Path, default=None,
                        help="MT5 export dir (full stack); "
                             "default is committed repo data")
    parser.add_argument("--manifest", action=_OnceAction,
                        type=Path, default=None,
                        help="ingest manifest for --export; "
                             "only a fit export_verify bundle "
                             "mints verified provenance")
    parser.add_argument("--out", action=_OnceAction,
                        type=Path, default=None)
    parser.add_argument(
        "--identity", action=_OnceAction,
        type=Path, default=None,
        help="private JSON raw export identity; required "
             "with --manifest for verified provenance")
    args = _parse_args(parser, argv)
    if args is None:
        return 2
    root = Path(__file__).resolve().parent.parent
    if args.identity is not None and args.manifest is None:
        # Silently ignoring --identity measured as fixture
        # while the operator believed provenance was bound.
        print("cannot remeasure: --identity requires "
              "--manifest", file=sys.stderr)
        return 2
    if args.export is not None:
        for _label, _path in (("--identity", args.identity),
                              ("--manifest", args.manifest),
                              ("--out", args.out)):
            if _path is not None and _inside(_path, args.export):
                print(f"cannot remeasure: {_label} must not be "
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
            hashed = {s["timeframe"]: s for s in loaded}
            sources = [{
                "timeframe": tf, "path": f"export:{tf}",
                "sha256": hashed[tf]["sha256"],
                "bytes": hashed[tf]["bytes"],
                "rows": int(len(f)),
                "start": str(f.index.min()),
                "end": str(f.index.max()),
            } for tf, f in sorted(frames.items()) if len(f)]
            inputs = sorted(args.export.glob("mt5-*.csv"))
            provenance = None
            if args.manifest is not None:
                from goldenswing.forecast.export_verify import (
                    load_manifest, verify_export_bundle)
                from goldenswing.forecast.provenance import (
                    mint_export_provenance)
                from goldenswing.forecast.ingest import (
                    load_export_identity)
                identity = load_export_identity(args.identity) \
                    if args.identity is not None else None
                report = verify_export_bundle(
                    args.export, load_manifest(args.manifest),
                    identity=identity)
                provenance = mint_export_provenance(
                report, frames)
                if provenance is None:
                    print("export not fit_for_remeasure: "
                          + ",".join(report["blockers"]),
                          file=sys.stderr)
                inputs.append(args.manifest)
                if args.identity is not None:
                    inputs.append(args.identity)
        else:
            if args.manifest is not None:
                raise ValueError(
                    "--manifest requires --export")
            if args.identity is not None:
                raise ValueError(
                    "--identity requires --export/--manifest")
            provenance = None
            frames, sources = load_repo_frames(root)
            inputs = [root / rel for rel in REPO_SOURCES.values()]
        artifact = remeasure(
            frames, sources, now=pd.Timestamp.now(tz="UTC"),
            provenance=provenance)
        text = json.dumps(artifact, indent=2, allow_nan=False) + "\n"
        if args.out is not None:
            _write_out(args.out, text, inputs)
            print(f"wrote {args.out}")
    except (OSError, ValueError, KeyError, TypeError,
            RecursionError, MemoryError) as exc:
        print(f"cannot remeasure: {exc}", file=sys.stderr)
        return 2
    _prov = artifact.get("provenance") or {}
    print(f"status={artifact['status']} "
          f"blocks={artifact['blocks_evaluated']} "
          f"live_allowed={artifact['live_allowed']} "
          f"causal_audit={artifact['causal_audit']['status']} "
          f"provenance={_prov.get('kind')} "
          f"verified={_prov.get('verified')} "
          f"demo_scope={_prov.get('demo_scope')} "
          f"demo_identity_change_declared="
          f"{_prov.get('demo_identity_change_declared')} "
          f"demo_bundle_hash={_prov.get('demo_bundle_hash')} "
          f"demo_captured_at={_prov.get('demo_captured_at')} "
          f"demo_key_id={_prov.get('demo_key_id')} "
          f"demo_gap_seconds={_prov.get('demo_gap_seconds')} "
          f"demo_max_gap_seconds="
          f"{_prov.get('demo_max_gap_seconds')} "
          f"captured_at={_prov.get('captured_at')} "
          f"account_environment="
          f"{_prov.get('account_environment')} "
          f"symbol={_prov.get('symbol_name')} "
          f"symbol_digits={_prov.get('symbol_digits')} "
          f"symbol_point={_prov.get('symbol_point')} "
          f"terminal_build={_prov.get('terminal_build')} "
          f"identity_binding_version="
          f"{_prov.get('identity_binding_version')} "
          f"demo_identity_binding_version="
          f"{_prov.get('demo_identity_binding_version')} "
          f"friction_spread_source="
          f"{artifact.get('friction_spread_source')} "
          f"tape_first_bar_open="
          f"{_prov.get('evaluated_first_bar_open')} "
          f"tape_last_bar_close="
          f"{_prov.get('evaluated_last_bar_close')}")
    if args.out is None:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
