"""Approximate historical test of the INTRADAY desk on 2y of M15 gold.
Mirrors src/desks.rs: anchor D1+H4, H1 bias, M15 swing break (+ optional 'fresh'), M15 momentum,
H1 location, swing stop, fixed 2R target, BE at +1R, 12h time stop, 3-bar cooldown after a loss.
Approximations: no liquidity-pool targets, no forecast cap, no anchor-flip exit.
Entry = next bar open; SL assumed first when SL and TP share a bar; cost 0.35 pt per trade."""
import numpy as np
import pandas as pd
import tfstate_lib as L

m15 = pd.read_csv('/home/claude/w/goldenswing/data/OANDA_XAU_USD_M15_20241001_20261012.csv', parse_dates=['ts']).set_index('ts')[['open','high','low','close']]
S15 = L.tf_state(m15); S1 = L.tf_state(L.df)
S4 = L.tf_state(L.resample('4h')); SD = L.tf_state(L.resample('1D'))
S1.index = S1.index + pd.Timedelta(hours=1); S4.index = S4.index + pd.Timedelta(hours=4); SD.index = SD.index + pd.Timedelta(days=1)
close_t = m15.index + pd.Timedelta(minutes=15)
def known(S):
    k = S.reindex(S.index.union(close_t)).sort_index().ffill().reindex(close_t); k.index = m15.index; return k
K1, K4, KD = known(S1), known(S4), known(SD)

o,h,l,c = [m15[k].values.astype(float) for k in ('open','high','low','close')]
atr = S15['atr'].values; mom = S15['mom'].values
def last_pivots(h,l,n=3):
    N=len(h); lph=np.full(N,np.nan); lpl=np.full(N,np.nan); ph=pl=np.nan
    for t in range(N):
        i=t-n
        if i>=n:
            if h[i]>h[i-n:i].max() and h[i]>=h[i+1:i+n+1].max(): ph=h[i]
            if l[i]<l[i-n:i].min() and l[i]<=l[i+1:i+n+1].min(): pl=l[i]
        lph[t]=ph; lpl[t]=pl
    return lph,lpl
lph,lpl = last_pivots(h,l)
b1,b4,bd = K1['bias'].values, K4['bias'].values, KD['bias'].values
rp1 = K1['rp'].values
N=len(c); COST=0.35; HOLD=48

def run(fresh=True, use_anchor=True, rr=2.0):
    trades=[]; t=60; busy_until=-1; cool_until=-1
    while t < N-2:
        if t<=busy_until or t<cool_until or not np.isfinite(atr[t]) or np.isnan(lph[t]) or np.isnan(lpl[t]):
            t+=1; continue
        up = c[t]>lph[t]; dn = (not up) and c[t]<lpl[t]
        d = 1 if up else (-1 if dn else 0)
        if d==0: t+=1; continue
        if fresh and ((c[t-1]>lph[t]) if d>0 else (c[t-1]<lpl[t])):
            t+=1; continue
        if use_anchor and not (bd[t]*b4[t]>0 and abs(bd[t])>0.15 and abs(b4[t])>0.15 and np.sign(bd[t])==d):
            t+=1; continue
        if not (b1[t]*d>=0.1 and mom[t]*d>0): t+=1; continue
        if (d>0 and not rp1[t]<0.85) or (d<0 and not rp1[t]>0.15): t+=1; continue
        swing = lpl[t] if d>0 else lph[t]
        a=atr[t]; price=c[t]
        if d>0: sl = swing-0.15*a if swing<price else price-1.5*a
        else:   sl = swing+0.15*a if swing>price else price+1.5*a
        dist=abs(price-sl)
        if dist>3.5*a: t+=1; continue
        if dist<1.2*a: sl = price - d*1.2*a
        entry=o[t+1]; risk=abs(entry-sl)
        if risk<=0 or (d>0 and sl>=entry) or (d<0 and sl<=entry): t+=1; continue
        tp = entry+d*rr*risk; sl_cur=sl; be=False; exit_r=None; j=t+1
        while j<min(N,t+1+HOLD):
            if d>0:
                if l[j]<=sl_cur: exit_r=(sl_cur-entry)/risk; break
                if h[j]>=tp: exit_r=rr; break
                if not be and h[j]>=entry+risk: be=True; sl_cur=entry+0.05*risk
            else:
                if h[j]>=sl_cur: exit_r=(entry-sl_cur)/risk; break
                if l[j]<=tp: exit_r=rr; break
                if not be and l[j]<=entry-risk: be=True; sl_cur=entry-0.05*risk
            j+=1
        if exit_r is None: j=min(j,N-1); exit_r=d*(c[j]-entry)/risk
        exit_r-=COST/risk
        trades.append((t,exit_r)); busy_until=j
        if exit_r<0: cool_until=j+3
        t=j+1
    return trades

def report(name,tr):
    idx=np.array([x[0] for x in tr]); r=np.array([x[1] for x in tr]); half=N//2
    out=[]
    for lab,m in (('first half',idx<half),('second half',idx>=half),('ALL',np.ones(len(idx),bool))):
        v=r[m]
        if len(v)<5: out.append(f'{lab}: n={len(v)}'); continue
        se=v.std(ddof=1)/np.sqrt(len(v))
        out.append(f'{lab}: n={len(v):3d} mean {v.mean():+.2f}R win {np.mean(v>0):.0%} t={v.mean()/se:+.1f}')
    print(f'{name:44s}|',' | '.join(out))

if __name__ == '__main__':
    print('INTRADAY desk, 2y M15 gold, after 0.35pt cost (mean R per trade; |t|>2 = unlikely luck)\n')
    report('current rule (every bar beyond swing)', run(fresh=False))
    report('FRESH break only (+anchor)', run(fresh=True))
    report('fresh break, NO anchor (control)', run(fresh=True,use_anchor=False))
    report('fresh break + anchor, 1.5R target', run(fresh=True,rr=1.5))
    report('fresh break + anchor, 3R target', run(fresh=True,rr=3.0))
