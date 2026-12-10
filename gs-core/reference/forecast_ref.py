"""Reference analog forecaster (the Rust src/forecast.rs mirrors this).
Idea: find past H1 moments whose market STATE looks like now, read off what
price did over the next H hours (in ATR units), rescale to today's ATR.
Outputs a real distribution: quantiles of max-up / max-down / net and the
probability of touching any price level."""
import numpy as np
import pandas as pd


def wilder_atr(h, l, c, n=14):
    tr = np.empty(len(c)); tr[0] = h[0]-l[0]
    pc = c[:-1]
    tr[1:] = np.maximum.reduce([h[1:]-l[1:], np.abs(h[1:]-pc), np.abs(l[1:]-pc)])
    atr = np.full(len(c), np.nan)
    atr[n-1] = tr[:n].mean()
    for i in range(n, len(c)): atr[i] = (atr[i-1]*(n-1)+tr[i])/n
    return atr

def ema(x, n):
    a = 2.0/(n+1); out = np.empty(len(x)); out[0] = x[0]
    for i in range(1, len(x)): out[i] = a*x[i] + (1-a)*out[i-1]
    return out

def features(o, h, l, c, hours):
    atr = wilder_atr(h, l, c)
    s = pd.Series
    med = s(atr).rolling(500, min_periods=200).median().values
    sma = s(c).rolling(20).mean(); sd = s(c).rolling(20).std(ddof=0)
    bbw = (4*sd/sma).values
    bbw_pct = s(bbw).rolling(500, min_periods=200).apply(lambda x: (x[-1] >= x).mean(), raw=True).values
    e20, e50, e120, e480 = ema(c,20), ema(c,50), ema(c,120), ema(c,480)
    mn48 = s(l).rolling(48).min().values; mx48 = s(h).rolling(48).max().values
    F = np.column_stack([
        np.log(atr/med),                 # vol regime
        bbw_pct,                         # squeeze / expansion
        (e20-e50)/atr,                   # short trend
        (c - np.roll(c,24))/atr,         # 24h momentum
        (c-mn48)/np.maximum(mx48-mn48,1e-9),   # range position
        (e120-e480)/atr,                 # longer trend (5d vs 20d)
        np.sin(2*np.pi*hours/24), np.cos(2*np.pi*hours/24)])
    return F, atr

def outcomes(h, l, c, atr, H):
    n = len(c); up = np.full(n, np.nan); dn = up.copy(); net = up.copy()
    for t in range(n-H):
        up[t] = (h[t+1:t+H+1].max()-c[t])/atr[t]
        dn[t] = (c[t]-l[t+1:t+H+1].min())/atr[t]
        net[t] = (c[t+H]-c[t])/atr[t]
    return up, dn, net

def wquant(v, w, qs):
    o = np.argsort(v); v = v[o]; w = w[o]; cw = (np.cumsum(w)-0.5*w)/w.sum()
    return np.interp(qs, cw, v)

def analog(Ftr, Y, fq, K=250, wts=None):
    """Y: (m,3) normalized outcomes [up,dn,net] of training rows; returns weights over rows"""
    mu, sd = Ftr.mean(0), Ftr.std(0)+1e-9
    Z = (Ftr-mu)/sd; q = (fq-mu)/sd
    if wts is None: wts = np.ones(Z.shape[1]); wts[-2:] = 0.7
    d = np.sqrt((((Z-q)**2)*wts).sum(1))
    idx = np.argpartition(d, K)[:K]
    dk = d[idx].max()+1e-9
    w = np.exp(-(d[idx]/dk)**2)
    return idx, w

QS = np.array([0.1,0.25,0.5,0.75,0.9])
def pinball(y, q, taus): 
    e = y - q; return np.mean(np.maximum(taus*e, (taus-1)*e), axis=0)
