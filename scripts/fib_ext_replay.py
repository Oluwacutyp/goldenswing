"""Fib extension-target variants on the owner-method fib entries.

Reuses owner_method_replay.gen_triggers verbatim (entry construction
unchanged), filters kind=fib, keeps the population the original lane
simulated (simulate() not None), then swaps only the target.
Spread $0.24, point 0.001, Wilder ATR14 (M15), stop-first, timeout
96 M15 bars — all as the original lane.
"""
from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path

import numpy as np
from owner_method_replay import gen_triggers, load, session

from goldenswing.live.atr import atr_series
from goldenswing.playbooks.fib_extension import (
    excursions,
    extension_target,
    impulse_leg,
    simulate_ladder,
    structural_target,
    variant_stats,
)
from goldenswing.playbooks.owner_method import simulate, swings

VARIANTS = ["control", "ext1272", "ext1618", "structural", "ladder"]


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
    m15, m5 = load("M15"), load("M5")
    h = m15["high"].to_numpy(float)
    lo = m15["low"].to_numpy(float)
    c = m15["close"].to_numpy(float)
    o = m15["open"].to_numpy(float)
    atr = atr_series(h, lo, c)
    swing_list = swings(h, lo)

    trig, _bos = gen_triggers(m15, m5)
    fib = [t for t in trig if t.kind == "fib"]
    # Original population: triggers simulate() accepts, entry order.
    pop = [t for t in fib if simulate(m15, t) is not None]
    pop.sort(key=lambda t: t.index)
    print(f"fib triggers={len(fib)} population={len(pop)}", flush=True)
    if not pop:
        print("INCONCLUSIVE: no fib population to measure")
        return 3

    rows: dict[str, list[dict]] = {v: [] for v in VARIANTS}
    geo: dict[str, dict] = {}
    struct_available = []
    for t in pop:
        risk = abs(t.entry - t.stop)
        leg = impulse_leg(t)
        # zone consistency: lvl236 must match the recovered leg
        assert abs(t.zone[1] - (t.target - t.direction * 0.236 * leg)) \
            < 1e-6, (t.index, t.zone, leg)
        targets = {
            "control": t.target,
            "ext1272": extension_target(t, 1.272),
            "ext1618": extension_target(t, 1.618),
            "structural": structural_target(t, swing_list),
            # ladder blended target R = 50/50 of the two legs
            "ladder": 0.5 * t.target + 0.5 * extension_target(t, 1.618),
        }
        if targets["structural"] is not None:
            struct_available.append((t.index, t.direction))
        base = {"idx": t.index, "dir": t.direction,
                "time": str(m15["time"].iloc[t.index]),
                "session": session(m15["time"].iloc[t.index].hour),
                "risk_atr": risk / atr[t.index]}
        for v in VARIANTS:
            tgt = targets[v]
            if tgt is None:
                continue
            if v == "ladder":
                sim = simulate_ladder(h, lo, c, t,
                                      extension_target(t, 1.618),
                                      open_=o)
            else:
                sim = simulate(m15, replace(t, target=float(tgt)))
            if sim is None:
                continue
            mae, mfe = excursions(h, lo, t, sim["exit"])
            rows[v].append({
                **base, **sim, "mae_r": mae, "mfe_r": mfe,
                "tgt_r": abs(tgt - t.entry) / risk,
                "tgt_atr": abs(tgt - t.entry) / atr[t.index],
            })

    for v in VARIANTS:
        rs = rows[v]
        geo[v] = {
            "n": len(rs),
            "invalidation_ge_0.50atr_frac": round(float(np.mean(
                [x["risk_atr"] >= 0.50 for x in rs])), 3) if rs else None,
            "target_ge_1.00atr_frac": round(float(np.mean(
                [x["tgt_atr"] >= 1.00 for x in rs])), 3) if rs else None,
            "both_frac": round(float(np.mean(
                [(x["risk_atr"] >= 0.50) and (x["tgt_atr"] >= 1.00)
                 for x in rs])), 3) if rs else None,
            "median_risk_atr": round(float(np.median(
                [x["risk_atr"] for x in rs])), 3) if rs else None,
            "median_tgt_atr": round(float(np.median(
                [x["tgt_atr"] for x in rs])), 3) if rs else None,
        }

    def nonoverlap(rs):
        taken, until = [], -1
        for r in rs:
            if r["idx"] > until:
                taken.append(r)
                until = r["exit"]
        return variant_stats(taken)

    avail = set(struct_available)
    out = {
        "population": len(pop),
        "span": [str(m15["time"].iloc[pop[0].index]),
                 str(m15["time"].iloc[pop[-1].index])] if pop else [],
        "variants": {v: variant_stats(rows[v]) for v in VARIANTS},
        "geometry_floor": geo,
        "structural_available": len(struct_available),
        "control_on_structural_subset": variant_stats(
            [r for r in rows["control"] if (r["idx"], r["dir"]) in avail]),
        "nonoverlap": {v: {k: nonoverlap(rows[v])[k]
                           for k in ["n", "win", "exp", "pf",
                                     "median_tgt_r"]}
                       for v in VARIANTS},
        "ladder_legs_median_tgt_r": {
            "partial_at_extreme": round(float(np.median(
                [r["tgt_r"] for r in rows["control"]])), 3),
            "runner_1618": round(float(np.median(
                [r["tgt_r"] for r in rows["ext1618"]])), 3),
        },
    }
    print(json.dumps(out, indent=1, allow_nan=False))
    if args.out:
        Path(args.out).write_text(json.dumps(out, indent=1, allow_nan=False))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
