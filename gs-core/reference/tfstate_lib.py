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
    _o,h,l,c=[d[k].values.astype(float) for k in ('open','high','low','close')]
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

