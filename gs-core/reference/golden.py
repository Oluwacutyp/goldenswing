"""Generates the golden constants embedded in Rust tests (src/forecast.rs, src/indicators.rs)."""
import numpy as np
from forecast_ref import *

MASK=(1<<64)-1
class Lcg:
    def __init__(s,seed): s.s=seed
    def f(s):
        s.s=(s.s*6364136223846793005+1442695040888963407)&MASK
        return (s.s>>33)/float(1<<31)
def synth(n,seed):
    r=Lcg(seed); px=3700.0; o_=[];h_=[];l_=[];c_=[]
    for k in range(n):
        o=px; c=o+(r.f()-0.5)*2.0; h=max(o,c)+r.f()*0.5; l=min(o,c)-r.f()*0.5; px=c
        o_.append(o);h_.append(h);l_.append(l);c_.append(c)
    return [np.array(x) for x in (o_,h_,l_,c_)]
if __name__=="__main__":
    n=900; o,h,l,c=synth(n,2024); hours=np.arange(n)%24
    F,atr=features(o,h,l,c,hours)
    e20=ema(c,20)
    t=800; hz=12; K=60; BIG=2.0
    print("ATR[899] =",repr(atr[899])); print("EMA20[899] =",repr(e20[899]))
    print("F[800] =",[repr(float(v)) for v in F[t]])
    up,dn,net=outcomes(h,l,c,atr,hz); Y=np.column_stack([up,dn,net])
    tr=np.arange(520,t-hz+1); tr=tr[~np.isnan(F[tr]).any(1)&~np.isnan(Y[tr]).any(1)]
    idx,w=analog(F[tr],Y[tr],F[t],K=K); Yn=Y[tr][idx]; a=atr[t]
    for name,j in (("up",0),("dn",1),("net",2)):
        print(f"{name}_q (points) =",[repr(float(wquant(Yn[:,j],w,q)*a)) for q in QS])
    print("p_net_pos =",repr(float((w*(Yn[:,2]>0)).sum()/w.sum())))
    print("p_big =",repr(float((w*(np.maximum(Yn[:,0],Yn[:,1])>=BIG)).sum()/w.sum())))
    print("p_big_base =",repr(float((np.maximum(Y[tr][:,0],Y[tr][:,1])>=BIG).mean())))
    lv=c[t]+1.5*a; print("level_up =",repr(float(lv)),"p_touch_up =",repr(float((w*(Yn[:,0]>=1.5)).sum()/w.sum())))
    print("n_train =",len(tr),"price =",repr(float(c[t])),"atr =",repr(float(a)))
