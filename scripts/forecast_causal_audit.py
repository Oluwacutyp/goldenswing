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
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from goldenswing.forecast.causal import causal_audit
from goldenswing.forecast.remeasure import load_repo_frames

_FLAGS = ("--out", "--require-pass", "-h", "--help")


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
        remeasure_artifact = json.loads(
            (root / "docs" / "forecast-fresh-remeasure.json")
            .read_text(encoding="utf-8"))
        gate_verdict = json.loads(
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
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(text, encoding="utf-8")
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
