"""Measure the 28 m1_bos wire-fail earners (causal remeasure
2026-12-15) under two different entries, same sequenced
composition (HTF bias -> setup -> M1 BOS trigger):

- ``m1_bos_close``: entry at the M1 BOS bar's own close
  (M1 native scan), outcome on M1 bars, timeout 1440.
- ``m1_bos_retest``: resting limit at the broken swing
  level placed at the first M5 close at/after the BOS,
  M1 touch fill within 4h, stop close cancels, unfilled
  never graded (fill rate reported from the funnel stats).

Real MT5 export, full history (scan tail widened), flat
hardcoded $0.24 price spread per trade (named in every
row, unbound -- see remeasure_m1bos), stop-first, halves
by trade order, wire rule
unchanged: expectancy > 0, both halves > 0, n >= 30.
Open-at-end candidates counted, never graded.

Usage: entry_approach.py <export_dir> [name ...]
Prints one JSON object per playbook per approach.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from remeasure_m1bos import (
    _graded, load_frames, spread_fields, summarize)
from overlap_semantics import overlap_fields

from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.playbooks.base import EngineContext

# The 28 wire-FAIL rows of the causal remeasure table
# (gs-remeasure-verify/LANE_RECORD.md), verbatim.
WIRE_FAIL_28 = (
    "ha_tweezer_top_m15_hier_m1", "dark_cloud_m15_hier_m1",
    "keltner_hier_m1", "sar_hier_m1", "ifvg_hier_m1",
    "ha_bearish_harami_m15_hier_m1", "bb_squeeze_hier_m1",
    "bb_reversion_counter_m1", "ema_cross_hier_m1",
    "poc_hier_m1", "cloud_hier_m1", "donchian_hier_m1",
    "shooting_star_m15_hier_m1", "fib_hier_m1",
    "rsi_50_hier_m1", "bearish_harami_m15_hier_m1",
    "ao_hier_m1", "marubozu_bearish_m15_hier_m1",
    "stoch_hier_m1", "supertrend_hier_m1", "cci_hier_m1",
    "ha_hanging_man_m15_hier_m1", "roc_hier_m1",
    "macd_hier_m1", "aroon_hier_m1", "vwap_hier_m1",
    "qm_m5_hier_m1", "left_shoulder_retest_counter_m1",
)
APPROACHES = ("m1_bos_close", "m1_bos_retest")


def measure(spec, frames, approach):
    cls = type("Wide" + spec.playbook_class.__name__,
               (spec.playbook_class,),
               {"_scan_tail": {}, "trigger_kind": approach})
    pb = cls()
    pb.set_frames(m5_df=frames["M5"], h1_df=frames["H1"],
                  h4_df=frames["H4"], d1_df=frames["D1"],
                  m15_df=frames["M15"], m1_df=frames["M1"])
    scan = frames["M1"] if approach == "m1_bos_close" \
        else frames["M5"]
    ctx = EngineContext(
        df=scan.set_index(pd.DatetimeIndex(scan["time"])),
        states=[], years=1.0, instrument="XAUUSD")
    cands = pb.candidates(ctx)
    graded, open_n, invalid = _graded(cands, len(scan))
    out = summarize([c.outcome.r_net for c in graded])
    stats = getattr(pb, "_entry_stats", {})
    out.update({
        **spread_fields(pb),
        # No respacing here: spacing is whatever the
        # producer emitted, per playbook/approach.
        **overlap_fields(
            "per_playbook",
            "producer_spacing_inherited_v1"),
        "name": spec.name,
        "approach": approach,
        "open": open_n,
        "invalid_candidates": invalid,
        "triggered": stats.get("triggered"),
        "filled": stats.get("filled"),
        "registered": getattr(spec.playbook_class,
                              "measured", ""),
        "first": (str(scan["time"].iloc[graded[0].entry_index])
                  if graded else None),
        "last": (str(scan["time"].iloc[graded[-1].entry_index])
                 if graded else None),
    })
    return out


def main(argv) -> int:
    # Exact argv snapshot + help sole door (hostile21,
    # mirrors remeasure siblings): non-list/non-str argv
    # crashed startswith/set, str argv char-split and
    # echoed, unknown names echoed verbatim.
    if type(argv) not in (list, tuple) or any(
            type(tok) is not str for tok in argv):
        print("usage: entry_approach.py <export_dir> [name ...]",
              file=sys.stderr)
        return 2
    argv = list(argv)
    if argv[1:] in (["-h"], ["--help"]):
        print("usage: entry_approach.py <export_dir> [name ...]")
        return 0
    if len(argv) < 2 or not argv[1].strip() \
            or argv[1].startswith("-"):
        print("usage: entry_approach.py <export_dir> [name ...]",
              file=sys.stderr)
        return 2
    if len(argv[2:]) != len(set(argv[2:])):
        print("duplicate names: each playbook measures once",
              file=sys.stderr)
        return 2
    want = set(argv[2:]) or set(WIRE_FAIL_28)
    specs = {s.name: s for s in PLAYBOOK_REGISTRY}
    missing = want - set(specs)
    if missing:
        print("unregistered names: each must be a "
              "registered playbook", file=sys.stderr)
        return 2
    outside = want - set(WIRE_FAIL_28)
    if outside:
        # Registered-but-unlisted names used to print nothing and
        # exit 0 (the loop only walks the 28).
        print("not in the wire-fail 28: each name must "
              "be a wire-fail earner", file=sys.stderr)
        return 2
    try:
        frames = load_frames(argv[1])
    except (OSError, ValueError, KeyError, RecursionError,
            MemoryError):
        print("cannot load export frames", file=sys.stderr)
        return 2
    for name in WIRE_FAIL_28:
        if name not in want:
            continue
        for approach in APPROACHES:
            print(json.dumps(
                measure(specs[name], frames, approach),
                allow_nan=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
