"""Invalidation-floor declared measurement (predeclared 2026-12-12).

Declared BEFORE measuring, per geometry lane record: inv 0.30-0.50
bucket measured +0.540R (n=173) and inv<0.30 catastrophic, but
inv-only loosening was not predeclared there, so floors stayed.
This lane declares it now; no bucket curve-fitting beyond these.

Variants (inv_floor, tgt_floor=1.00 fixed): current 0.50, 0.40,
0.35, 0.30. Population identical to geometry_variants.py: every
registry playbook's candidates on the real MT5 export,
context+score gate only, friction <=0.10, outcome r_net ($0.24
spread), halves by order, tgt = nearest target ahead.

Wire rule (predeclared): a variant replaces current only if
pooled expectancy AND total R both beat current, both halves
positive, AND the admitted population (inv in [floor, 0.50))
is positive in both halves. If several pass, wire the loosest
passing floor. Otherwise floors unchanged.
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
TGT_FLOOR = 1.00
VARIANTS = {"current_0.50": 0.50, "inv_0.40": 0.40,
            "inv_0.35": 0.35, "inv_0.30": 0.30}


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
            stop = sig.broker_stop or sig.invalidation
            fric = SPREAD / abs(entry - stop) if entry != stop else None
            rows.append({"pb": spec.name, "r": c.r_net,
                         "inv_x": inv_x, "tgt_x": tgt_x,
                         "fric": fric})
        print(spec.name, len(rows), flush=True)

    def sel(inv_f):
        return [r for r in rows if r["inv_x"] >= inv_f
                and (r["tgt_x"] is None or r["tgt_x"] >= TGT_FLOOR)
                and (r["fric"] is None or r["fric"] <= 0.10)]

    out = {"population": len(rows), "errors": errors, "variants": {}}
    cur = _summ([r["r"] for r in sel(0.50)])
    for name, inv_f in VARIANTS.items():
        s = _summ([r["r"] for r in sel(inv_f)])
        admitted = _summ([r["r"] for r in sel(inv_f)
                          if r["inv_x"] < 0.50])
        s["admitted"] = admitted
        s["passes"] = bool(
            inv_f < 0.50 and s["exp_r"] > cur["exp_r"]
            and s["total_r"] > cur["total_r"]
            and s["h1"] > 0 and s["h2"] > 0
            and admitted.get("h1", 0) > 0
            and admitted.get("h2", 0) > 0)
        out["variants"][name] = s
    passing = [f for f in (0.30, 0.35, 0.40)
               if out["variants"][f"inv_{f:.2f}"]["passes"]]
    out["wire_floor"] = min(passing) if passing else 0.50
    print(json.dumps(out, indent=2))
    if args.out:
        Path(args.out).write_text(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
