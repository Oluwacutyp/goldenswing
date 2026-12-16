"""Management variants, PREDECLARED before measuring (2026-12-12).

Entries: M15 close breaks prior 20-bar high/low (breakout, both
directions), stop = 1.0x Wilder ATR14, spread $0.24 charged once.
Intrabar stop-first. Policies:
 A fixed_2r      : TP 2R, no BE, no partials
 B ladder_be1    : 50%@1R+BE, 25%@2R, 25%@3R (clean plan)
 C ladder_nobe   : same ladder, no breakeven move
 D ladder_be05   : 50%@1R, BE at +0.5R touch
 E trail_hl      : BE@1R, then trail behind confirmed swing -0.1ATR, cap 4R
 F choch_exit    : BE@1R, exit close through last swing, cap 4R
 G ladder_timestop: B + exit at 12 H1 bars (48 M15) if open
 H ladder_earlytp: 50%@0.75R+BE, 30%@1.5R, 20%@2R (late plan)
Wire rule: variant beats B both halves, n>=100.
"""
import csv
import json
import math
from pathlib import Path

POLICIES = "ABCDEFGHI"
SRC = ("/home/hatch/workspace/gs-mt5-export-20261211/"
       "mt5-M15-20251201-20261211.csv")
DEST = Path("/home/hatch/workspace/gs-management-verify")


def col(r, names):
    for n in names:
        if n in r:
            return float(r[n])
    raise KeyError(names)


def load_rows(path=SRC):
    """Validated OHLC arrays.  NaN/inf/impossible prints used to
    load as bars and mint NaN expectancy in the JSON report."""
    with open(path) as fh:
        rows = list(csv.DictReader(fh))
    if not rows:
        raise ValueError(f"{path}: no bars")
    H = [col(r, ("high", "High")) for r in rows]
    L = [col(r, ("low", "Low")) for r in rows]
    C = [col(r, ("close", "Close")) for r in rows]
    for i, (h, lo, c) in enumerate(zip(H, L, C)):
        if not all(math.isfinite(v) and v > 0 for v in (h, lo, c)) \
                or h < lo or not lo <= c <= h:
            raise ValueError(f"{path} row {i + 2}: corrupt OHLC "
                             f"{h}/{lo}/{c}")
    return H, L, C


def _atr(H, L, C):
    n = len(C)
    atr = [math.nan] * n
    trs = []
    for i in range(n):
        tr = H[i] - L[i] if i == 0 else max(
            H[i] - L[i], abs(H[i] - C[i - 1]), abs(L[i] - C[i - 1]))
        trs.append(tr)
        if i == 13:
            atr[i] = sum(trs[:14]) / 14
        elif i > 13:
            atr[i] = (atr[i - 1] * 13 + tr) / 14
    return atr


def _entries(H, L, C, atr):
    n = len(C)
    entries = []
    for i in range(30, n - 200):
        if math.isnan(atr[i]) or atr[i] <= 0:
            continue
        if C[i] > max(H[i - 20:i]):
            entries.append((i, 1))
        elif C[i] < min(L[i - 20:i]):
            entries.append((i, -1))
    # de-overlap: skip entries within 48 bars of previous same-dir
    filt = []
    last = {}
    for i, d in entries:
        if i - last.get(d, -999) >= 48:
            filt.append((i, d))
            last[d] = i
    return filt


SPREAD = 0.24


def swings_upto(H, L, i):
    # confirmed fractal w2 swings with index+2<=i, return last hi/lo
    hi = lo = None
    for j in range(max(2, i - 60), i - 1):
        if H[j] == max(H[j - 2:j + 3]):
            hi = H[j]
        if L[j] == min(L[j - 2:j + 3]):
            lo = L[j]
    return hi, lo


def simulate(policy, entries, H, L, C, atr):
    if policy not in POLICIES:
        # An unknown policy used to fall through every branch and
        # exit at the horizon — a fabricated variant reading.
        raise ValueError(f"unknown policy {policy!r}")
    n = len(C)
    out=[]
    for i,d in entries:
        entry=C[i]; R=atr[i]; stop=entry-d*R
        cost=SPREAD/R
        remaining=1.0; pnl=-cost; sl=stop
        ladder={"B":[(1,.5),(2,.25),(3,.25)],"C":[(1,.5),(2,.25),(3,.25)],
                "D":[(1,.5),(2,.25),(3,.25)],"G":[(1,.5),(2,.25),(3,.25)],
                "H":[(0.75,.5),(1.5,.3),(2,.2)],"I":[(1,.5),(2,.25),(3,.25)]}.get(policy)
        taken=set()
        for j in range(i+1,min(n,i+400)):
            hi_r=(H[j]-entry)*d/R; lo_r=(L[j]-entry)*d/R
            if d<0: hi_r,lo_r=-lo_r,-hi_r
            # favourable excursion / adverse
            fav=max((H[j]-entry)*d,(L[j]-entry)*d)/R
            adv=min((H[j]-entry)*d,(L[j]-entry)*d)/R
            sl_r=(sl-entry)*d/R
            # stop first
            if adv<=sl_r:
                pnl+=remaining*sl_r; remaining=0; break
            if policy=="A":
                if fav>=2: pnl+=2; remaining=0; break
            elif ladder:
                for k,(lvl,pct) in enumerate(ladder):
                    if k not in taken and fav>=lvl:
                        pnl+=pct*lvl; remaining-=pct; taken.add(k)
                        if policy in("B","G","H","I") and k==0: sl=entry
                if policy=="D" and fav>=0.5: sl=entry
                if remaining<=1e-9: break
                if policy=="I" and j-i>=48 and not taken:
                    pnl+=remaining*(C[j]-entry)*d/R; remaining=0; break
                if policy=="G" and j-i>=48:
                    pnl+=remaining*(C[j]-entry)*d/R; remaining=0; break
            elif policy in("E","F"):
                if fav>=1: sl=max(sl,entry) if d>0 else min(sl,entry)
                if fav>=4: pnl+=remaining*4; remaining=0; break
                hi_s,lo_s=swings_upto(H, L, j)
                swing=lo_s if d>0 else hi_s
                if swing is not None:
                    if policy=="F" and j>i+2 and ((d>0 and C[j]<swing) or (d<0 and C[j]>swing)):
                        pnl+=remaining*(C[j]-entry)*d/R; remaining=0; break
                    if policy=="E":
                        cand=swing-d*0.1*atr[j]
                        sl=max(sl,cand) if d>0 else min(sl,cand)
        if remaining>0:
            j=min(n-1,i+400); pnl+=remaining*(C[j]-entry)*d/R
        out.append(pnl)
    return out


def _summarize(v):
    vals = []
    invalid = 0
    for x in v:
        if isinstance(x, bool) or not isinstance(x, (int, float)) \
                or not math.isfinite(float(x)):
            invalid += 1
        else:
            vals.append(float(x))
    if not vals:
        out = {"n": 0, "exp": None, "total": None,
               "h1": None, "h2": None}
    else:
        h = len(vals) // 2
        out = {"n": len(vals),
               "exp": round(sum(vals) / len(vals), 4),
               "total": round(sum(vals), 1),
               "h1": round(sum(vals[:h]) / h, 4) if h else None,
               "h2": round(sum(vals[h:]) / (len(vals) - h), 4)}
    if invalid:
        out["invalid"] = invalid
    return out


def main() -> int:
    dest_file = DEST / "variants.json"
    if DEST.is_symlink() or dest_file.is_symlink() or (dest_file.exists() and not dest_file.is_file()):
        print(f"refusing to write through symlink: {dest_file}")
        return 2
    H, L, C = load_rows()
    atr = _atr(H, L, C)
    entries = _entries(H, L, C, atr)
    if not entries:
        print("INCONCLUSIVE: no breakout entries — report not "
              "overwritten")
        return 3
    res = {p: _summarize(simulate(p, entries, H, L, C, atr))
           for p in POLICIES}
    print(json.dumps(res, indent=1, allow_nan=False))
    DEST.mkdir(exist_ok=True)
    dest_file.write_text(json.dumps(res, indent=1, allow_nan=False))
    return 0


if __name__ == "__main__":
    import sys as _sys
    if _sys.argv[1:] in (["-h"], ["--help"]):
        print("usage: management_variants.py (no arguments)")
        raise SystemExit(0)
    if len(_sys.argv) > 1:
        print("usage: management_variants.py (no arguments)", file=_sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main())
