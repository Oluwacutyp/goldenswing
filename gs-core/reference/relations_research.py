"""Does cross-timeframe structure predict DIRECTION? Pre-specified hypotheses only.
Walk: 1st half = discovery, 2nd half = untouched test. Non-overlapping 12h windows.
Drift removed (gold rose ~58% over the sample) so a plain 'always long' cannot fake an edge."""
import numpy as np
import pandas as pd
from forecast_ref import ema, wilder_atr

df = pd.read_csv('/home/claude/w/goldenswing/data/OANDA_XAU_USD_H1_20241001_20261012.csv', parse_dates=['ts']).set_index('ts')
df = df[['open','high','low','close']]

def resample(rule):
    r = df.resample(rule, origin='start_day', closed='left', label='left').agg(
        {'open':'first','high':'max','low':'min','close':'last'}).dropna()
    return r

def pivots_trend(h, l, n=3):
    """trend state (+1 up, -1 down, 0 range) at each bar using only CONFIRMED pivots (confirmed n bars later)"""
    N=len(h); ph=[]; pl=[]; tr=np.zeros(N)
    for t in range(N):
        i=t-n            # pivot candidate that becomes confirmed now
        if i>=n:
            if h[i]>h[i-n:i].max() and h[i]>=h[i+1:i+n+1].max(): ph.append(h[i])
            if l[i]<l[i-n:i].min() and l[i]<=l[i+1:i+n+1].min(): pl.append(l[i])
        if len(ph)>=2 and len(pl)>=2:
            tr[t] = 1 if (ph[-1]>ph[-2] and pl[-1]>pl[-2]) else (-1 if (ph[-1]<ph[-2] and pl[-1]<pl[-2]) else 0)
    return tr

def tf_state(d):
    _, h, l, c = [d[k].values.astype(float) for k in ('open', 'high', 'low', 'close')]
    atr=wilder_atr(h,l,c)
    sep=(ema(c,20)-ema(c,50))/atr
    mom=np.full(len(c),np.nan); mom[10:]=(c[10:]-c[:-10])/atr[10:]
    tr=pivots_trend(h,l)
    bias=np.clip(0.5*np.tanh(sep)+0.3*np.tanh(np.nan_to_num(mom)/2)+0.2*tr,-1,1)
    mn=pd.Series(l).rolling(48,min_periods=10).min().values; mx=pd.Series(h).rolling(48,min_periods=10).max().values
    rp=(c-mn)/np.maximum(mx-mn,1e-9)
    sma=pd.Series(c).rolling(20).mean(); sd=pd.Series(c).rolling(20).std(ddof=0)
    bbw=(4*sd/sma).values
    bbp=pd.Series(bbw).rolling(250,min_periods=40).apply(lambda x:(x[-1]>=x).mean(),raw=True).values
    out=pd.DataFrame({'bias':bias,'trend':tr,'sep':sep,'mom':mom,'rp':rp,'bbp':bbp,'atr':atr},index=d.index)
    return out

H1=df.copy(); S1=tf_state(H1)
S4=tf_state(resample('4h')); SD=tf_state(resample('1D'))
S4.index=S4.index+pd.Timedelta(hours=4); SD.index=SD.index+pd.Timedelta(days=1)   # known only at bar CLOSE
S15=None
def known(S, idx):   # latest closed higher-TF state as of H1 bar close
    return S.reindex(S.index.union(idx)).sort_index().ffill().reindex(idx)
close_t=H1.index+pd.Timedelta(hours=1)
X=pd.DataFrame(index=H1.index)
for nm,S in (('d',SD),('h4',S4)):
    k=known(S,close_t); k.index=H1.index
    for col in ('bias','trend','rp','bbp'): X[f'{nm}_{col}']=k[col].values
for col in ('bias','trend','rp','bbp','mom'): X[f'h1_{col}']=S1[col].values
c=H1.close.values; h=H1.high.values; l=H1.low.values; a=S1['atr'].values
H=12
net=np.full(len(c),np.nan); 
net[:-H]=(c[H:]-c[:-H])/a[:-H]
X['net']=net-np.nanmean(net)     # drift removed
# sweep & reclaim: low below prior 24h low then close back above it (and mirror)
pl24=pd.Series(l).rolling(24).min().shift(1).values; ph24=pd.Series(h).rolling(24).max().shift(1).values
X['sweep_dn']=((l<pl24)&(c>pl24)).astype(int); X['sweep_up']=((h>ph24)&(c<ph24)).astype(int)
n=len(X); split=n//2
def evalmask(name, mask, sign):
    res=[]
    for lab,sl in (('train',slice(0,split)),('TEST ',slice(split,n))):
        idx=np.where(mask.values[sl] & X['net'].notna().values[sl])[0]+sl.start
        keep=[];last=-99
        for i in idx:
            if i-last>=H: keep.append(i); last=i
        sg=np.asarray(sign,dtype=float); v=sg[keep]*X['net'].values[keep]
        if len(v)<8: res.append(f'{lab}: n={len(v)} (too few)'); continue
        t=v.mean()/(v.std(ddof=1)/np.sqrt(len(v))+1e-12)
        res.append(f'{lab}: n={len(v):3d} mean {v.mean():+.2f} ATR  hit {np.mean(v>0):.0%}  t={t:+.1f}')
    print(f'{name:58s}|', ' | '.join(res))

al_up=(X.d_bias>0.15)&(X.h4_bias>0.15)&(X.h1_bias>0.15); al_dn=(X.d_bias<-0.15)&(X.h4_bias<-0.15)&(X.h1_bias<-0.15)
print('HYPOTHESES (signed forward-12h move in ATR, drift removed; positive = the rule\'s direction was right)\n')
evalmask('H1 all-three aligned (D1,H4,H1): follow the trend', al_up|al_dn, np.sign(X.d_bias))
pb_up=(X.d_bias>0.15)&(X.h4_bias>0.15)&(X.h1_mom<-0.5); pb_dn=(X.d_bias<-0.15)&(X.h4_bias<-0.15)&(X.h1_mom>0.5)
evalmask('H2 pullback in HTF trend (D1+H4 agree, H1 counter-move)', pb_up|pb_dn, np.sign(X.d_bias))
sw=((X.sweep_dn==1)&(X.h4_bias>0))|((X.sweep_up==1)&(X.h4_bias<0))
evalmask('H3 liquidity sweep & reclaim WITH H4 bias', sw, np.where(X.sweep_dn==1,1,-1))
sw2=((X.sweep_dn==1)&(X.h4_bias<0))|((X.sweep_up==1)&(X.h4_bias>0))
evalmask('H3b sweep & reclaim AGAINST H4 bias (control)', sw2, np.where(X.sweep_dn==1,1,-1))
ext=((X.h1_rp>0.92)&(X.d_trend==0)); extl=((X.h1_rp<0.08)&(X.d_trend==0))
evalmask('H4 range extremes fade when D1 has no trend', ext|extl, np.where(X.h1_rp>0.5,-1,1))
dsq=((X.h4_bbp<0.2)&(X.h1_bbp<0.2))
evalmask('H5 H4+H1 squeeze, trade D1 bias direction', dsq, np.sign(X.d_bias))
conf=((X.d_bias>0.15)&(X.h4_bias>0.15)&(X.sweep_dn==1))|((X.d_bias<-0.15)&(X.h4_bias<-0.15)&(X.sweep_up==1))
evalmask('H6 D1+H4 aligned AND H1 sweep in trend direction', conf, np.sign(X.d_bias))
print('\nbaseline: random direction would show mean ~0, hit ~50%, |t|<2')
