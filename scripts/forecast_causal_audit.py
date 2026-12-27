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
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from goldenswing.forecast.causal import causal_audit
from goldenswing.forecast.remeasure import load_repo_frames


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--require-pass", action="store_true",
                        help="exit 3 unless the audit passes")
    args = parser.parse_args(argv)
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
    except (OSError, ValueError, KeyError) as exc:
        print(f"cannot audit: {exc}", file=sys.stderr)
        return 2
    text = json.dumps(audit, indent=2, allow_nan=False) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        print(f"wrote {args.out}")
    matrix = audit["causal_matrix"]
    print(f"status={audit['status']} "
          f"matrix={matrix['status']} "
          f"cells={matrix.get('cells_total')} "
          f"failed={matrix.get('cells_failed')} "
          f"promotion_authorized="
          f"{audit['promotion_authorized']}")
    if args.out is None:
        print(text)
    if args.require_pass and audit["status"] != "pass":
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
