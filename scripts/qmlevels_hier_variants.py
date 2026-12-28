"""Predeclared QM/levels hierarchy variants (declared before measuring).

Population: candidates from the 6 QM/levels bespoke native playbooks
(qm_m5 M5, qm_m15 M15, qm_m15_daily M15+D1 bias as route threads it,
qm_d1 D1, levels_h4_sup_buy M15+H4 formation, levels_qm M15+H4)
on the real export, native frames/threading exactly as runner routes.
Outcome = candidate outcome.r_net (own machinery, spread charged).
Rows name the candidate producer charge proven per population
from the precharged stamp; legacy rows unnamed: re-run.
Variants per playbook:
  base        all candidates
  hier        D1+H4 EMA200 bias aligned with direction (causal asof
              signal bar; for qm_d1 the D1 leg is its own clock)
  hier_ha     same, Heikin Ashi D1+H4 closes
  counter     D1+H4 EMA200 bias against direction
Wire rule for a NEW hierarchy earner: exp>0, both halves>0, n>=30,
exp>base exp. Bespoke playbooks stay registered regardless.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from spread_naming import (candidate_named_row,
                           candidate_outcomes_for)
from math import isfinite as _isfinite

from goldenswing.playbooks import ob_definitions as obd
from goldenswing.playbooks.base import EngineContext
from goldenswing.playbooks.levels_h4 import LevelsH4SupBuyPlaybook
from goldenswing.playbooks.levels_qm import LevelsQMPlaybook
from goldenswing.playbooks.qm_d1 import QMD1Playbook
from goldenswing.playbooks.qm_m5 import QMM5Playbook
from goldenswing.playbooks.qm_m15 import QMM15Playbook
from goldenswing.playbooks.qm_m15_daily import d1_bias_from_frame


def _finite_rs(rs):
    """(clean, nonfinite, censored): finite numeric R only.

    bool/str/NaN/inf/lying subclasses are dropped and counted,
    never coerced into expectancy or PF; None (invalid/timeout
    simulate) is censored, counted, never silently vanished
    from the denominator story.  |R|>1e6 is corrupt.
    """
    clean, nonfinite, censored = [], 0, 0
    for r in rs or []:
        if r is None:
            censored += 1
            continue
        v = _fin(r)
        if v is None or abs(v) > 1e6:
            nonfinite += 1
            continue
        clean.append(v)
    return clean, nonfinite, censored


def _fin(x):
    """Finite float or None; exact plain/numpy numbers only — a
    float subclass lies through __float__ (stored -5 claims
    +999) and can flip between check and use (scripts7c)."""
    if type(x).__module__ not in ("builtins", "numpy") \
            or type(x).__name__ not in (
                "int", "float", "int64", "int32",
                "float64", "float32"):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if _isfinite(v) else None


def _dir_ok(d):
    return (type(d).__module__ in ("builtins", "numpy") and type(d).__name__ in ("int", "int64", "int32")) and int(d) in (1, -1)


def _idx_ok(i, n):
    return ((type(i).__module__ in ("builtins", "numpy") and type(i).__name__ in ("int", "int64", "int32"))
            and 0 <= int(i) < n)

def summ(rs):
    rs, _nf, _cen = _finite_rs(rs)
    if not rs: return {"n": 0, "nonfinite": _nf, "censored": _cen}
    h=len(rs)//2
    return {"n": len(rs), "nonfinite": _nf, "censored": _cen,"exp":round(float(np.mean(rs)),4),
            "total":round(float(np.sum(rs)),2),
            "h1":round(float(np.mean(rs[:h])),4) if h else None,
            "h2":round(float(np.mean(rs[h:])),4) if h else None}
def cand_summ(pairs, pb_name):
    """summ() row naming the candidate producer charge
    proven from the exact outcomes summarized."""
    rs = [r for r, _oc in pairs]
    return candidate_named_row(
        summ(rs),
        candidate_outcomes_for(rs, [oc for _r, oc in pairs]), overlap=("candidate_pool_producer_spacing_v1", "per_playbook"),
        pool_playbooks={pb_name: len(pairs)})


def ha_close(df):
    o,h,l,c=[df[x].to_numpy(float) for x in ("open","high","low","close")]
    return pd.Series((o+h+l+c)/4,index=df.index)
def bias(df,ha=False):
    close=ha_close(df) if ha else df["close"].astype(float)
    # shift: asof(bar open) must read the last CLOSED bar
    return np.sign(close-close.ewm(span=200,adjust=False).mean()).shift(1)
def main():
    raw={tf:obd.load(tf) for tf in ("M5","M15","H4","D1")}
    F={tf:df.set_index(pd.DatetimeIndex(df["time"])) for tf,df in raw.items()}
    d1,h4=bias(F["D1"]),bias(F["H4"]); d1ha,h4ha=bias(F["D1"],1),bias(F["H4"],1)
    def aligned(t,d,a,b): return a.asof(t)==d and b.asof(t)==d
    jobs=[]
    jobs.append(("qm_m5",QMM5Playbook(),"M5"))
    jobs.append(("qm_m15",QMM15Playbook(),"M15"))
    # qm_m15_daily population is CAUSAL: qm_m15 candidates kept only
    # where the D1 EMA100 bias known at the touch (D1 frame truncated
    # to bars opened by then; slope reads completed days) agrees.
    # Threading today's bias over history would be lookahead.
    jobs.append(("qm_m15_daily",QMM15Playbook(),"M15"))
    jobs.append(("qm_d1",QMD1Playbook(),"D1"))
    pb=LevelsH4SupBuyPlaybook(); pb.set_formation(F["H4"],"H4")
    jobs.append(("levels_h4_sup_buy",pb,"M15"))
    pb=LevelsQMPlaybook(); pb.set_h4_frame(F["H4"])
    jobs.append(("levels_qm",pb,"M15"))
    results={}
    for name,pb,clock in jobs:
        df=F[clock]
        ctx=EngineContext(df=df,states=[],years=1.0,instrument="XAUUSD")
        try: cands=pb.candidates(ctx)
        except Exception as e:  # noqa: BLE001
            results[name]={"error":f"{type(e).__name__}: {e}"}; print(name,results[name],flush=True); continue
        rows=[(cd.r_net,cd.direction,df.index[int(cd.signal_index)],
               _fin(cd.r_net) is not None,cd.outcome) for cd in cands
              if _idx_ok(cd.signal_index,len(df))
              and _dir_ok(cd.direction)]
        _seen=set(); rows=[r for r in rows if not (r[:4] in _seen or _seen.add(r[:4]))]
        dropped=len(cands)-len(rows)
        if name=="qm_m15_daily":
            d1f=F["D1"]
            bias_at=[d1_bias_from_frame(d1f.iloc[:i+1]) for i in range(len(d1f))]
            # bias_at[i] reads D1 bar i whole; known only at its
            # close, so shift before asof(touch time).
            bser=pd.Series(bias_at,index=d1f.index).shift(1)
            rows=[r for r in rows if bser.asof(r[2])==r[1]]
        results[name]={
          "dropped_out_of_range":dropped,
          "base":cand_summ([(r,oc) for r,_,_,_,oc in rows],name),
          "hier":cand_summ([(r,oc) for r,d,t,_,oc in rows if aligned(t,d,d1,h4)],name),
          "hier_ha":cand_summ([(r,oc) for r,d,t,_,oc in rows if aligned(t,d,d1ha,h4ha)],name),
          "counter":cand_summ([(r,oc) for r,d,t,_,oc in rows if aligned(t,-d,d1,h4)],name),
          "nonfinite":sum(1 for r in rows if not r[3]),
          "dirs":{str(k):int(v) for k,v in pd.Series([d for _,d,_,_,_ in rows]).value_counts().items()} if rows else {},
        }
        print(name,results[name],flush=True)
    if not sum(v.get("base", {}).get("n", 0) for v in results.values() if isinstance(v, dict)):
        print("INCONCLUSIVE: zero measured sample — "
              "report not overwritten")
        return 3
    if Path("/home/hatch/workspace/gs-qmlevels-verify/qmlevels_hier.json").is_symlink() or Path("/home/hatch/workspace/gs-qmlevels-verify/qmlevels_hier.json").parent.is_symlink() or (Path("/home/hatch/workspace/gs-qmlevels-verify/qmlevels_hier.json").exists() and not Path("/home/hatch/workspace/gs-qmlevels-verify/qmlevels_hier.json").is_file()):
        raise SystemExit("refusing symlinked report path")
    if Path("/home/hatch/workspace/gs-qmlevels-verify/qmlevels_hier.json").is_symlink() or Path("/home/hatch/workspace/gs-qmlevels-verify/qmlevels_hier.json").parent.is_symlink() or (Path("/home/hatch/workspace/gs-qmlevels-verify/qmlevels_hier.json").exists() and not Path("/home/hatch/workspace/gs-qmlevels-verify/qmlevels_hier.json").is_file()):
        raise SystemExit("refusing symlinked report path")
    Path("/home/hatch/workspace/gs-qmlevels-verify/qmlevels_hier.json").write_text(json.dumps(results,indent=1, allow_nan=False), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: qmlevels_hier_variants.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: qmlevels_hier_variants.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
