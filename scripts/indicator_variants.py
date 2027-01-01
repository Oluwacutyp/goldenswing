"""Indicator-breadth hierarchy measurement (indicators lane).

PREDECLARED before measuring: M15 indicator setups, each measured
solo / hier_m1 (D1+H4 EMA200 bias + M1 BOS trigger) /
hier_ha_both (H4 HA bias + M5 HA trigger) / hier_m1_counter
(counter-bias, reversal shapes). Sequence/exits identical to
hierarchy lane: trigger within 4h, opposite BOS kills, stop-first,
1.5R, $0.24 spread, friction >0.10 refused, timeout 288 M5.
Wire: exp>0 both halves>0 n>=30.
Shapes: rsi_cross (70/30 cross back), rsi_50 (50 cross),
stoch_cross (80/20), cci_cross (+/-100 cross back),
vwap_reclaim (daily VWAP cross), poc_reclaim (trailing-200 M15
volume POC cross; tick volume), keltner_break (EMA20+-2ATR close
outside), bb_squeeze_break (BB width <20th pct 100 bars then close
outside band), supertrend_flip (ATR10x3), donchian_break (20-bar),
adx_trend_pullback (ADX14>25, close crosses EMA20 with trend).
Stop 1xATR14 beyond entry unless level named. Reversal: rsi_cross,
stoch_cross, cci_cross.
Rows charged in this script's own simulate name the basis spread_price=0.24 spread_source=hardcoded_flat_assumed_unbound_not_per_bar_measured. Legacy rows: re-run, never relabel.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from deadcensus_variants import rsi14
import hierarchy_variants as _hier
from hierarchy_variants import Frame, simulate_m5, summ
from spread_naming import named_row

from goldenswing.live.atr import atr_series
from goldenswing.playbooks.owner_method import bos_events

REVERSAL = {"rsi_cross", "stoch_cross", "cci_cross"}


def _argv_guard(parser, argv):
    """Duplicate flags (argparse last-wins) and --help-plus-junk
    (help swallows the rest) silently changed the run; refuse.
    Abbreviation is off at the parser (allow_abbrev=False)."""
    tokens = list(sys.argv[1:] if argv is None else argv)
    seen = set()
    for tok in tokens:
        if tok == "--":
            break
        if type(tok) is not str:
            parser.error("argv must be plain strings")
        if tok.startswith("--") and len(tok) > 2:
            name = tok[2:].split("=", 1)[0]
            if name in seen:
                parser.error(f"duplicate flag --{name}")
            seen.add(name)
        elif tok.startswith("-") and tok != "-" \
                and not tok[1].isdigit():
            if tok != "-h":
                parser.error(f"unknown flag {tok}")
            if "h" in seen:
                parser.error("duplicate flag -h")
            seen.add("h")
    if ("help" in seen or "h" in seen) and len(tokens) > 1:
        parser.error("--help takes no other arguments")
    return tokens


def _out_refusal(path):
    """Symlink/ancestor/non-regular/hardlink report destinations
    refuse: write_text truncates through every one of them."""
    path = Path(path)
    if not str(path).strip():
        return "refusing blank report path"
    absolute = path if path.is_absolute() else Path.cwd() / path
    if any(a.is_symlink() for a in absolute.parents):
        return f"refusing symlinked ancestor for report path {path}"
    if path.is_symlink():
        return f"refusing symlinked report path {path}"
    if path.exists():
        if not path.is_file():
            return f"refusing non-regular report path {path}"
        try:
            if path.stat().st_nlink > 1:
                return f"refusing hardlinked report path {path}"
        except OSError:
            return f"refusing unstatable report path {path}"
    return None


def setups(fr):
    m = fr["M15"]; h, lo, c = m.h, m.lo, m.c
    atr = atr_series(h, lo, c); r = rsi14(c)
    out = {k: [] for k in ("rsi_cross","rsi_50","stoch_cross",
        "cci_cross","vwap_reclaim","poc_reclaim","keltner_break",
        "bb_squeeze_break","supertrend_flip","donchian_break",
        "adx_trend_pullback")}
    def add(name, i, d, stop=None):
        # Last bar may still be forming: its close is future
        # information at setup time, never a setup.
        if type(i) is not int or not 0 <= i < len(c) - 1 \
                or d not in (1, -1):
            return
        _stop = float(stop if stop is not None else c[i]-d*atr[i])
        if not np.isfinite(_stop) or not np.isfinite(c[i]):
            return
        out[name].append((m.end[i], d, _stop, float(c[i])))
    # stochastic 14,3
    hh = pd.Series(h).rolling(14).max(); ll = pd.Series(lo).rolling(14).min()
    stoch = ((pd.Series(c)-ll)/(hh-ll).replace(0,np.nan)*100).rolling(3).mean().to_numpy()
    tp = (h+lo+c)/3; sma_tp = pd.Series(tp).rolling(20).mean()
    md = pd.Series(tp).rolling(20).apply(lambda x: np.mean(np.abs(x-x.mean())), raw=True)
    cci = ((pd.Series(tp)-sma_tp)/(0.015*md.replace(0,np.nan))).to_numpy()
    # daily VWAP (tick volume if present else equal)
    vol = m.df["tick_volume"].to_numpy(float) if "tick_volume" in m.df else np.ones(len(c))
    if not np.isfinite(vol).all() or (vol < 0).any():
        raise ValueError("corrupt tick_volume values")
    day = pd.DatetimeIndex(m.df["time"]).floor("D")
    vwap = pd.Series(tp*vol).groupby(day).cumsum().to_numpy() / \
        pd.Series(vol).groupby(day).cumsum().to_numpy()
    ema20 = pd.Series(c).ewm(span=20, adjust=False).mean().to_numpy()
    bb_mid = pd.Series(c).rolling(20).mean(); bb_sd = pd.Series(c).rolling(20).std()
    bb_up = (bb_mid+2*bb_sd).to_numpy(); bb_lo = (bb_mid-2*bb_sd).to_numpy()
    width = (bb_up-bb_lo)/np.maximum(bb_mid.to_numpy(),1e-9)
    width_pct = pd.Series(width).rolling(100).rank(pct=True).to_numpy()
    # supertrend ATR10 x3
    atr10 = atr_series(h, lo, c, period=10) if "period" in atr_series.__code__.co_varnames else atr
    hl2 = (h+lo)/2; up_band = hl2+3*atr10; lo_band = hl2-3*atr10
    st_dir = np.ones(len(c), dtype=int); fu, fl = up_band.copy(), lo_band.copy()
    for i in range(1, len(c)):
        fu[i] = up_band[i] if (up_band[i]<fu[i-1] or c[i-1]>fu[i-1]) else fu[i-1]
        fl[i] = lo_band[i] if (lo_band[i]>fl[i-1] or c[i-1]<fl[i-1]) else fl[i-1]
        st_dir[i] = 1 if c[i]>fu[i-1] else (-1 if c[i]<fl[i-1] else st_dir[i-1])
    # ADX14
    up_m = np.diff(h, prepend=h[0]); dn_m = -np.diff(lo, prepend=lo[0])
    plus = np.where((up_m>dn_m)&(up_m>0), up_m, 0.0)
    minus = np.where((dn_m>up_m)&(dn_m>0), dn_m, 0.0)
    def wilder(x): return pd.Series(x).ewm(alpha=1/14, adjust=False).mean().to_numpy()
    pdi = 100*wilder(plus)/np.maximum(atr,1e-9); mdi = 100*wilder(minus)/np.maximum(atr,1e-9)
    dx = 100*np.abs(pdi-mdi)/np.maximum(pdi+mdi,1e-9)
    adx = pd.Series(dx).ewm(alpha=1/14, adjust=False).mean().to_numpy()
    don_h = pd.Series(h).rolling(20).max().shift(1).to_numpy()
    don_l = pd.Series(lo).rolling(20).min().shift(1).to_numpy()
    for i in range(210, len(c)):
        if np.isnan(r[i]) or np.isnan(r[i-1]): continue
        if r[i-1]>=70>r[i]: add("rsi_cross", i, -1)
        if r[i-1]<=30<r[i]: add("rsi_cross", i, 1)
        if r[i-1]<=50<r[i]: add("rsi_50", i, 1)
        if r[i-1]>=50>r[i]: add("rsi_50", i, -1)
        if not np.isnan(stoch[i]):
            if stoch[i-1]>=80>stoch[i]: add("stoch_cross", i, -1)
            if stoch[i-1]<=20<stoch[i]: add("stoch_cross", i, 1)
        if not np.isnan(cci[i]):
            if cci[i-1]>=100>cci[i]: add("cci_cross", i, -1)
            if cci[i-1]<=-100<cci[i]: add("cci_cross", i, 1)
        if c[i-1]<=vwap[i-1] and c[i]>vwap[i]: add("vwap_reclaim", i, 1, vwap[i]-0.5*atr[i])
        if c[i-1]>=vwap[i-1] and c[i]<vwap[i]: add("vwap_reclaim", i, -1, vwap[i]+0.5*atr[i])
        if c[i]>ema20[i]+2*atr[i] and c[i-1]<=ema20[i-1]+2*atr[i-1]: add("keltner_break", i, 1, ema20[i])
        if c[i]<ema20[i]-2*atr[i] and c[i-1]>=ema20[i-1]-2*atr[i-1]: add("keltner_break", i, -1, ema20[i])
        if width_pct[i-1]<0.2:
            if c[i]>bb_up[i]: add("bb_squeeze_break", i, 1, bb_mid.iloc[i])
            if c[i]<bb_lo[i]: add("bb_squeeze_break", i, -1, bb_mid.iloc[i])
        if st_dir[i]!=st_dir[i-1]:
            add("supertrend_flip", i, int(st_dir[i]),
                fl[i] if st_dir[i]>0 else fu[i])
        if c[i]>don_h[i] and c[i-1]<=don_h[i-1]: add("donchian_break", i, 1, don_l[i])
        if c[i]<don_l[i] and c[i-1]>=don_l[i-1]: add("donchian_break", i, -1, don_h[i])
        if adx[i]>25:
            if pdi[i]>mdi[i] and c[i-1]<=ema20[i-1] and c[i]>ema20[i]:
                add("adx_trend_pullback", i, 1, ema20[i]-atr[i])
            if mdi[i]>pdi[i] and c[i-1]>=ema20[i-1] and c[i]<ema20[i]:
                add("adx_trend_pullback", i, -1, ema20[i]+atr[i])
    # POC trailing 200 bars, 50 bins, tick volume
    poc = np.full(len(c), np.nan)
    for i in range(200, len(c)):
        seg_c, seg_v = c[i-200:i], vol[i-200:i]
        bins = np.linspace(seg_c.min(), seg_c.max(), 51)
        idx = np.clip(np.digitize(seg_c, bins)-1, 0, 49)
        w = np.bincount(idx, weights=seg_v, minlength=50)
        poc[i] = (bins[w.argmax()]+bins[w.argmax()+1])/2
    for i in range(201, len(c)):
        if c[i-1]<=poc[i-1] and c[i]>poc[i]: add("poc_reclaim", i, 1, poc[i]-0.5*atr[i])
        if c[i-1]>=poc[i-1] and c[i]<poc[i]: add("poc_reclaim", i, -1, poc[i]+0.5*atr[i])
    for rows in out.values():
        rows[:] = sorted(set(rows), key=lambda x: x[0])
    return out


def _hostile_parse(parser, argv, guard=None):
    """Exact argv snapshot + help-sole + generic refusal
    (hostile25): non-list argv crashed, guard/argparse
    echoed unknown/duplicate/positional secret tokens."""
    if argv is not None:
        if type(argv) not in (list, tuple) or any(
                type(tok) is not str for tok in argv):
            print("argv is not a list of strings \u2014 refusing",
                  file=sys.stderr)
            return None, 2
        argv = list(argv)
    toks = list(sys.argv[1:] if argv is None else argv)
    if any(tok.split("=", 1)[0] in ("-h", "--help")
           for tok in toks) and len(toks) > 1:
        print("invalid arguments (see --help)",
              file=sys.stderr)
        return None, 2
    import contextlib
    import io
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            _toks = guard(parser, argv) if guard else argv
            return parser.parse_args(_toks), None
    except SystemExit as exc:
        code = int(exc.code or 0)
        if code:
            print("invalid arguments (see --help)",
                  file=sys.stderr)
        return None, code

def main(argv=None):
    _ap = argparse.ArgumentParser(allow_abbrev=False)
    _args, _code = _hostile_parse(_ap, argv, _argv_guard)
    if _code is not None:
        return _code
    dest = Path("/home/hatch/workspace/gs-indicators-verify")
    _refusal = _out_refusal(dest / "indicators.json")
    if _refusal is not None:
        print(_refusal, file=sys.stderr)
        return 2
    fr = {tf: Frame(tf) for tf in ("M1","M5","M15","H4","D1")}
    shapes = setups(fr)
    bos1 = bos_events(fr["M1"].df)
    bos1_t = np.array([fr["M1"].end[i] for i,_ in bos1])
    ha5_o,ha5_h,ha5_l,ha5_c = fr["M5"].ha
    def ema_bias(t,d):
        for tf in ("D1","H4"):
            f=fr[tf]; i=f.closed_idx(t)
            if i<200 or (f.c[i]-f.ema200[i])*d<=0: return False
        return True
    def ha_bias(t,d):
        f=fr["H4"]; i=f.closed_idx(t)
        if i<200: return False
        ha_o,_,_,ha_c=f.ha
        return (ha_c[i]-ha_o[i])*d>0 and (ha_c[i]-f.ema200[i])*d>0
    def trigger_m1(t,d,stop):
        deadline=t+np.timedelta64(4,"h")
        j=int(np.searchsorted(bos1_t,t,side="right"))
        while j<len(bos1) and bos1_t[j]<=deadline:
            if bos1[j][1]!=d: return None
            trig=bos1[j][0]; break
        else: return None
        m5=fr["M5"]
        a=int(np.searchsorted(m5.end,t,side="right"))
        b=int(np.searchsorted(m5.end,fr["M1"].end[trig],side="right"))
        if len(m5.c[a:b]) and ((m5.c[a:b]-stop)*d<=0).any(): return None
        idx=m5.closed_idx(fr["M1"].end[trig])
        return idx,float(m5.c[idx])
    def trigger_ha(t,d,stop):
        m5=fr["M5"]; deadline=t+np.timedelta64(4,"h")
        a=int(np.searchsorted(m5.end,t,side="right"))
        for k in range(a,len(m5.c)):
            if m5.end[k]>deadline or (m5.c[k]-stop)*d<=0: return None
            rng=max(ha5_h[k]-ha5_l[k],1e-12)
            if (ha5_c[k]-ha5_o[k])*d<=0: continue
            wick=(ha5_h[k]-max(ha5_o[k],ha5_c[k])) if d>0 else (min(ha5_o[k],ha5_c[k])-ha5_l[k])
            if wick<=0.25*rng: return k,float(m5.c[k])
        return None
    out={}
    for shape, rows in shapes.items():
        variants=["solo","hier_m1","hier_ha_both"]+(["hier_m1_counter"] if shape in REVERSAL else [])
        res={v:[] for v in variants}; busy={v:None for v in variants}
        for (t,d,stop,price) in rows:
            m5=fr["M5"]; s=m5.closed_idx(t)
            if s<0: continue
            plans={"solo":(s,price)}
            if ema_bias(t,d):
                tb=trigger_m1(t,d,stop)
                if tb: plans["hier_m1"]=tb
            if ha_bias(t,d):
                th=trigger_ha(t,d,stop)
                if th: plans["hier_ha_both"]=th
            if shape in REVERSAL and ema_bias(t,-d):
                tb=trigger_m1(t,d,stop)
                if tb: plans["hier_m1_counter"]=tb
            for v,(idx,entry) in plans.items():
                if busy[v] is not None and m5.end[idx]<=busy[v]: continue
                r,exit_t=simulate_m5(fr,idx,d,entry,stop)
                if r is None: continue
                res[v].append(r); busy[v]=exit_t
        out[shape]={v:named_row(summ(res[v]),_hier.SPREAD, overlap=("exit_time_per_variant_v1", "per_shape_variant")) for v in variants}
        out[shape]["_setups"]=len(rows)
        print(shape,json.dumps(out[shape], allow_nan=False),flush=True)
    if not sum(v.get("_setups", 0) for v in out.values()
               if isinstance(v, dict)):
        print("INCONCLUSIVE: zero setups — report not "
              "overwritten")
        return 3
    dest=Path("/home/hatch/workspace/gs-indicators-verify")
    if dest.is_symlink() or (dest / "indicators.json").is_symlink() or ((dest / "indicators.json").exists() and not (dest / "indicators.json").is_file()):
        raise SystemExit(f"refusing symlinked dest dir: {dest}")
    dest.mkdir(parents=True,exist_ok=True)
    (dest/"indicators.json").write_text(json.dumps(out,indent=2,default=str, allow_nan=False), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
