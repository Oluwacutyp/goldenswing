"""Clean acceptance run (audit P0) — one command, one verdict.

Runs the engine on the real 2026-09-09 cycle (the P4 proven TAKE
setup) and reports PASS/FAIL on: feed connected, bars fresh,
warmup complete, tick loop healthy, judgment recording market
context, desks + anchor present, lifecycle ledger counting,
provenance on every record.  A run that cannot prove all of it
is not a baseline — it is a claim.

Usage:
  python scripts/acceptance.py [--m1-dir DIR] [--work-dir DIR]
                               [--out FILE]
Writes the verdict JSON to --out (default: the work dir's
acceptance_verdict.json).  Exits 0 on PASS, 1 on FAIL.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from goldenswing.execution.acceptance import run_acceptance_cycle

DEFAULT_M1_DIR = Path(
    "/home/hatch/workspace/gs-vertical-slice-verify/data")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="GoldenSwing clean acceptance run (audit P0).")
    parser.add_argument("--m1-dir", type=Path, default=DEFAULT_M1_DIR,
                        help="real Dukascopy M1 data dir")
    parser.add_argument("--work-dir", type=Path, default=None,
                        help="work dir for the acceptance journal "
                             "(default: a fresh temp dir)")
    parser.add_argument("--out", type=Path, default=None,
                        help="verdict JSON path (default: "
                             "<work-dir>/acceptance_verdict.json)")
    args = parser.parse_args(argv)
    tree = Path(__file__).resolve().parent.parent
    work_dir = args.work_dir or Path(
        tempfile.mkdtemp(prefix="gs-acceptance-"))
    out = args.out or (work_dir / "acceptance_verdict.json")
    verdict = run_acceptance_cycle(
        data_dir=tree / "data", m1_dir=args.m1_dir, work_dir=work_dir)
    record = {k: v for k, v in verdict.items() if k != "runner"}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(record, indent=2), encoding="utf-8")
    print(f"acceptance run {verdict.get('as_of')} "
          f"run {verdict.get('run_id')} "
          f"commit {verdict.get('commit')} "
          f"dirty_tree={verdict.get('dirty_tree')}")
    for name, check in verdict["checks"].items():
        mark = "ok " if check["ok"] else "FAIL"
        print(f"  [{mark}] {name}: {check['detail']}")
    print(f"ACCEPTANCE: {verdict['verdict']} — record: {out}")
    return 0 if verdict["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
