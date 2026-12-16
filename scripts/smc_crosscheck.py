"""Run the SMC reference cross-check on MT5 export CSVs.

Usage: python -u scripts/smc_crosscheck.py <csv> [<csv> ...] [--json out]
Measurement only: compares vendored pyvsmc reference detectors
(goldenswing.smc_reference) against GS's own detectors on real bars.
Nothing here gates a live trade.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from goldenswing.smc_reference.crosscheck import crosscheck, load_bars


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("csv", nargs="+")
    ap.add_argument("--json", default=None)
    args = ap.parse_args()
    if args.json and (Path(args.json).is_symlink()
                      or Path(args.json).is_dir()):
        print(f"--json {args.json} is a symlink/directory — "
              f"refusing", file=sys.stderr)
        return 2
    results = []
    for path in args.csv:
        r = crosscheck(load_bars(path))
        results.append(r)
        f, s, st = r["fvg"], r["swings"]["first"], r["structure"]
        li, ob = r["liquidity"], r["order_blocks"]
        print(f"\n{path}: {r['bars']} bars {r['first_ts']}..{r['last_ts']}")
        print(f"  FVG ref={f['reference_gaps']} gs={f['gs_tracker_gaps']} "
              f"agree={f['formation_agree']} "
              f"ref_only={len(f['reference_only'])} "
              f"gs_only={len(f['gs_only'])} "
              f"mit_disagree={f['mitigation_index_disagree']} "
              f"filled_boundary={f['filled_boundary_touch_only']} "
              f"IFVG={f['reference_inverted_ifvg']}")
        print(f"  swings(tie=first) ref={s['reference_swings']} "
              f"gs={r['swings']['gs_swings']} agree={s['agree']} "
              f"ref_only={s['reference_only']} {s['reference_only_classes']} "
              f"gs_only={s['gs_only']}")
        print(f"  structure BOS={st['reference_bos']} "
              f"CHOCH={st['reference_choch']} "
              f"chart_breaks={st['chart_break_classes']}")
        print(f"  liquidity ref_sweeps={li['reference_sweeps_rolling20']} "
              f"chart={li['chart_sweeps_returned']} "
              f"agree={li['agree_bar_side']} "
              f"pre_confirm={li['chart_sweeps_before_swing_confirmation']}")
        print(f"  OB ref_bull={ob['reference_bullish_ob']} "
              f"ref_bear={ob['reference_bearish_ob']} "
              f"gs_setups={ob['gs_retested_setups']} "
              f"gs_in_ref={ob['gs_ob_in_reference_same_direction']}")
    if args.json:
        Path(args.json).write_text(
            json.dumps(results, indent=1, allow_nan=False))
        print(f"\nwrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
