"""Indicator-depth round 2 measurement (indicators lane).

PREDECLARED before measuring: M15 indicator setups NOT yet
registered, each measured solo / hier_m1 (D1+H4 EMA200 bias +
M1 BOS trigger) / hier_ha_both (H4 HA bias + M5 HA trigger) /
hier_m1_counter (counter-bias, reversal shapes only).
Sequence/exits identical to indicator lane: trigger within 4h,
opposite BOS kills, stop-first, 1.5R, $0.24 spread, friction
>0.10 refused, timeout 288 M5, non-overlap, halves by order.
Wire: exp>0 both halves>0 n>=30, best variant per shape.
Shapes: supertrend_flip (ATR10x3, remeasured), ema_cross_9_21,
williams_r (14, -20/-80 cross back), mfi_cross (14, 80/20 cross
back, tick volume), aroon_cross (25, up/down cross with winner
>50), sar_flip (0.02/0.2), hull_slope (HMA20 slope sign flip),
roc_zero (ROC14 zero cross), tsi_cross (25/13 TSI vs signal),
ao_zero (Awesome Oscillator 5/34 zero cross), macd_hist_flip
(12/26/9 histogram sign flip), bb_reversion (%B cross back
inside 1/0), pivot_reclaim (prior-day pivot cross), obv_ema
(OBV cross its EMA20). Stop 1xATR14 beyond entry unless level
named. Reversal: williams_r, mfi_cross, bb_reversion.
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
import hierarchy_variants as _hier
from hierarchy_variants import Frame, simulate_m5, summ
from spread_naming import named_row

from goldenswing.live.atr import atr_series
from goldenswing.playbooks.owner_method import bos_events

REVERSAL = {"williams_r", "mfi_cross", "bb_reversion"}
SHAPES = ("supertrend_flip", "ema_cross_9_21", "williams_r",
          "mfi_cross", "aroon_cross", "sar_flip", "hull_slope",
          "roc_zero", "tsi_cross", "ao_zero", "macd_hist_flip",
          "bb_reversion", "pivot_reclaim", "obv_ema")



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


def _ema(x, span):
    return pd.Series(x).ewm(span=span, adjust=False).mean().to_numpy()


def _wma(x, n):
    w = np.arange(1, n + 1, dtype=float)
    return pd.Series(x).rolling(n).apply(
        lambda v: np.dot(v, w) / w.sum(), raw=True).to_numpy()


def setups(fr):
    m = fr["M15"]
    h, lo, c = m.h, m.lo, m.c
    atr = atr_series(h, lo, c)
    vol = m.df["tick_volume"].to_numpy(float) \
        if "tick_volume" in m.df else np.ones(len(c))
    if not np.isfinite(vol).all() or (vol < 0).any():
        raise ValueError("corrupt tick_volume values")
    out = {k: [] for k in SHAPES}

    def add(name, i, d, stop=None):
        if type(i) is not int or not 0 <= i < len(c) - 1 \
                or int(d) not in (1, -1):
            return
        _stop = float(stop if stop is not None
                      else c[i] - d * atr[i])
        if not np.isfinite(_stop) or not np.isfinite(c[i]):
            return
        out[name].append((m.end[i], int(d), _stop, float(c[i])))

    # supertrend ATR10 x3 (same as round 1)
    atr10 = atr_series(h, lo, c, period=10) \
        if "period" in atr_series.__code__.co_varnames else atr
    hl2 = (h + lo) / 2
    up_band, lo_band = hl2 + 3 * atr10, hl2 - 3 * atr10
    st_dir = np.ones(len(c), dtype=int)
    fu, fl = up_band.copy(), lo_band.copy()
    for i in range(1, len(c)):
        fu[i] = up_band[i] if (up_band[i] < fu[i - 1]
                               or c[i - 1] > fu[i - 1]) else fu[i - 1]
        fl[i] = lo_band[i] if (lo_band[i] > fl[i - 1]
                               or c[i - 1] < fl[i - 1]) else fl[i - 1]
        st_dir[i] = 1 if c[i] > fu[i - 1] else (
            -1 if c[i] < fl[i - 1] else st_dir[i - 1])
    ema9, ema21 = _ema(c, 9), _ema(c, 21)
    hh14 = pd.Series(h).rolling(14).max().to_numpy()
    ll14 = pd.Series(lo).rolling(14).min().to_numpy()
    willr = -100 * (hh14 - c) / np.maximum(hh14 - ll14, 1e-12)
    tp = (h + lo + c) / 3
    mf = tp * vol
    pos = np.where(np.diff(tp, prepend=tp[0]) > 0, mf, 0.0)
    neg = np.where(np.diff(tp, prepend=tp[0]) < 0, mf, 0.0)
    mfi = 100 - 100 / (1 + pd.Series(pos).rolling(14).sum().to_numpy()
                       / np.maximum(pd.Series(neg).rolling(14)
                                    .sum().to_numpy(), 1e-12))
    # aroon 25
    aroon_up = np.full(len(c), np.nan)
    aroon_dn = np.full(len(c), np.nan)
    for i in range(25, len(c)):
        aroon_up[i] = 100 * (25 - (25 - np.argmax(h[i - 25:i + 1]))) / 25
        aroon_dn[i] = 100 * (25 - (25 - np.argmin(lo[i - 25:i + 1]))) / 25
    # parabolic SAR 0.02/0.2
    sar = np.full(len(c), np.nan)
    sar_dir = np.ones(len(c), dtype=int)
    if len(c) > 2:
        sar[1] = lo[0]
        ep, af = h[1], 0.02
        for i in range(2, len(c)):
            prev = sar[i - 1] + af * (ep - sar[i - 1])
            if sar_dir[i - 1] > 0:
                prev = min(prev, lo[i - 1], lo[i - 2])
                if lo[i] < prev:
                    sar_dir[i], sar[i], ep, af = -1, ep, lo[i], 0.02
                else:
                    sar_dir[i], sar[i] = 1, prev
                    if h[i] > ep:
                        ep, af = h[i], min(af + 0.02, 0.2)
            else:
                prev = max(prev, h[i - 1], h[i - 2])
                if h[i] > prev:
                    sar_dir[i], sar[i], ep, af = 1, ep, h[i], 0.02
                else:
                    sar_dir[i], sar[i] = -1, prev
                    if lo[i] < ep:
                        ep, af = lo[i], min(af + 0.02, 0.2)
    hma = _wma(2 * _wma(c, 10) - _wma(c, 20), 4)
    roc = np.full(len(c), np.nan)
    roc[14:] = (c[14:] / np.maximum(c[:-14], 1e-12) - 1) * 100
    mom = np.diff(c, prepend=c[0])
    tsi_num = _ema(_ema(mom, 25), 13)
    tsi_den = _ema(_ema(np.abs(mom), 25), 13)
    tsi = 100 * tsi_num / np.maximum(tsi_den, 1e-12)
    tsi_sig = _ema(tsi, 7)
    ao = (pd.Series(hl2).rolling(5).mean()
          - pd.Series(hl2).rolling(34).mean()).to_numpy()
    macd_line = _ema(c, 12) - _ema(c, 26)
    macd_hist = macd_line - _ema(macd_line, 9)
    bb_mid = pd.Series(c).rolling(20).mean()
    bb_sd = pd.Series(c).rolling(20).std()
    pctb = ((pd.Series(c) - (bb_mid - 2 * bb_sd))
            / np.maximum(4 * bb_sd, 1e-12)).to_numpy()
    # prior-day pivot
    day = pd.DatetimeIndex(m.df["time"]).floor("D")
    dfd = pd.DataFrame({"day": day, "h": h, "lo": lo, "c": c})
    daily = dfd.groupby("day").agg(hh=("h", "max"), ll=("lo", "min"),
                                   cc=("c", "last"))
    piv_day = (daily.hh + daily.ll + daily.cc) / 3
    pivot = day.map(piv_day.shift(1)).to_numpy(float)
    obv = np.cumsum(np.sign(mom) * vol)
    obv_ema = _ema(obv, 20)

    def cross(name, i, series, level, d_up=1):
        if np.isnan(series[i]) or np.isnan(series[i - 1]):
            return
        if series[i - 1] <= level < series[i]:
            add(name, i, d_up)
        if series[i - 1] >= level > series[i]:
            add(name, i, -d_up)

    for i in range(210, len(c)):
        if st_dir[i] != st_dir[i - 1]:
            add("supertrend_flip", i, int(st_dir[i]),
                fl[i] if st_dir[i] > 0 else fu[i])
        if ema9[i - 1] <= ema21[i - 1] and ema9[i] > ema21[i]:
            add("ema_cross_9_21", i, 1, ema21[i] - atr[i])
        if ema9[i - 1] >= ema21[i - 1] and ema9[i] < ema21[i]:
            add("ema_cross_9_21", i, -1, ema21[i] + atr[i])
        if not np.isnan(willr[i]):
            if willr[i - 1] >= -20 > willr[i]:
                add("williams_r", i, -1)
            if willr[i - 1] <= -80 < willr[i]:
                add("williams_r", i, 1)
        if not np.isnan(mfi[i]):
            if mfi[i - 1] >= 80 > mfi[i]:
                add("mfi_cross", i, -1)
            if mfi[i - 1] <= 20 < mfi[i]:
                add("mfi_cross", i, 1)
        if not np.isnan(aroon_up[i]):
            if aroon_up[i - 1] <= aroon_dn[i - 1] \
                    and aroon_up[i] > aroon_dn[i] and aroon_up[i] > 50:
                add("aroon_cross", i, 1)
            if aroon_dn[i - 1] <= aroon_up[i - 1] \
                    and aroon_dn[i] > aroon_up[i] and aroon_dn[i] > 50:
                add("aroon_cross", i, -1)
        if sar_dir[i] != sar_dir[i - 1] and not np.isnan(sar[i]):
            add("sar_flip", i, int(sar_dir[i]), sar[i])
        if not np.isnan(hma[i]) and not np.isnan(hma[i - 2]):
            s_now, s_prev = hma[i] - hma[i - 1], hma[i - 1] - hma[i - 2]
            if s_prev <= 0 < s_now:
                add("hull_slope", i, 1, hma[i] - atr[i])
            if s_prev >= 0 > s_now:
                add("hull_slope", i, -1, hma[i] + atr[i])
        cross("roc_zero", i, roc, 0.0)
        if tsi[i - 1] <= tsi_sig[i - 1] and tsi[i] > tsi_sig[i]:
            add("tsi_cross", i, 1)
        if tsi[i - 1] >= tsi_sig[i - 1] and tsi[i] < tsi_sig[i]:
            add("tsi_cross", i, -1)
        cross("ao_zero", i, ao, 0.0)
        cross("macd_hist_flip", i, macd_hist, 0.0)
        if not np.isnan(pctb[i]):
            if pctb[i - 1] >= 1 > pctb[i]:
                add("bb_reversion", i, -1)
            if pctb[i - 1] <= 0 < pctb[i]:
                add("bb_reversion", i, 1)
        if not np.isnan(pivot[i]):
            if c[i - 1] <= pivot[i] and c[i] > pivot[i]:
                add("pivot_reclaim", i, 1, pivot[i] - 0.5 * atr[i])
            if c[i - 1] >= pivot[i] and c[i] < pivot[i]:
                add("pivot_reclaim", i, -1, pivot[i] + 0.5 * atr[i])
        if obv[i - 1] <= obv_ema[i - 1] and obv[i] > obv_ema[i]:
            add("obv_ema", i, 1)
        if obv[i - 1] >= obv_ema[i - 1] and obv[i] < obv_ema[i]:
            add("obv_ema", i, -1)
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
    _refusal = _out_refusal(dest / "indicators2.json")
    if _refusal is not None:
        print(_refusal, file=sys.stderr)
        return 2
    fr = {tf: Frame(tf) for tf in ("M1", "M5", "M15", "H4", "D1")}
    shapes = setups(fr)
    bos1 = bos_events(fr["M1"].df)
    bos1_t = np.array([fr["M1"].end[i] for i, _ in bos1])
    ha5_o, ha5_h, ha5_l, ha5_c = fr["M5"].ha

    def ema_bias(t, d):
        for tf in ("D1", "H4"):
            f = fr[tf]
            i = f.closed_idx(t)
            if i < 200 or (f.c[i] - f.ema200[i]) * d <= 0:
                return False
        return True

    def ha_bias(t, d):
        f = fr["H4"]
        i = f.closed_idx(t)
        if i < 200:
            return False
        ha_o, _, _, ha_c = f.ha
        return (ha_c[i] - ha_o[i]) * d > 0 \
            and (ha_c[i] - f.ema200[i]) * d > 0

    def trigger_m1(t, d, stop):
        deadline = t + np.timedelta64(4, "h")
        j = int(np.searchsorted(bos1_t, t, side="right"))
        while j < len(bos1) and bos1_t[j] <= deadline:
            if bos1[j][1] != d:
                return None
            trig = bos1[j][0]
            break
        else:
            return None
        m5 = fr["M5"]
        a = int(np.searchsorted(m5.end, t, side="right"))
        b = int(np.searchsorted(m5.end, fr["M1"].end[trig],
                                side="right"))
        if len(m5.c[a:b]) and ((m5.c[a:b] - stop) * d <= 0).any():
            return None
        idx = m5.closed_idx(fr["M1"].end[trig])
        return idx, float(m5.c[idx])

    def trigger_ha(t, d, stop):
        m5 = fr["M5"]
        deadline = t + np.timedelta64(4, "h")
        a = int(np.searchsorted(m5.end, t, side="right"))
        for k in range(a, len(m5.c)):
            if m5.end[k] > deadline or (m5.c[k] - stop) * d <= 0:
                return None
            rng = max(ha5_h[k] - ha5_l[k], 1e-12)
            if (ha5_c[k] - ha5_o[k]) * d <= 0:
                continue
            wick = (ha5_h[k] - max(ha5_o[k], ha5_c[k])) if d > 0 \
                else (min(ha5_o[k], ha5_c[k]) - ha5_l[k])
            if wick <= 0.25 * rng:
                return k, float(m5.c[k])
        return None

    out = {}
    for shape, rows in shapes.items():
        variants = ["solo", "hier_m1", "hier_ha_both"] + (
            ["hier_m1_counter"] if shape in REVERSAL else [])
        res = {v: [] for v in variants}
        busy = {v: None for v in variants}
        for (t, d, stop, price) in rows:
            m5 = fr["M5"]
            s = m5.closed_idx(t)
            if s < 0:
                continue
            plans = {"solo": (s, price)}
            if ema_bias(t, d):
                tb = trigger_m1(t, d, stop)
                if tb:
                    plans["hier_m1"] = tb
            if ha_bias(t, d):
                th = trigger_ha(t, d, stop)
                if th:
                    plans["hier_ha_both"] = th
            if shape in REVERSAL and ema_bias(t, -d):
                tb = trigger_m1(t, d, stop)
                if tb:
                    plans["hier_m1_counter"] = tb
            for v, (idx, entry) in plans.items():
                if busy[v] is not None and m5.end[idx] <= busy[v]:
                    continue
                r, exit_t = simulate_m5(fr, idx, d, entry, stop)
                if r is None:
                    continue
                res[v].append(r)
                busy[v] = exit_t
        out[shape] = {v: named_row(summ(res[v]), _hier.SPREAD, overlap=("exit_time_per_variant_v1", "per_shape_variant"))
                  for v in variants}
        out[shape]["_setups"] = len(rows)
        print(shape, json.dumps(out[shape], allow_nan=False), flush=True)
    if not sum(v.get("_setups", 0) for v in out.values()
               if isinstance(v, dict)):
        print("INCONCLUSIVE: zero setups — report not "
              "overwritten")
        return 3
    _refusal = _out_refusal(dest / "indicators2.json")
    if _refusal is not None:
        print(_refusal, file=sys.stderr)
        return 2
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "indicators2.json").write_text(
        json.dumps(out, indent=2, default=str, allow_nan=False), encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
