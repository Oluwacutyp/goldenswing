import numpy as np
import pandas as pd
from forecast_ref import *

df = pd.read_csv('/home/claude/w/goldenswing/data/OANDA_XAU_USD_H1_20241001_20261012.csv', parse_dates=['ts'])
o,h,l,c = [df[k].values.astype(float) for k in ('open','high','low','close')]
F, atr = features(o,h,l,c,df.ts.dt.hour.values)
names=('max-up','max-down','net')
for H in (4,12,24):
    up,dn,net = outcomes(h,l,c,atr,H); Y=np.column_stack([up,dn,net])
    thr=[1,2,3,4,6,8]
    cov=np.zeros((3,5)); pl_m=np.zeros(3); pl_b=np.zeros(3); n=0
    pm={x:[] for x in thr}; pb={x:[] for x in thr}; ac={x:[] for x in thr}
    pn=[];an=[]
    for t in range(3000,len(c)-H,6):
        tr=np.arange(520,t-H+1); tr=tr[~np.isnan(F[tr]).any(1)&~np.isnan(Y[tr]).any(1)]
        if np.isnan(F[t]).any() or np.isnan(Y[t]).any(): continue
        idx,w=analog(F[tr],Y[tr],F[t]); Yn=Y[tr][idx]; n+=1
        for j in range(3):
            q=wquant(Yn[:,j],w,QS); qb=np.quantile(Y[tr][:,j],QS)
            cov[j]+= (Y[t,j]<=q)
            pl_m[j]+=pinball(np.array([Y[t,j]]),q,QS).mean(); pl_b[j]+=pinball(np.array([Y[t,j]]),qb,QS).mean()
        for x in thr:
            pm[x].append((w*(Yn[:,0]>=x)).sum()/w.sum()); pb[x].append((Y[tr][:,0]>=x).mean()); ac[x].append(Y[t,0]>=x)
        pn.append((w*(Yn[:,2]>0)).sum()/w.sum()); an.append(Y[t,2]>0)
    print(f'\n=== {H}h horizon, {n} walk-forward forecasts (each uses only data known at that time) ===')
    print('quantile coverage, ideal 10/25/50/75/90 %:')
    for j in range(3): print(f'  {names[j]:9s}', ' / '.join(f'{100*v/n:4.0f}' for v in cov[j]), f'| pinball loss vs unconditional: {100*(pl_m[j]/pl_b[j]-1):+.1f}%')
    print('P(max-up reaches X ATR): model vs actual freq  [Brier model / baseline]')
    for x in thr:
        p=np.array(pm[x]);b=np.array(pb[x]);a=np.array(ac[x],float)
        print(f'  X={x}: model avg {p.mean():.3f} | base {b.mean():.3f} | actual {a.mean():.3f} | Brier {((p-a)**2).mean():.4f} vs {((b-a)**2).mean():.4f}')
    pn=np.array(pn); an=np.array(an,float)
    for lo,hi in ((0,.4),(.4,.6),(.6,1.01)):
        m=(pn>=lo)&(pn<hi)
        if m.sum(): print(f'  P(net>0) in [{lo:.1f},{min(hi,1):.1f}): n={m.sum():4d} predicted {pn[m].mean():.2f} actual {an[m].mean():.2f}')
    if H==12:
        # the user's example, in ATR units at today's volatility
        print('\nUser example: +95 pts in 12h at ATR(H1)~12 = ~8 ATR')
        ok=~np.isnan(up)
        for x in (4,6,8): print(f'  unconditional freq 12h max-up >= {x} ATR: {100*np.mean(up[ok]>=x):.2f}%')
