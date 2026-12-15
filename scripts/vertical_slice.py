"""Vertical slice driver — one complete slice end to end.

Receives real historical XAUUSD data, maintains independent
D1/H4/H2/H1/M30/M15/M5/M3/M1 intelligence, generates nine
synchronized charts, explains the relationships, evaluates every
registered playbook through the intelligence interfaces (31/31 —
the states-gated playbooks on real featurized MarketStates, Vol
across its full H4/H1/M15 contract), produces an explainable signal
+ chart bundle with one page per evaluated setup, tracks each setup
through simulated execution, and records the whole run.

Simulated execution ONLY — never the live executor.

Usage:
    PYTHONPATH=<tree>:<tree>/scripts python3 scripts/vertical_slice.py
        [--as-of 2026-09-16T08:15:00Z] [--out-dir <dir>]
        [--m1-dir <dir>]

M1 data is real Dukascopy bid M1 (xauusd_bid_m1_YYYY_MM.csv, one file
per month).  Point --m1-dir (or env GS_M1_DATA_DIR) at a directory
holding those files, or place them in data/m1/ under the repo.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.intelligence.bundle import build_bundle
from goldenswing.intelligence.data import load_frames
from goldenswing.intelligence.playbooks import evaluate_all, migration_status

DEFAULT_AS_OF = "2026-09-16T08:15:00Z"
SYMBOL = "XAUUSD"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--as-of", default=DEFAULT_AS_OF,
                    help="decision instant (UTC, ISO 8601)")
    ap.add_argument("--out-dir", default=None,
                    help="bundle output directory")
    ap.add_argument("--m1-dir", default=None,
                    help="directory holding real Dukascopy bid M1 CSVs")
    args = ap.parse_args(argv)
    try:
        as_of = pd.Timestamp(args.as_of, tz="UTC")
    except (ValueError, TypeError) as exc:
        print(f"--as-of unparseable: {exc}", file=sys.stderr)
        return 2
    if pd.isna(as_of):
        print("--as-of must be a real instant", file=sys.stderr)
        return 2
    if as_of > pd.Timestamp.now(tz="UTC"):
        # A future decision instant has no closed bars to decide
        # on; it used to run and chart whatever data existed.
        print(f"--as-of {as_of} is in the future — refusing",
              file=sys.stderr)
        return 2
    out_dir = Path(args.out_dir) if args.out_dir else (
        Path.cwd() / "vertical_slice_bundle")
    print(f"GoldenSwing vertical slice — {SYMBOL} as of {as_of}")
    frames = load_frames(as_of, m1_dir=args.m1_dir)
    for tf, df in frames.items():
        print(f"  {tf}: {len(df)} closed bars, last "
              f"{df.index[-1]} close {df['close'].iloc[-1]:.2f}")
    print("\nPlaybook evaluation (31/31 through the intelligence "
          "interfaces):")
    from goldenswing.intelligence.timeframe import get_timeframe_snapshot
    states = {tf: get_timeframe_snapshot(SYMBOL, tf, as_of, frames)
              for tf in frames}
    results = evaluate_all(frames, states, as_of)
    status = migration_status(results)
    print(f"  evaluated: {len(status['evaluated'])}, no_signal: "
          f"{len(status['no_signal'])}, remaining: "
          f"{status['n_remaining']}")
    for name in sorted(results):
        r = results[name]
        extra = ""
        if r.status == "evaluated":
            extra = (f" entry {r.setup.entry:.2f} stop "
                     f"{r.setup.stop:.2f}")
        if name in ("vol_expansion_escape", "vol_failed_expansion"):
            extra = "; ".join(
                f"{c}: {rec['status']} ({rec['n_candidates']})"
                for c, rec in r.clocks.items())
        print(f"  {name}: {r.status}{extra}")
    bundle = build_bundle(SYMBOL, as_of, frames, out_dir=out_dir,
                          m1_dir=args.m1_dir, results=results)
    print("\nPer-timeframe intelligence (independent reads):")
    for tf, st in bundle.states.items():
        print(f"  {st.summary()}")
    print("\nRelationships:")
    print(bundle.relationships.plain_language)
    print(f"\nSetup: {bundle.setup.setup_id} "
          f"({bundle.setup.playbook}, direction "
          f"{bundle.setup.direction:+d})")
    print(f"  entry {bundle.setup.entry:.2f} stop {bundle.setup.stop:.2f} "
          f"targets {bundle.setup.targets}")
    print(f"  role map: {bundle.setup.role_map.as_dict()}")
    print(f"  lifecycle: {' -> '.join(h['state'] for h in bundle.setup.history)}")
    print(f"\nSimulated outcome: {bundle.outcome.as_dict()}")
    print(f"\nBundle: {out_dir}")
    for tf, spec in bundle.charts.items():
        print(f"  {Path(spec.image_path).name}  ({len(spec.candles)} candles, "
              f"{len(spec.overlays)} overlays)")
    print("  bundle.html  run_record.json  bundle.json")
    print(f"\nSetups charted + simulated ({len(bundle.setups)}):")
    for rec in bundle.setups:
        out = rec["outcome"]
        r_txt = (f"{out['r_net']:+.2f}R" if out["r_net"] is not None
                 else "—")
        print(f"  {rec['playbook']}: {out['exit']} {r_txt}  "
              f"({rec['page']})")
    print("  index.html")
    print(f"\nFeed snapshot: {bundle.feed_snapshot_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
