"""Predeclared variant replay for weakest playbooks (quality lane).

Variants declared before measuring (compose/sequence/HTF/session):
base, target2R, target3R, htf_aligned (H4 EMA200), session_london_ny,
confirm_close (close beyond entry-bar extreme within 3 bars),
retest_mid (limit at entry/invalidation midpoint, 24-bar fill window).
Stop-first, $0.24 spread cost as spread/risk, halves reported.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goldenswing.execution.friction_gate import assess_entry_friction
from goldenswing.execution.geometry_floor import assess_geometry
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.playbooks import ob_definitions as obd
from goldenswing.playbooks.base import EngineContext
from goldenswing.reader.reader import MarketReader

SPREAD=0.24
NAMES={"order_block"}

def summ(rs):
    rs=[float(r) for r in rs if r is not None]
    if not rs: return {"n":0}
    h=len(rs)//2
    return {"n":len(rs),"exp":round(float(np.mean(rs)),4),
            "total":round(float(np.sum(rs)),2),
            "h1":round(float(np.mean(rs[:h])),4) if h else None,
            "h2":round(float(np.mean(rs[h:])),4) if h else None}

def simulate(direction, entry, stop, inval, target_r, h,l,c, start, max_hold=96):
    risk=(entry-stop)*direction
    if risk<=0: return None
    target=entry+direction*target_r*risk
    for k in range(start+1, min(start+max_hold+1,len(c))):
        if direction==1 and c[k]<inval: return (c[k]-entry)/risk - SPREAD/risk
        if direction==-1 and c[k]>inval: return (entry-c[k])/risk - SPREAD/risk
        if direction==1:
            if l[k]<=stop: return -1.0-SPREAD/risk
            if h[k]>=target: return target_r-SPREAD/risk
        else:
            if h[k]>=stop: return -1.0-SPREAD/risk
            if l[k]<=target: return target_r-SPREAD/risk
    return None

def main():
    raw={tf:obd.load(tf) for tf in ("M15","H1","H4","D1")}
    frames={tf:df.set_index(pd.DatetimeIndex(df["time"])) for tf,df in raw.items()}
    h1=frames["H1"];  _o,h,l,c=[h1[x].to_numpy(float) for x in ("open","high","low","close")]
    times=h1.index
    h4=frames["H4"].copy()
    h4["ema200"]=h4["close"].ewm(span=200,adjust=False).mean()
    states=MarketReader().read(h1)
    months=(raw["M15"]["time"].iloc[-1]-raw["M15"]["time"].iloc[0]).days/30.44
    out={}
    for spec in PLAYBOOK_REGISTRY:
        if spec.name not in NAMES: continue
        pb=spec.playbook_class()
        ctx=EngineContext(df=h1,states=states,years=months/12,instrument="XAUUSD")
        cands=pb.candidates(ctx)
        V={k:[] for k in ("base","target2R","target3R","htf_aligned","session","confirm_close","retest_mid","long_only","short_only")}
        for cand in cands:
            sig=cand.outcome.signal
            try: ok,_=pb.check_context(cand,ctx)
            except Exception:  # noqa: BLE001
                ok=False
            entry=sig.entry_ref or (sum(sig.entry_zone)/2 if sig.entry_zone else 0)
            geo=assess_geometry(entry=entry,invalidation=sig.invalidation,targets=sig.targets,direction=sig.direction,atr=sig.atr)
            fric=assess_entry_friction(entry=entry,stop=sig.broker_stop or sig.invalidation,spread_price=SPREAD)
            if not (ok and cand.base_score>=pb.live_threshold and not geo.refused and not getattr(fric,"refused",False)): continue
            idx=cand.entry_index; d=sig.direction; stop=sig.broker_stop or sig.invalidation; inval=sig.invalidation
            V["base"].append(cand.r_net)
            V["target2R"].append(simulate(d,entry,stop,inval,2.0,h,l,c,idx))
            V["target3R"].append(simulate(d,entry,stop,inval,3.0,h,l,c,idx))
            t=times[idx]
            h4row=h4[h4.index<=t]
            if len(h4row) and ((h4row["close"].iloc[-1]>h4row["ema200"].iloc[-1])==(d==1)):
                V["htf_aligned"].append(cand.r_net)
            if 7<=t.hour<21: V["session"].append(cand.r_net)
            V["long_only" if d==1 else "short_only"].append(cand.r_net)
            # confirm: close beyond entry bar extreme within 3 bars
            for k in range(idx+1,min(idx+4,len(c))):
                if (d==1 and c[k]>h[idx]) or (d==-1 and c[k]<l[idx]):
                    V["confirm_close"].append(simulate(d,c[k],stop,inval,1.5,h,l,c,k)); break
            # retest midpoint limit
            mid=(entry+inval)/2
            for k in range(idx+1,min(idx+25,len(c))):
                if (d==1 and c[k]<inval) or (d==-1 and c[k]>inval): break
                if (d==1 and l[k]<=mid) or (d==-1 and h[k]>=mid):
                    V["retest_mid"].append(simulate(d,mid,stop,inval,1.5,h,l,c,k)); break
        out[spec.name]={k:summ(v) for k,v in V.items()}
        print(spec.name, json.dumps(out[spec.name]), flush=True)
    Path("/home/hatch/workspace/gs-playbook-quality-verify/variants.json").write_text(json.dumps(out,indent=2))
if __name__=="__main__": main()
