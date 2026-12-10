"""Prove the candle algorithm against an independent oracle on REAL tick CSVs.
Usage: python verify_on_real_ticks.py "C:\\path\\to\\mt5_ticks_*.csv"
Needs pandas + numpy (research tooling only; the live engine is Rust)."""
import glob
import sys

import numpy as np
import pandas as pd
from ref_engine import TFS, Engine, TickBars

pattern = sys.argv[1] if len(sys.argv) > 1 else "mt5_ticks_*.csv"
frames = []
for f in sorted(glob.glob(pattern)):
    d = pd.read_csv(f, usecols=["time", "bid"])
    if len(d): frames.append(d)
d = pd.concat(frames, ignore_index=True)
d["ts"] = pd.to_datetime(d["time"], utc=True).astype("datetime64[s, UTC]").astype("int64")
d = d.sort_values("ts", kind="stable").reset_index(drop=True)
tb, eng, m1s = TickBars(), Engine(), []
for ts, bid in zip(d.ts.values.tolist(), d.bid.values.tolist()):
    b = tb.on_tick(ts, bid)
    if b: eng.ingest_m1(b); m1s.append(b)
m = pd.DataFrame(m1s); bad = 0
for name, secs in TFS:
    g = m.assign(k=(m.t // secs) * secs).groupby("k", sort=True).agg(
        o=("o", "first"), h=("h", "max"), l=("l", "min"), c=("c", "last"), v=("v", "sum"))
    fm = eng.forming[name]
    ours = pd.DataFrame(eng.closed[name] + ([fm] if fm else [])).set_index("t")[["o", "h", "l", "c", "v"]]
    ok = list(ours.index) == list(g.index) and np.abs(ours.values - g.values).max() < 1e-9
    bad += (not ok)
    print(f"{name:>4}: {len(g):6d} bars  match={ok}")
print("ALL MATCH" if bad == 0 else f"{bad} MISMATCHES")
