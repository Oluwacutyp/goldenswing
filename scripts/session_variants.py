"""Session variants, predeclared before measuring (2026-12-12).

Question: does session context earn as evidence? Variants:
V1 killzone (London 02-05 ET / NY 07-10 ET) vs non-killzone,
   M15 momentum continuation (close vs EMA50 direction), 8-bar
   forward, $0.24 spread, ATR-normalized R (stop 1xATR proxy).
V2 same, hierarchy: only when H4 EMA200 bias agrees.
V3 Asia (18-02 ET) vs killzone under V2.
Wire rule: exp>0 both halves n>=100 and beats comparator.
"""
import json

import pandas as pd

E = "/home/hatch/workspace/gs-mt5-export-20261211"
m15 = pd.read_csv(f"{E}/mt5-M15-20251201-20261211.csv")
h4 = pd.read_csv(f"{E}/mt5-H4-20251201-20261211.csv")
for d in (m15, h4):
    d["t"] = pd.to_datetime(d.time, utc=True)
m15["ema50"] = m15.close.ewm(span=50).mean()
h4["ema200"] = h4.close.ewm(span=200).mean()
h4["bias"] = (h4.close > h4.ema200).astype(int) * 2 - 1
m15 = pd.merge_asof(m15.sort_values("t"), h4[["t", "bias"]],
                    on="t", direction="backward")
tr = (m15.high - m15.low).rolling(14).mean()
m15["atr"] = tr
m15["dir"] = (m15.close > m15.ema50).astype(int) * 2 - 1
m15["fwd"] = m15.close.shift(-8) - m15.close
m15["r"] = (m15.dir * m15.fwd - 0.24) / m15.atr
ny = m15.t.dt.tz_convert("America/New_York")
m15["hh"] = ny.dt.hour + ny.dt.minute / 60
m15["kz"] = ((m15.hh >= 2) & (m15.hh < 5)) | ((m15.hh >= 7) & (m15.hh < 10))
m15["asia"] = (m15.hh >= 18) | (m15.hh < 2)
d = m15.dropna(subset=["r", "bias"]).iloc[::8]  # non-overlap


def stat(x):
    h = len(x) // 2
    return {"n": len(x), "exp": round(float(x.r.mean()), 4),
            "h1": round(float(x.r.iloc[:h].mean()), 4),
            "h2": round(float(x.r.iloc[h:].mean()), 4)}


hier = d[d.dir == d.bias]
out = {
    "V1_killzone": stat(d[d.kz]), "V1_non_kz": stat(d[~d.kz]),
    "V2_hier_kz": stat(hier[hier.kz]),
    "V2_hier_non_kz": stat(hier[~hier.kz]),
    "V3_hier_asia": stat(hier[hier.asia]),
}
print(json.dumps(out, indent=1))
