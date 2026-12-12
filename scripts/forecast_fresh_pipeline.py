"""Manual run of the post-Dec-11 fresh-data pipeline.

The live runner evaluates automatically as fresh blocks
accumulate (mt5_runner._forecast_fresh_gate_cycle); this is
the same evaluation by hand against an MT5 export directory,
for the day new data lands. Design is predeclared in
goldenswing/forecast/fresh_pipeline.py — this script only
loads frames and prints the verdict. It promotes nothing:
live_allowed in the output is the verdict, and the runner's
persisted state is what the evidence vote reads.

Usage: python scripts/forecast_fresh_pipeline.py \
    [--export DIR] [--out PATH]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from goldenswing.forecast.fresh_pipeline import evaluate_frames

EXPORT = Path("/home/hatch/workspace/gs-mt5-export-20261211")


def load_frames(export: Path) -> dict:
    frames = {}
    for tf in ("M5", "M15", "M30", "H1", "H2", "H4", "D1"):
        matches = sorted(export.glob(f"mt5-{tf}-*.csv"))
        if not matches:
            raise SystemExit(f"no mt5-{tf}-*.csv in {export}")
        df = pd.read_csv(matches[-1], parse_dates=["time"])
        df = df.drop_duplicates(subset="time").set_index("time")
        df.index = pd.DatetimeIndex(df.index)
        if df.index.tz is None:
            df.index = df.index.tz_localize("UTC")
        frames[tf] = df.sort_index()
    return frames


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--export", type=Path, default=EXPORT)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()
    result = evaluate_frames(load_frames(args.export))
    for name, v in result["variants"].items():
        print(f"[{name}] n={v['n_scored']} abstained="
              f"{v['abstained']} AUC up {v['auc_up']} dn "
              f"{v['auc_dn']} hit {v['hit_rate']} "
              f"live={v['verdict']['live_allowed']} "
              f"blockers={v['verdict']['blockers']}")
    print(f"blocks={result['blocks_evaluated']} "
          f"live_allowed={result['live_allowed']} "
          f"live_variant={result['live_variant']}")
    if args.out:
        args.out.write_text(json.dumps(result, indent=2,
                                       default=str))
        print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
