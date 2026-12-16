"""Rescued-population expectancy for the funnel seam lane.

On the real MT5 export (ob_definitions.load, $0.24 spread in the
candidate outcomes' cost model), for the playbooks the seam
replay saw refused at the desk / r_floor, measure candidate
expectancy (r_net, halves) split by:
- all gate-passing candidates (context+score+geometry+friction,
  the strictness funnel definition);
- first-target R < 1.50 (the r_floor-refused shape) vs >= 1.50,
  net of half-spread on entry and target distance.

Usage: python scripts/funnel_seam_expectancy.py [--out PATH]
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

from goldenswing.execution.friction_gate import assess_entry_friction
from goldenswing.execution.geometry_floor import assess_geometry
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.playbooks import ob_definitions as obd
from goldenswing.playbooks.base import EngineContext
from goldenswing.reader.reader import MarketReader

SPREAD = 0.24
NAMES = {"owner_shape", "sweep_reversal", "v_reversal",
         "retracement_trap", "inversion", "fvg_limit"}


def _indexed(df):
    return df.set_index(pd.DatetimeIndex(df["time"]))



from math import isfinite as _isfinite


def _finite_rs(rs):
    """(clean, nonfinite, censored): finite numeric R only.

    bool/str/NaN/inf are dropped and counted, never coerced into
    expectancy or PF; None (invalid/timeout simulate) is censored,
    counted, never silently vanished from the denominator story.
    """
    clean, nonfinite, censored = [], 0, 0
    for r in rs or []:
        if r is None:
            censored += 1
            continue
        if isinstance(r, (bool, str)) or type(r).__name__ == "bool_":
            nonfinite += 1
            continue
        try:
            v = float(r)
        except (TypeError, ValueError):
            nonfinite += 1
            continue
        if not _isfinite(v) or abs(v) > 1e6:
            # |R|>1e6 is corrupt, not expectancy; it also
            # overflowed total/PF to inf in JSON reports.
            nonfinite += 1
            continue
        clean.append(v)
    return clean, nonfinite, censored


def _fin(x):
    """Finite float or None; bool/str never coerced."""
    if isinstance(x, (bool, str)) or type(x).__name__ == "bool_":
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if _isfinite(v) else None


def _dir_ok(d):
    return type(d).__name__ in ("int", "int64", "int32") and int(d) in (1, -1)


def _idx_ok(i, n):
    return (type(i).__name__ in ("int", "int64", "int32")
            and 0 <= int(i) < n)

def _summ(rs):
    rs, _nf, _cen = _finite_rs(rs)
    if not rs:
        return {"n": 0, "nonfinite": _nf, "censored": _cen}
    h = len(rs) // 2
    return {"n": len(rs), "nonfinite": _nf, "censored": _cen, "exp_r": round(float(np.mean(rs)), 4),
            "total_r": round(float(np.sum(rs)), 2),
            "h1_exp": round(float(np.mean(rs[:h])), 4) if h else None,
            "h2_exp": round(float(np.mean(rs[h:])), 4) if h else None,
            "win_rate": round(float(np.mean(
                [r > 0 for r in rs])), 3)}



def _net_r_bucket(entry, direction, target, risk):
    """'low_r'/'high_r' by first-target net R, or None when the
    geometry is degenerate (NaN target must not read high_r)."""
    if (_fin(entry) is None or _fin(target) is None
            or _fin(risk) is None or not float(risk) > 0
            or not _dir_ok(direction)):
        return None
    net_r = ((float(target) - float(entry)) * int(direction)
             - SPREAD / 2.0) / (float(risk) + SPREAD / 2.0)
    if _fin(net_r) is None:
        return None
    return "low_r" if net_r < 1.50 else "high_r"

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
    raw = {tf: obd.load(tf) for tf in ("M5", "M15", "H1", "H4", "D1")}
    frames = {tf: _indexed(df) for tf, df in raw.items()}
    span_days = (raw["M15"]["time"].iloc[-1]
                 - raw["M15"]["time"].iloc[0]).days
    months = span_days / 30.44
    states = {"M5": [], "D1": []}
    for tf in ("H1", "H4", "M15"):
        states[tf] = MarketReader().read(frames[tf])
    out = {"months": round(months, 2), "spread": SPREAD,
           "playbooks": {}}
    for spec in PLAYBOOK_REGISTRY:
        if spec.name not in NAMES:
            continue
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
                            years=months / 12.0, instrument="XAUUSD")
        try:
            cands = pb.candidates(ctx)
        except Exception as exc:  # noqa: BLE001
            out["playbooks"][spec.name] = {
                "error": f"{type(exc).__name__}: {exc}"[:160]}
            continue
        gate, low_r, high_r = [], [], []
        for c in cands:
            sig = c.outcome.signal
            try:
                ok_ctx, _ = pb.check_context(c, ctx)
            except Exception:  # noqa: BLE001
                ok_ctx = False
            entry = sig.entry_ref or (
                sum(sig.entry_zone) / 2.0 if sig.entry_zone else 0.0)
            geo = assess_geometry(
                entry=entry, invalidation=sig.invalidation,
                targets=sig.targets, direction=sig.direction,
                atr=sig.atr)
            fric = assess_entry_friction(
                entry=entry, stop=sig.broker_stop or sig.invalidation,
                spread_price=SPREAD)
            if not (ok_ctx and c.base_score >= pb.live_threshold
                    and not geo.refused
                    and not getattr(fric, "refused", False)):
                continue
            gate.append(c.r_net)
            targets = [float(t) for t in (sig.targets or [])
                       if _fin(t) is not None]
            risk = (abs(float(entry) - float(sig.invalidation))
                    if _fin(entry) is not None
                    and _fin(sig.invalidation) is not None else 0.0)
            bucket = (_net_r_bucket(entry, sig.direction,
                                    targets[0], risk)
                      if targets else None)
            if bucket == "low_r":
                low_r.append(c.r_net)
            elif bucket == "high_r":
                high_r.append(c.r_net)
        row = {"candidates": len(cands),
               "gate_passing": _summ(gate),
               "gate_passing_per_month": round(len(gate) / months, 2),
               "first_target_below_1p5r": _summ(low_r),
               "first_target_at_least_1p5r": _summ(high_r)}
        out["playbooks"][spec.name] = row
        print(spec.name, json.dumps(row, allow_nan=False), flush=True)
    if args.out:
        Path(args.out).write_text(json.dumps(out, indent=2, allow_nan=False))
        print("wrote", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
