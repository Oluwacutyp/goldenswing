"""Predeclared sizing-policy simulation (risk lane 2026-12-12).

Declared BEFORE measuring. R-stream: block-bootstrap (block=20,
preserves loss clustering) of an empirical R population built
from the real export: every M15 bar, direction = sign of
close vs EMA200, stop = 1.0x Wilder ATR14, target 1.5R,
stop-first intrabar, $0.24 spread charged in R. This is a
sizing-policy testbed, not a strategy claim.

Variants (fraction of equity risked per trade, max 3 concurrent
slots approximated by sequential compounding with 3-trade overlap
batches):
  flat_0.5, flat_1, flat_2 (cap), quarter_kelly_live (current:
  floor .005 cap .02 cold .01, all-history), quarter_kelly_recency
  (last 100), half_kelly_cap2, kelly_zero_excluded (breakeven
  excluded from payoff), dd_throttle (quarter-Kelly, fraction
  halved when equity < 92.5% of peak), streak_throttle (halved
  after 3 consecutive losses).
Metrics: median terminal equity (start 1000, 500 trades),
P(ruin: equity<50% start), P(daily-style 15% peak DD breach),
median max DD. 500 paths, seed fixed.
"""
import csv
import random
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from goldenswing.live.sizing import kelly_fraction

EXP = Path.home()/"workspace/gs-mt5-export-20261211/mt5-M15-20251201-20261211.csv"

def r_stream():
    with open(EXP) as fh:
        rows=list(csv.DictReader(fh))
    closes=[float(r["close"]) for r in rows]
    ema=closes[0]; emas=[]
    for c in closes:
        ema=c*2/201+ema*(1-2/201); emas.append(ema)
    trs=[]
    for i,r in enumerate(rows):
        h,l=float(r["high"]),float(r["low"])
        pc=closes[i-1] if i else closes[0]
        trs.append(max(h-l,abs(h-pc),abs(l-pc)))
    atr=sum(trs[:14])/14; atrs=[atr]*14
    for tr in trs[14:]:
        atr=(atr*13+tr)/14; atrs.append(atr)
    out=[]
    for i in range(200,len(rows)-40):
        d=1 if closes[i]>emas[i] else -1
        stop=atrs[i]; entry=closes[i]
        if stop<=0: continue
        spread_r=0.24/stop
        res=None
        for j in range(i+1,min(i+41,len(rows))):
            h,l=float(rows[j]["high"]),float(rows[j]["low"])
            adverse=(entry-l) if d>0 else (h-entry)
            favour=(h-entry) if d>0 else (entry-l)
            if adverse>=stop: res=-1.0; break
            if favour>=1.5*stop: res=1.5; break
        if res is None:
            res=d*(closes[min(i+40,len(rows)-1)]-entry)/stop
            res=max(-1.0,min(1.5,res))
        out.append(res-spread_r)
    return out

def kelly_fast(hist,mult=0.25):
    n=len(hist)
    if n<20: return 0.01
    wins=[r for r in hist if r>0]; losses=[-r for r in hist if r<=0]
    if not wins: return 0.005
    if not losses: full=len(wins)/n
    else:
        b=(sum(wins)/len(wins))/(sum(losses)/len(losses))
        p=len(wins)/n; full=p-(1-p)/b
    return min(max(mult*full,0.005),0.02)

def frac(variant,hist,equity,peak,streak):
    if variant.startswith("flat_"):
        return float(variant[5:])/100
    if variant=="quarter_kelly_recency": return kelly_fast(hist[-100:])
    if variant=="half_kelly_cap2": return kelly_fast(hist,0.5)
    f=kelly_fast(hist)
    if variant=="dd_throttle" and equity<0.925*peak: f*=0.5
    if variant=="streak_throttle" and streak>=3: f*=0.5
    return f

def main():
    stream=r_stream()
    wins=[r for r in stream if r>0]
    print(f"R population n={len(stream)} win%={len(wins)/len(stream):.3f} "
          f"exp={statistics.mean(stream):+.4f}R avgW={statistics.mean(wins):.3f} "
          f"avgL={statistics.mean([r for r in stream if r<=0]):.3f}")
    variants=["flat_0.5","flat_1","flat_2","quarter_kelly_live",
              "quarter_kelly_recency","half_kelly_cap2",
              "dd_throttle","streak_throttle"]
    sample=[{"r_net":r} for r in stream[:300]]
    assert abs(kelly_fast(stream[:300])-
               kelly_fraction(sample,cap=0.02)["fraction"])<1e-12
    rng=random.Random(20261212)
    for v in variants:
        terms=[]; ruins=0; breaches=0; mdds=[]
        for _ in range(500):
            # block bootstrap 500 trades
            trades=[]
            while len(trades)<500:
                s=rng.randrange(len(stream)-20)
                trades+=stream[s:s+20]
            trades=trades[:500]
            eq=peak=1000.0; hist=[]; streak=0; mdd=0.0; breach=False
            for r in trades:
                f=frac(v,hist,eq,peak,streak)
                eq*= (1+f*r)
                hist.append(r)
                streak=streak+1 if r<0 else 0
                peak=max(peak,eq); dd=1-eq/peak; mdd=max(mdd,dd)
                if dd>=0.15: breach=True
                if eq<=0: eq=0.0; break
            terms.append(eq); mdds.append(mdd)
            ruins+= eq<500; breaches+=breach
        print(f"{v:24s} median_term={statistics.median(terms):9.1f} "
              f"P(ruin<50%)={ruins/500:.3f} P(15%DD)={breaches/500:.3f} "
              f"median_maxDD={statistics.median(mdds):.3f}")


def positive_scenario():
    """Declared scenario (not a measurement): win 45%, avg win
    1.6R, avg loss -1.0R (exp +0.17R, in line with registered
    earner expectancy), iid draws, same variants/metrics."""
    rng=random.Random(777)
    variants=["flat_0.5","flat_1","flat_2","quarter_kelly_live",
              "quarter_kelly_recency","half_kelly_cap2",
              "dd_throttle","streak_throttle"]
    print("positive scenario win45 W1.6 L-1.0 exp+0.17R")
    for v in variants:
        terms=[];ruins=0;breaches=0;mdds=[]
        for _ in range(500):
            trades=[1.6 if rng.random()<0.45 else -1.0
                    for _ in range(500)]
            eq=peak=1000.0;hist=[];streak=0;mdd=0.0;breach=False
            for r in trades:
                f=frac(v,hist,eq,peak,streak)
                eq*=(1+f*r);hist.append(r)
                streak=streak+1 if r<0 else 0
                peak=max(peak,eq);dd=1-eq/peak;mdd=max(mdd,dd)
                breach=breach or dd>=0.15
            terms.append(eq);mdds.append(mdd)
            ruins+=eq<500;breaches+=breach
        print(f"{v:24s} median_term={statistics.median(terms):9.1f} "
              f"P(ruin<50%)={ruins/500:.3f} P(15%DD)={breaches/500:.3f} "
              f"median_maxDD={statistics.median(mdds):.3f}")

if __name__=="__main__":
    main(); positive_scenario()
