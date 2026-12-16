"""Replay the owner-shape producer on the real export (gold).

Two things are proven in one deterministic run:

1. The lane anchor reproduces: all-align SMA200/50 (H4/H1/M15)
   over ALL trigger kinds, no confirmation/structure filter,
   non-overlapping = n=520, +0.102R, PF 1.19
   (``gs-owner-method-verify/LANE_RECORD.md``).
2. The producer's exact shape through the producer path
   (``OwnerShapePlaybook.candidates``): all-align +
   break-retest/breaker + M15 confirmation + M5 structure,
   one active trade.  This is a DIFFERENT, smaller cell than
   the anchor — the numbers are reported as measured, never
   tuned toward the anchor.

Also reported: the overlapping cell, the M5_or_M15 confirmation
variant, and the geometry-floor interaction (producer cell,
desk-refused-removed, floor-gated selection).  Spread $0.24,
point 0.001, Wilder ATR (the repo ruler) throughout.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

from owner_method_replay import (
    asof_dir,
    gen_triggers,
    load,
    stats,
)

from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.owner_method import (
    direction_series,
    simulate,
)
from goldenswing.playbooks.owner_shape import OwnerShapePlaybook


def _indexed(df: pd.DataFrame) -> pd.DataFrame:
    return df.set_index(pd.DatetimeIndex(df["time"]))


def _cand_rows(cands) -> list[dict]:
    return [{"r": c.r_net, "idx": c.signal_index,
             "exit": c.exit_index, "kind": c.context["owner_shape"]
             ["trigger"], "why": c.outcome.exit_reason,
             "floor_passed": c.context["floor_passed"]}
            for c in cands]


def _nonoverlap(rows: list[dict]) -> dict:
    taken, until = [], -1
    for r in sorted(rows, key=lambda x: x["idx"]):
        if r["idx"] > until:
            taken.append(r)
            until = r["exit"]
    return stats(taken)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    if args.out and (Path(args.out).is_symlink()
                     or (Path(args.out).exists() and not Path(args.out).is_file())):
        # Refuse before compute: write_text would follow the link
        # and overwrite the victim after a long measurement.
        print(f"--out {args.out} is a symlink/directory — refusing")
        return 2
    m15, m5, h1, h4 = load("M15"), load("M5"), load("H1"), load("H4")

    # ---- 1. lane anchor: all-align, all kinds, non-overlap ----
    trig, _bos_by_m15 = gen_triggers(m15, m5)
    d_h4 = asof_dir(h4, direction_series(h4), "H4", m15["time"])
    d_h1 = asof_dir(h1, direction_series(h1), "H1", m15["time"])
    d_m15 = direction_series(m15)
    anchor_rows = []
    for t in trig:
        sim = simulate(m15, t)
        if sim is None:
            continue
        i = t.index
        if d_h4[i] == t.direction and d_h1[i] == t.direction \
                and d_m15[i] == t.direction:
            anchor_rows.append({**sim, "idx": i})
    anchor_rows.sort(key=lambda x: x["idx"])

    # ---- 2. producer path ----
    def produce(**kw):
        pb = OwnerShapePlaybook(**kw)
        pb.set_frames(_indexed(m5), _indexed(h1), _indexed(h4))
        ctx = EngineContext(df=_indexed(m15), states=[],
                            years=0.0, instrument="XAUUSD")
        return pb.candidates(ctx)

    cands = produce()
    rows = _cand_rows(cands)
    overlap_rows = _cand_rows(produce(one_active=False))
    variant_rows = _cand_rows(
        produce(confirmation_tf="M5_or_M15"))
    # Desk geometry floor interaction, three honest readings:
    # (a) producer cell as emitted (one-active among all);
    # (b) desk refuses below-floor taken candidates, slot wasted
    #     (no replacement — what registration would actually do
    #     today);
    # (c) floor-gated selection (below-floor never occupies the
    #     slot — the overlap pool filtered before selection).
    desk_rows = [r for r in rows if r["floor_passed"]]
    floor_gated = _nonoverlap(
        [r for r in overlap_rows if r["floor_passed"]])

    out = {
        "span": [str(m15["time"].iloc[0]),
                 str(m15["time"].iloc[-1])],
        "spread": 0.24, "point": 0.001,
        "anchor_all_align_all_kinds_nonoverlap":
            _nonoverlap(anchor_rows),
        "anchor_all_align_all_kinds_overlap": stats(anchor_rows),
        "producer_nonoverlap": stats(rows),
        "producer_overlap": stats(overlap_rows),
        "producer_by_kind": {
            k: stats([r for r in rows if r["kind"] == k])
            for k in ("break_retest", "breaker")},
        "producer_m5_or_m15_confirmation_nonoverlap":
            stats(variant_rows),
        "producer_floor_passed_frac": round(float(np.mean(
            [r["floor_passed"] for r in rows])), 3) if rows else None,
        "desk_floor_refused_removed": stats(desk_rows),
        "floor_gated_selection_nonoverlap": floor_gated,
        "producer_exit_reasons": {
            w: sum(1 for r in rows if r["why"] == w)
            for w in ("target", "stop", "timeout", "open")},
        "confirmation_patterns": {
            p: sum(1 for c in cands
                   if c.context["owner_shape"]["confirmation"]
                   ["pattern"] == p)
            for p in ("engulfing", "pin", "inside_break")},
    }
    print(json.dumps(out, indent=1, allow_nan=False))
    if args.out:
        Path(args.out).write_text(json.dumps(out, indent=1, allow_nan=False))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
