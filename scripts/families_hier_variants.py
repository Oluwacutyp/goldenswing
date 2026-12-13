"""Predeclared families hierarchy variants (declared before measuring).

Population: every candidate from the 13 family playbooks
(VOL 2 + TREND 2 + AUCTION 3 + REVERSION 2 + SESSION 4) on the real
export, native route frames: trigger frame = registry trigger clock,
formation frame threaded via set_formation exactly as the runner's
scheduled scan threads it (FORMATION_TF_UP ladders), set_htf_frame H4
where defined, set_formation_tf = trigger clock where defined.
Outcome = candidate outcome.r_net (playbook's own machinery).
Variants per playbook:
  base        all candidates
  hier        D1+H4 EMA200 bias aligned with candidate direction
              (bias at signal bar close, causal ffill)
  hier_ha     same with Heikin Ashi D1+H4 closes
  counter     D1+H4 EMA200 bias against direction
Wire rule for a NEW hierarchy earner: exp>0, both halves>0, n>=30,
exp>base exp. Family playbooks themselves stay registered regardless.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goldenswing.execution.playbook_registry import (
    AUCTION_SPECS,
    REVERSION_SPECS,
    SESSION_SPECS,
    TREND_SPECS,
    VOL_SPECS,
    trigger_tf_of,
)
from goldenswing.live.auction_value import FORMATION_TF_UP as UP_A
from goldenswing.live.mean_reversion import FORMATION_TF_UP as UP_R
from goldenswing.live.session_range import FORMATION_TF_UP as UP_S
from goldenswing.live.trend_momentum import FORMATION_TF_UP as UP_T
from goldenswing.playbooks import ob_definitions as obd
from goldenswing.playbooks.base import EngineContext


def summ(rs):
    rs = [float(r) for r in rs]
    if not rs:
        return {"n": 0}
    h = len(rs) // 2
    return {"n": len(rs), "exp": round(float(np.mean(rs)), 4),
            "total": round(float(np.sum(rs)), 2),
            "h1": round(float(np.mean(rs[:h])), 4) if h else None,
            "h2": round(float(np.mean(rs[h:])), 4) if h else None}


def ha_close(df):
    o, h, l, c = [df[x].to_numpy(float)
                  for x in ("open", "high", "low", "close")]
    hc = (o + h + l + c) / 4
    return pd.Series(hc, index=df.index)


def bias_series(frames, ha=False):
    out = {}
    for tf in ("D1", "H4"):
        df = frames[tf]
        close = ha_close(df) if ha else df["close"].astype(float)
        ema = close.ewm(span=200, adjust=False).mean()
        b = np.sign(close - ema)
        b.index = df.index
        out[tf] = b
    return out["D1"], out["H4"]


def main():
    raw = {tf: obd.load(tf)
           for tf in ("M5", "M15", "H1", "H4", "D1")}
    frames = {tf: df.set_index(pd.DatetimeIndex(df["time"]))
              for tf, df in raw.items()}
    d1, h4 = bias_series(frames)
    d1ha, h4ha = bias_series(frames, ha=True)

    def aligned(t, direction, d1s, h4s):
        return d1s.asof(t) == direction and h4s.asof(t) == direction

    results = {}
    specs = (VOL_SPECS + TREND_SPECS + AUCTION_SPECS
             + REVERSION_SPECS + SESSION_SPECS)
    for s in specs:
        trig = trigger_tf_of(s.name) or "H1"
        frame = frames[trig]
        pb = s.playbook_class()
        if hasattr(pb, "set_htf_frame"):
            pb.set_htf_frame(frames["H4"], "H4")
        if hasattr(pb, "set_formation_tf"):
            pb.set_formation_tf(trig)
        if hasattr(pb, "set_formation"):
            form_tf = (UP_T.get(trig) or UP_A.get(trig)
                       or UP_R.get(trig) or UP_S.get(trig))
            pb.set_formation(frames.get(form_tf), form_tf)
        ctx = EngineContext(df=frame, states=[], years=1.0,
                            instrument="XAUUSD")
        try:
            cands = pb.candidates(ctx)
        except Exception as e:  # noqa: BLE001
            results[s.name] = {"error": f"{type(e).__name__}: {e}"}
            print(s.name, results[s.name], flush=True)
            continue
        rows = []
        for cd in cands:
            t = frame.index[min(cd.signal_index, len(frame) - 1)]
            rows.append((cd.r_net, cd.direction, t))
        results[s.name] = {
            "trigger": trig,
            "base": summ([r for r, _, _ in rows]),
            "hier": summ([r for r, d, t in rows
                          if aligned(t, d, d1, h4)]),
            "hier_ha": summ([r for r, d, t in rows
                             if aligned(t, d, d1ha, h4ha)]),
            "counter": summ([r for r, d, t in rows
                             if aligned(t, -d, d1, h4)]),
        }
        print(s.name, results[s.name], flush=True)
    Path("/home/hatch/workspace/gs-families-verify/"
         "families_hier.json").write_text(json.dumps(results, indent=1))


if __name__ == "__main__":
    main()
