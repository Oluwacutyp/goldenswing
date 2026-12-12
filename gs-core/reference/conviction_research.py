"""Conviction research on the intraday desk (2y M15 gold, fresh break + D1/H4 anchor, 2R target, BE at +1R).
Q1  Is a fixed 12h time stop right, or should a trade live while its THESIS is valid?
Q2  After a stop-out, does re-entering (when the thesis survived) have positive expectancy?
Thesis invalid  = anchor flips, or H1 bias flips against the trade, or a real close beyond the stop zone.
Costs 0.35pt/trade. SL assumed first on ties. Entry = next bar open."""
import desk_backtest as B
import numpy as np

o,h,l,c,atr,mom,lph,lpl,b1,b4,bd,rp1,N,COST = B.o,B.h,B.l,B.c,B.atr,B.mom,B.lph,B.lpl,B.b1,B.b4,B.bd,B.rp1,B.N,B.COST

def anchor_ok(k,d): return bd[k]*b4[k]>0 and abs(bd[k])>0.15 and abs(b4[k])>0.15 and np.sign(bd[k])==d
def signal(t):
    if not np.isfinite(atr[t]) or np.isnan(lph[t]) or np.isnan(lpl[t]): return None
    up=c[t]>lph[t]; dn=(not up) and c[t]<lpl[t]; d=1 if up else (-1 if dn else 0)
    if d==0: return None
    if (c[t-1]>lph[t]) if d>0 else (c[t-1]<lpl[t]): return None      # fresh break only
    if not anchor_ok(t,d): return None
    if not (b1[t]*d>=0.1 and mom[t]*d>0): return None
    if (d>0 and not rp1[t]<0.85) or (d<0 and not rp1[t]>0.15): return None
    swing=lpl[t] if d>0 else lph[t]; a=atr[t]; price=c[t]
    sl=(swing-0.15*a if swing<price else price-1.5*a) if d>0 else (swing+0.15*a if swing>price else price+1.5*a)
    dist=abs(price-sl)
    if dist>3.5*a: return None
    if dist<1.2*a: sl=price-d*1.2*a
    return d,sl,a

def trade(t,d,sl,mode,rr=2.0,cap=96,entry_override=None):
    """simulate one trade from signal bar t. mode: 'time' (48 bars) | 'thesis' | 'thesis+pace'"""
    entry=o[t+1] if entry_override is None else entry_override; risk=abs(entry-sl)
    if risk<=0 or (d>0 and sl>=entry) or (d<0 and sl<=entry): return None
    tp=entry+d*rr*risk; sl_cur=sl; be=False; mfe=0.0; bad=0
    hold = 48 if mode=='time' else cap
    j=t+1
    while j<min(N-1,t+1+hold):
        if d>0:
            if l[j]<=sl_cur: return j,(sl_cur-entry)/risk-COST/risk,'be' if be else 'sl',risk
            if h[j]>=tp: return j,rr-COST/risk,'tp',risk
            mfe=max(mfe,(h[j]-entry)/risk)
            if not be and h[j]>=entry+risk: be=True; sl_cur=entry+0.05*risk
        else:
            if h[j]>=sl_cur: return j,(entry-sl_cur)/risk-COST/risk,'be' if be else 'sl',risk
            if l[j]<=tp: return j,rr-COST/risk,'tp',risk
            mfe=max(mfe,(entry-l[j])/risk)
            if not be and l[j]<=entry-risk: be=True; sl_cur=entry-0.05*risk
        if mode!='time':
            invalid = (not anchor_ok(j,d)) or (b1[j]*d< -0.1)
            bad = bad+1 if invalid else 0
            if bad>=2: return j+1,d*(o[min(j+1,N-1)]-entry)/risk-COST/risk,'thesis_exit',risk
            if mode=='thesis+pace' and (j-t)>=16 and mfe<0.3:
                return j+1,d*(o[min(j+1,N-1)]-entry)/risk-COST/risk,'no_progress',risk
        j+=1
    j=min(j,N-1); return j,d*(c[j]-entry)/risk-COST/risk,'time',risk

def run(mode, reentry=False, W=48):
    out=[]; t=60; busy=-1; cool=-1
    while t<N-3:
        if t<=busy or t<cool: t+=1; continue
        s=signal(t)
        if s is None: t+=1; continue
        d,sl,a=s; r=trade(t,d,sl,mode)
        if r is None: t+=1; continue
        j,R,why,_risk=r; out.append({'t':t,'j':j,'R':R,'why':why,'kind':'base','d':d}); busy=j
        if R<0: cool=j+3
        if reentry and why=='sl':
            # stop-out: look for a reclaim of the stop level while the thesis is intact
            k=j; ext=l[j] if d>0 else h[j]
            while k<min(N-3,j+W):
                if (d>0 and c[k]<sl-0.5*a) or (d<0 and c[k]>sl+0.5*a): break  # real break, not a wick
                ext=min(ext,l[k]) if d>0 else max(ext,h[k])
                reclaimed=(c[k]>sl) if d>0 else (c[k]<sl)
                if reclaimed:
                    ok=anchor_ok(k,d) and b1[k]*d>=0.0
                    if ok:
                        nsl=ext-d*0.1*a
                        if abs(o[k+1]-nsl)<=3.5*a:
                            rr2=trade(k,d,nsl,mode,entry_override=None)
                            if rr2: out.append({'t':k,'j':rr2[0],'R':rr2[1],'why':rr2[2],'kind':'reentry','d':d,'delay':k-j}); busy=rr2[0]
                    break
                k+=1
            else: pass
        t=max(t+1,busy+1) if reentry else j+1
    return out

def rep(name,rows):
    if not rows: print(f'{name:46s} n=0'); return
    r=np.array([x['R'] for x in rows]); half=N//2; ix=np.array([x['t'] for x in rows])
    parts=[]
    for lab,m in (('1st half',ix<half),('2nd half',ix>=half),('ALL',np.ones(len(r),bool))):
        v=r[m]
        if len(v)<5: parts.append(f'{lab}: n={len(v)}'); continue
        parts.append(f'{lab}: n={len(v):3d} {v.mean():+.2f}R win {np.mean(v>0):.0%} t={v.mean()/(v.std(ddof=1)/np.sqrt(len(v))):+.1f}')
    print(f'{name:46s}|',' | '.join(parts))

if __name__=='__main__':
    print('Q1: how should an OPEN trade end? (base trades only)\n')
    for m,lab in (('time','fixed 12h time stop (current)'),('thesis','hold while thesis valid (cap 24h)'),('thesis+pace','thesis + "no progress" exit (>=4h, <0.3R)')):
        b=run(m); rep(lab,b)
        from collections import Counter
        print('   exits:',dict(Counter(x['why'] for x in b)))
    print('\nQ2: re-entry after a stop-out (thesis-hold exits)\n')
    rows=run('thesis',reentry=True)
    rep('base trades', [x for x in rows if x['kind']=='base'])
    re_=[x for x in rows if x['kind']=='reentry']; rep('RE-ENTRIES (reclaim, anchor+H1 intact)', re_)
    if re_:
        dl=np.array([x['delay'] for x in re_])
        for lo,hi in ((0,2),(2,5),(5,13),(13,49)):
            m=(dl>=lo)&(dl<hi); rep(f'   re-entry {lo}-{hi-1} bars after the stop', [x for x,k in zip(re_,m) if k])
