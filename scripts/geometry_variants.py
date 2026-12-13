"""Geometry/friction floor variants (predeclared 2026-12-12).

Declared BEFORE measuring. Population: every registry playbook's
candidates on the real MT5 export, context+score gate only (the
geometry/friction floors are the variable), outcome r_net as the
candidate carries it ($0.24 spread cost model), halves by order.

Variants (inv_floor, tgt_floor) in ATR units, tgt = NEAREST target
ahead: current (0.50,1.00), loose (0.40,0.80), tight-inv
(0.75,1.00), tight-tgt (0.50,1.50), tight-both (0.60,1.25).
Wire rule: a variant replaces current only if pooled expectancy
AND total R both beat current with both halves positive.
Also measured: inv_x / tgt_x buckets, friction-ratio buckets
(spread / broker stop), target-separation (min gap between
declared targets in R), first-vs-nearest target discrepancy.
"""
from __future__ import annotations

import argparse
import inspect
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.playbooks import ob_definitions as obd
from goldenswing.playbooks.base import EngineContext
from goldenswing.reader.reader import MarketReader

SPREAD = 0.24
VARIANTS = {"current_0.50_1.00": (0.50, 1.00),
            "loose_0.40_0.80": (0.40, 0.80),
            "tight_inv_0.75_1.00": (0.75, 1.00),
            "tight_tgt_0.50_1.50": (0.50, 1.50),
            "tight_both_0.60_1.25": (0.60, 1.25)}


def _summ(rs):
    rs = [float(r) for r in rs if r is not None]
    if not rs:
        return {"n": 0}
    h = len(rs) // 2
    return {"n": len(rs), "exp_r": round(float(np.mean(rs)), 4),
            "total_r": round(float(np.sum(rs)), 2),
            "h1": round(float(np.mean(rs[:h])), 4) if h else None,
            "h2": round(float(np.mean(rs[h:])), 4) if h else None}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    raw = {tf: obd.load(tf) for tf in ("M5", "M15", "H1", "H4", "D1")}
    frames = {tf: df.set_index(pd.DatetimeIndex(df["time"]))
              for tf, df in raw.items()}
    states = {"M5": [], "D1": []}
    for tf in ("H1", "H4", "M15"):
        states[tf] = MarketReader().read(frames[tf])
    rows = []
    errors = {}
    for spec in PLAYBOOK_REGISTRY:
        pb = spec.playbook_class()
        if hasattr(pb, "set_frames"):
            params = inspect.signature(pb.set_frames).parameters
            kw = {}
            for tf in ("M5", "M15", "H1", "H4", "D1"):
                for key in (f"{tf.lower()}_df", tf.lower()):
                    if key in params:
                        kw[key] = frames[tf]
            pb.set_frames(**kw)
        clock = spec.native_tf
        if hasattr(pb, "set_formation") and spec.trigger_tf:
            clock = spec.trigger_tf
            if hasattr(pb, "set_formation_tf"):
                pb.set_formation_tf(clock)
            pb.set_formation(frames[spec.native_tf], spec.native_tf)
        if hasattr(pb, "set_h4_frame"):
            pb.set_h4_frame(frames["H4"])
        ctx = EngineContext(df=frames[clock], states=states[clock],
                            years=1.0, instrument="XAUUSD")
        try:
            cands = pb.candidates(ctx)
        except Exception as exc:  # noqa: BLE001
            errors[spec.name] = f"{type(exc).__name__}: {exc}"[:120]
            continue
        for c in cands:
            sig = c.outcome.signal
            try:
                ok_ctx, _ = pb.check_context(c, ctx)
            except Exception:  # noqa: BLE001
                ok_ctx = False
            if not (ok_ctx and c.base_score >= pb.live_threshold):
                continue
            entry = sig.entry_ref or (
                sum(sig.entry_zone) / 2.0 if sig.entry_zone else 0.0)
            atr = float(sig.atr or 0.0)
            if not entry or atr <= 0:
                continue
            d = int(sig.direction)
            inv_x = (entry - sig.invalidation) * d / atr
            tgts = [float(t) for t in (sig.targets or [])]
            ahead = sorted((t - entry) * d for t in tgts
                            if (t - entry) * d > 0)
            tgt_x = ahead[0] / atr if ahead else None
            first_x = ((tgts[0] - entry) * d / atr) if tgts else None
            stop = sig.broker_stop or sig.invalidation
            fric = SPREAD / abs(entry - stop) if entry != stop else None
            risk = abs(entry - sig.invalidation)
            gaps = ([(ahead[i + 1] - ahead[i]) / risk
                     for i in range(len(ahead) - 1)]
                    if risk > 0 and len(ahead) > 1 else [])
            rows.append({"pb": spec.name, "r": c.r_net,
                         "inv_x": inv_x, "tgt_x": tgt_x,
                         "first_x": first_x, "fric": fric,
                         "min_gap_r": min(gaps) if gaps else None})
        print(spec.name, len(rows), flush=True)
    out = {"population": len(rows), "errors": errors, "variants": {}}
    for name, (inv_f, tgt_f) in VARIANTS.items():
        sel = [r["r"] for r in rows if r["inv_x"] >= inv_f
               and (r["tgt_x"] is None or r["tgt_x"] >= tgt_f)
               and (r["fric"] is None or r["fric"] <= 0.10)]
        out["variants"][name] = _summ(sel)
    base = [r for r in rows if r["inv_x"] >= 0.50
            and (r["tgt_x"] is None or r["tgt_x"] >= 1.00)]
    out["inv_buckets"] = {
        b: _summ([r["r"] for r in rows
                  if lo <= r["inv_x"] < hi
                  and (r["tgt_x"] is None or r["tgt_x"] >= 1.00)])
        for b, lo, hi in [("<0.30", -9, 0.30), ("0.30-0.50", 0.30, 0.50),
                          ("0.50-0.75", 0.50, 0.75),
                          ("0.75-1.00", 0.75, 1.00), (">=1.00", 1.00, 99)]}
    out["tgt_buckets"] = {
        b: _summ([r["r"] for r in rows if r["inv_x"] >= 0.50
                  and r["tgt_x"] is not None and lo <= r["tgt_x"] < hi])
        for b, lo, hi in [("<0.80", 0, 0.80), ("0.80-1.00", 0.80, 1.00),
                          ("1.00-1.50", 1.00, 1.50),
                          ("1.50-2.50", 1.50, 2.50), (">=2.50", 2.50, 99)]}
    out["fric_buckets"] = {
        b: _summ([r["r"] for r in base if r["fric"] is not None
                  and lo <= r["fric"] < hi])
        for b, lo, hi in [("<=0.05", 0, 0.05), ("0.05-0.10", 0.05, 0.10),
                          ("0.10-0.20", 0.10, 0.20), (">0.20", 0.20, 99)]}
    out["separation"] = {
        "min_gap_lt_1r": _summ([r["r"] for r in base
                                if r["min_gap_r"] is not None
                                and r["min_gap_r"] < 1.0]),
        "min_gap_ge_1r": _summ([r["r"] for r in base
                                if r["min_gap_r"] is not None
                                and r["min_gap_r"] >= 1.0]),
        "single_target": _summ([r["r"] for r in base
                                if r["min_gap_r"] is None])}
    disc = [r for r in rows if r["first_x"] is not None
            and r["tgt_x"] is not None
            and abs(r["first_x"] - r["tgt_x"]) > 1e-9]
    out["first_vs_nearest"] = {
        "discrepant": len(disc),
        "first_passes_nearest_fails": len(
            [r for r in disc if r["first_x"] >= 1.00 > r["tgt_x"]]),
        "by_pb": {}}
    for r in disc:
        out["first_vs_nearest"]["by_pb"][r["pb"]] = (
            out["first_vs_nearest"]["by_pb"].get(r["pb"], 0) + 1)
    print(json.dumps(out, indent=2))
    if args.out:
        Path(args.out).write_text(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
