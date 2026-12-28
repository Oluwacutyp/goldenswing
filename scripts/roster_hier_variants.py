"""Predeclared roster hierarchy variants (declared before measuring).

Population: every candidate from the 16 ROSTER_SPECS playbooks on the
real export, native route frames (H1 roster on H1; range family on the
H1 timebase per _run_range_family; narrative stack-threaded on the
live-capped window FRAME_CAPS, its batch scan being bar-by-bar).
Outcome = candidate outcome.r_net (playbook's own machinery, replay-
parity spread charged in common.simulate_exit). Rows name
the candidate producer charge proven per population from
the precharged stamp; legacy rows unnamed: re-run.
Variants per playbook:
  base        all candidates
  hier        D1+H4 EMA200 bias aligned with candidate direction
              (bias at signal bar close, causal ffill)
  hier_ha     same with Heikin Ashi D1+H4 closes
  counter     D1+H4 EMA200 bias against direction
Wire rule for a NEW hierarchy earner: exp>0, both halves>0, n>=30,
exp>base exp. Roster playbooks themselves stay registered regardless.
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

from goldenswing.execution.playbook_registry import ROSTER_SPECS
from goldenswing.playbooks import ob_definitions as obd
from goldenswing.playbooks.base import EngineContext
from goldenswing.reader.reader import MarketReader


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
    hc=(o+h+l+c)/4; ho=np.empty_like(hc); ho[0]=(o[0]+c[0])/2
    for i in range(1,len(hc)): ho[i]=(ho[i-1]+hc[i-1])/2
    return pd.Series(hc,index=df.index)

def bias_series(frames, ha=False):
    out=None
    for tf in ("D1","H4"):
        df=frames[tf]
        close=ha_close(df) if ha else df["close"].astype(float)
        ema=close.ewm(span=200,adjust=False).mean()
        b=np.sign(close-ema)
        b.index=df.index
        b=b.shift(1)  # asof(open) = last CLOSED HTF bar
        out=b if out is None else out
        if tf=="H4": h4=b
        else: d1=b
    return d1,h4

def main():
    raw={tf:obd.load(tf) for tf in ("M5","M15","H1","H4","D1")}
    frames={tf:df.set_index(pd.DatetimeIndex(df["time"])) for tf,df in raw.items()}
    h1=frames["H1"]; states=MarketReader().read(h1)
    ctx=EngineContext(df=h1,states=states,years=1.0,instrument="XAUUSD")
    d1,h4=bias_series(frames); d1ha,h4ha=bias_series(frames,ha=True)
    def aligned(sig_time,direction,d1s,h4s):
        b1=d1s.asof(sig_time); b4=h4s.asof(sig_time)
        return (b1==direction) and (b4==direction)
    results={}
    for s in ROSTER_SPECS:
        pb=s.playbook_class()
        if hasattr(pb,"set_stack_frames"): pb.set_stack_frames(frames)
        if hasattr(pb,"set_h4_frame"): pb.set_h4_frame(frames["H4"])
        use_ctx=ctx
        if s.name=="narrative":
            from goldenswing.live.hierarchy import FRAME_CAPS
            cap={tf:f.tail(FRAME_CAPS[tf]) for tf,f in frames.items()}
            if hasattr(pb,"set_stack_frames"): pb.set_stack_frames(cap)
            ch1=cap["H1"]
            use_ctx=EngineContext(df=ch1,states=MarketReader().read(ch1),years=1.0,instrument="XAUUSD")
        try: cands=pb.candidates(use_ctx)
        except Exception as e:  # noqa: BLE001
            results[s.name]={"error":f"{type(e).__name__}: {e}"}; continue
        rows=[]; dropped=0
        for cd in cands:
            if (not _idx_ok(cd.signal_index,len(use_ctx.df))
                    or not _dir_ok(cd.direction)):
                dropped+=1; continue
            t=use_ctx.df.index[int(cd.signal_index)]
            rows.append((cd.r_net,cd.direction,t,cd.outcome))
        _seen=set(); rows=[r for r in rows if not (r[:3] in _seen or _seen.add(r[:3]))]
        results[s.name]={
          "dropped_out_of_range":dropped,
          "base":cand_summ([(r,oc) for r,_,_,oc in rows],s.name),
          "hier":cand_summ([(r,oc) for r,d,t,oc in rows if aligned(t,d,d1,h4)],s.name),
          "hier_ha":cand_summ([(r,oc) for r,d,t,oc in rows if aligned(t,d,d1ha,h4ha)],s.name),
          "counter":cand_summ([(r,oc) for r,d,t,oc in rows if aligned(t,-d,d1,h4)],s.name),
        }
        print(s.name,results[s.name],flush=True)
    if not sum(v.get("base", {}).get("n", 0) for v in results.values() if isinstance(v, dict)):
        print("INCONCLUSIVE: zero measured sample — "
              "report not overwritten")
        return 3
    if Path("/home/hatch/workspace/gs-roster-verify/roster_hier.json").is_symlink() or Path("/home/hatch/workspace/gs-roster-verify/roster_hier.json").parent.is_symlink() or (Path("/home/hatch/workspace/gs-roster-verify/roster_hier.json").exists() and not Path("/home/hatch/workspace/gs-roster-verify/roster_hier.json").is_file()):
        raise SystemExit("refusing symlinked report path")
    if Path("/home/hatch/workspace/gs-roster-verify/roster_hier.json").is_symlink() or Path("/home/hatch/workspace/gs-roster-verify/roster_hier.json").parent.is_symlink() or (Path("/home/hatch/workspace/gs-roster-verify/roster_hier.json").exists() and not Path("/home/hatch/workspace/gs-roster-verify/roster_hier.json").is_file()):
        raise SystemExit("refusing symlinked report path")
    Path("/home/hatch/workspace/gs-roster-verify/roster_hier.json").write_text(json.dumps(results,indent=1, allow_nan=False), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: roster_hier_variants.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: roster_hier_variants.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
