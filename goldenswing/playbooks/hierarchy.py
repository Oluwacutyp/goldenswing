"""Multi-timeframe hierarchy earners (hierarchy lane 2026-12-12).

Owner correction: single-timeframe measurement called shapes dead
that were never measured the way a trader runs them.  Measured
predeclared (scripts/hierarchy_variants.py, real export, $0.24
spread, stop-first, sequenced HTF bias -> setup -> LTF trigger,
Heikin Ashi approaches included), five hierarchy shapes earned
(exp > 0, both halves > 0, n >= 30) and are registered live:

- ``macd_hier_m1``  MACD engine setups (engine-only) inside
  D1+H4 EMA200 bias, M1 BOS trigger sequence:
  +0.191R PF 1.36 n=144 halves +0.122/+0.261.  The MACD engine
  solo stays unregistered (-0.101R unified exits); in hierarchy
  it earns.
- ``cisd_ha_hier``  CISD setups, H4 Heikin Ashi bias, M5 HA
  trigger: +0.189R PF 1.39 n=50 halves +0.319/+0.059.
- ``cloud_hier_m1``  Ichimoku cloud-break setups, EMA bias,
  M1 BOS trigger: +0.319R PF 1.67 n=37 halves +0.497/+0.152.
- ``cloud_ha_hier``  cloud-break, HA bias + HA trigger:
  +0.192R PF 1.39 n=30 halves +0.367/+0.019 (thin, named).
- ``fib_hier_m1``  fib-continuation setups (50-61.8% zone hold),
  EMA bias, M1 BOS trigger: +0.099R PF 1.18 n=86
  halves +0.126/+0.073.

- ``sweep_reversal_ha_hier``  gate-passing sweep_reversal
  setups, H4 HA bias + M5 HA trigger: +0.116R PF 1.25 n=36
  halves +0.065/+0.168 (deadcensus lane; solo -0.035R).
- ``ifvg_hier_m1``  M15 inversion-FVG setups, EMA bias, M1 BOS
  trigger: +0.316R PF 1.66 n=55 halves +0.436/+0.200
  (deadcensus lane; raw iFVG was the worst SMC trigger solo).
- ``rsi_div_counter_m1``  M15 RSI-divergence setups against
  D1+H4 EMA200 bias (fade the HTF extension), M1 BOS trigger
  in the trade direction: +0.250R PF 1.50 n=119 halves
  +0.245/+0.256 (deadcensus lane; divergence was never
  measured in any record before).
- ``stochrsi_hier_m1``  M15 StochRSI 80/20 cross setups, EMA
  bias, M1 BOS trigger: +0.291R PF 1.60 n=161 halves
  +0.188/+0.393 (deadcensus lane).

``fib_hier_m1`` target upgraded 2026-12-12 (deadcensus lane):
the 1.618 extension of the impulse leg on the same hierarchy
entries measured +0.280R PF 1.37 n=77 halves +0.226/+0.333 vs
1.5R control +0.099R — extension targets were dead on solo
entries, they earn on hierarchy entries.  Target at/behind
entry skips the trade (measured funnel).

Dead after hierarchy+HA measurement (named, not wired):
reaction, wedge, retracement_trap, v_reversal, fvg_limit
(non-H4), two_touch, ob_retest — no variant met the wire rule;
several positive-but-thin cells are in the lane record.

Pipeline is the measured one: bias from last closed HTF bar,
trigger within 4h of setup close, opposite BOS first kills,
close beyond stop before trigger kills, entry at trigger close
(M5 close for M1 triggers), stop = setup stop, target 1.5R,
timeout 288 M5 bars.  Live scan windows tail-limit the setup
frames (earner precedent); without threaded frames a producer
returns [] — hierarchy cannot be measured, never guessed.
"""
from __future__ import annotations

import hashlib
from typing import ClassVar

import numpy as np
import pandas as pd

from ..backtest.harness import Outcome
from ..contextmap import HuntingGround
from ..golden.detector import GoldenSignal
from ..live.atr import atr_series
from .base import Candidate, EngineContext, Playbook
from .inversion import InversionPlaybook
from .macd_momentum import MacdMomentumPlaybook
from .market_maker import gen_triggers
from .owner_method import Trigger, bos_events, simulate, swings
from .owner_shape import SLEEVE_BASE_SCORE, OwnerShapePlaybook, floor_legs
from .qm_m5 import QMM5Playbook
from .strategy_breadth import ichimoku_trades
from .sweep_reversal import SweepReversalPlaybook

TF_MIN = {"M1": 1, "M5": 5, "M15": 15, "H1": 60, "H4": 240,
          "D1": 1440}
_TIMEOUT = 288


def heikin_ashi(df):
    o = df["open"].to_numpy(float); h = df["high"].to_numpy(float)
    lo = df["low"].to_numpy(float); c = df["close"].to_numpy(float)
    ha_c = (o + h + lo + c) / 4.0
    ha_o = np.empty_like(ha_c)
    if len(c):
        ha_o[0] = (o[0] + c[0]) / 2.0
        for i in range(1, len(c)):
            ha_o[i] = (ha_o[i - 1] + ha_c[i - 1]) / 2.0
    ha_h = np.maximum(np.maximum(h, ha_o), ha_c)
    ha_l = np.minimum(np.minimum(lo, ha_o), ha_c)
    return ha_o, ha_h, ha_l, ha_c


def _norm(df):
    if df is None or len(df) == 0:
        return None
    if "time" in df.columns:
        if pd.api.types.is_datetime64_any_dtype(df["time"]):
            return df.reset_index(drop=True)
        out = df.copy()
        out["time"] = pd.to_datetime(df["time"], utc=True)
        return out.reset_index(drop=True)
    out = df.copy()
    out["time"] = pd.DatetimeIndex(df.index)
    return out.reset_index(drop=True)


class _F:
    """Frame with bar-end times, EMA200, Heikin Ashi."""

    def __init__(self, tf, df):
        self.tf = tf
        self.df = df
        self.end = (df["time"]
                    + pd.Timedelta(minutes=TF_MIN[tf])).to_numpy()
        self.o, self.h, self.lo, self.c = [
            df[x].to_numpy(float)
            for x in ("open", "high", "low", "close")]
        self.ema200 = pd.Series(self.c).ewm(
            span=200, adjust=False).mean().to_numpy()
        self.ha = heikin_ashi(df)

    def closed_idx(self, t):
        return int(np.searchsorted(self.end, t, side="right")) - 1


# -- shared frame-prep cache (perf lane 2026-12-12) ----------------
# Every hierarchy earner is a fresh instance on every close, and
# each rebuilt identical _F frames (EMA200 + Heikin Ashi over up
# to 10k M5 bars), identical M1/M5 BOS events, and identical
# candle-taxonomy scans — 39 earners, same frames, same close.
# Cache keyed by a content hash of time+OHLC (a revised forming
# bar changes the hash, so no stale prep can be served), bounded
# so memory stays flat on the 2GB box.  Cached objects are only
# ever read by the setup collectors.
_PREP_CACHE: dict = {}
_PREP_CACHE_MAX = 32


def _frame_key(tf, df):
    h = hashlib.blake2b(digest_size=16)
    h.update(tf.encode())
    h.update(pd.DatetimeIndex(df["time"]).asi8.tobytes())
    for col in ("open", "high", "low", "close"):
        h.update(df[col].to_numpy(float).tobytes())
    return h.hexdigest()


def _cached(key, build):
    hit = _PREP_CACHE.get(key)
    if hit is not None:
        return hit
    if len(_PREP_CACHE) >= _PREP_CACHE_MAX:
        _PREP_CACHE.clear()
    val = build()
    _PREP_CACHE[key] = val
    return val


def _prep_frame(tf, df):
    return _cached(("F", _frame_key(tf, df)), lambda: _F(tf, df))


def _prep_bos(f: _F):
    return _cached(("bos", _frame_key(f.tf, f.df)),
                   lambda: bos_events(f.df))


def fib_setups(m15: _F):
    h, lo, c = m15.h, m15.lo, m15.c
    atr = atr_series(h, lo, c)
    sw = swings(h, lo)
    out, used = [], set()
    for a in range(len(sw)):
        for b in range(a + 1, min(a + 4, len(sw))):
            (ia, pa, ka), (ib, pb, kb) = sw[a], sw[b]
            if ka == kb or ib - ia > 24 or ib + 2 >= len(c):
                continue
            d = 1 if pb > pa else -1
            if abs(pb - pa) < 3 * atr[ib] or (ib, d) in used:
                continue
            lvl618 = pb - d * 0.618 * abs(pb - pa)
            lvl50 = pb - d * 0.50 * abs(pb - pa)
            for k in range(ib + 3, min(len(c), ib + 60)):
                if (c[k] - lvl618) * d < 0:
                    break
                if (lo[k] <= lvl50 if d > 0 else h[k] >= lvl50):
                    out.append((m15.end[k], d,
                                float(lvl618 - d * 0.1 * atr[k]),
                                float(c[k]),
                                float(pa + 1.618 * (pb - pa))))
                    used.add((ib, d))
                    break
    return out


def bpr_setups(m15: _F):
    """M15 balanced price range (SMC-depth lane, predeclared):
    bullish FVG overlapped within 40 FVGs by a bearish FVG (or
    reverse); setup in the second FVG direction, stop beyond
    the first zone far edge + 0.25 ATR."""
    h, lo, c = m15.h, m15.lo, m15.c
    atr = atr_series(h, lo, c)
    fvgs = []
    for i in range(2, len(c)):
        if lo[i] > h[i - 2]:
            fvgs.append((i, 1, h[i - 2], lo[i]))
        if h[i] < lo[i - 2]:
            fvgs.append((i, -1, h[i], lo[i - 2]))
    out = []
    for a in range(len(fvgs)):
        _i1, s1, lo1, hi1 = fvgs[a]
        for b in range(a + 1, min(a + 40, len(fvgs))):
            i2, s2, lo2, hi2 = fvgs[b]
            if s2 != -s1 and lo1 < hi2 and lo2 < hi1:
                stop = (lo1 - 0.25 * atr[i2]) if s2 > 0 \
                    else (hi1 + 0.25 * atr[i2])
                out.append((m15.end[i2], s2, float(stop),
                            float(c[i2])))
                break
    return out


def eqraid_setups(m15: _F):
    """M15 equal highs/lows liquidity raid (SMC-depth lane):
    two fractal swings within 0.1 ATR, level swept with close
    back inside; setup against the raid."""
    h, lo, c = m15.h, m15.lo, m15.c
    atr = atr_series(h, lo, c)
    hs, ls = [], []
    for i in range(3, len(c) - 3):
        if h[i] == max(h[i - 3:i + 4]):
            hs.append(i)
        if lo[i] == min(lo[i - 3:i + 4]):
            ls.append(i)
    out = []
    for a in range(len(hs) - 1):
        i, j = hs[a], hs[a + 1]
        if abs(h[i] - h[j]) < 0.1 * atr[j] and j - i < 96:
            lvl = max(h[i], h[j])
            for k in range(j + 3, min(j + 96, len(c))):
                if h[k] > lvl and c[k] < lvl:
                    out.append((m15.end[k], -1,
                                float(h[k] + 0.25 * atr[k]),
                                float(c[k])))
                    break
    for a in range(len(ls) - 1):
        i, j = ls[a], ls[a + 1]
        if abs(lo[i] - lo[j]) < 0.1 * atr[j] and j - i < 96:
            lvl = min(lo[i], lo[j])
            for k in range(j + 3, min(j + 96, len(c))):
                if lo[k] < lvl and c[k] > lvl:
                    out.append((m15.end[k], 1,
                                float(lo[k] - 0.25 * atr[k]),
                                float(c[k])))
                    break
    return out


def ifvg_setups(m15: _F):
    """M15 inversion FVG (deadcensus predeclared definition)."""
    h, lo, c = m15.h, m15.lo, m15.c
    out = []
    for i in range(2, len(c)):
        if h[i] < lo[i - 2]:
            top, bot = lo[i - 2], h[i]
            for k in range(i + 1, min(len(c), i + 49)):
                if c[k] > top:
                    out.append((m15.end[k], 1, float(bot),
                                float(c[k])))
                    break
                if c[k] < bot:
                    break
        elif lo[i] > h[i - 2]:
            top, bot = lo[i], h[i - 2]
            for k in range(i + 1, min(len(c), i + 49)):
                if c[k] < bot:
                    out.append((m15.end[k], -1, float(top),
                                float(c[k])))
                    break
                if c[k] > top:
                    break
    return out


def _rsi14(c):
    d = np.diff(c, prepend=c[0])
    up = np.where(d > 0, d, 0.0)
    dn = np.where(d < 0, -d, 0.0)
    au = pd.Series(up).ewm(alpha=1 / 14, adjust=False).mean()
    ad = pd.Series(dn).ewm(alpha=1 / 14, adjust=False).mean()
    return (100 - 100 / (1 + au / ad.replace(0, np.nan))
            ).to_numpy()


def divergence_setups(m15: _F):
    """M15 RSI divergence at fractal swings (deadcensus)."""
    h, lo, c = m15.h, m15.lo, m15.c
    r = _rsi14(c)
    atr = atr_series(h, lo, c)
    sw = swings(h, lo)
    out = []
    for a in range(len(sw)):
        for b in range(a + 1, len(sw)):
            (ia, pa, ka), (ib, pb, kb) = sw[a], sw[b]
            if ib - ia > 60:
                break
            if ka != kb or ib - ia < 5 or ib + 2 >= len(c):
                continue
            k = ib + 2
            if ka == 1 and pb > pa and r[ib] < r[ia]:
                out.append((m15.end[k], -1,
                            float(pb + 0.1 * atr[k]),
                            float(c[k])))
            elif ka == -1 and pb < pa and r[ib] > r[ia]:
                out.append((m15.end[k], 1,
                            float(pb - 0.1 * atr[k]),
                            float(c[k])))
    return out


def stochrsi_setups(m15: _F):
    """M15 StochRSI cross down 80 / up 20 (deadcensus)."""
    h, lo, c = m15.h, m15.lo, m15.c
    r = pd.Series(_rsi14(c))
    mn = r.rolling(14).min()
    mx = r.rolling(14).max()
    stoch = (r - mn) / (mx - mn).replace(0, np.nan) * 100
    k = stoch.rolling(3).mean().to_numpy()
    atr = atr_series(h, lo, c)
    out = []
    for i in range(1, len(c)):
        if np.isnan(k[i]) or np.isnan(k[i - 1]):
            continue
        if k[i - 1] >= 80 > k[i]:
            out.append((m15.end[i], -1, float(c[i] + atr[i]),
                        float(c[i])))
        elif k[i - 1] <= 20 < k[i]:
            out.append((m15.end[i], 1, float(c[i] - atr[i]),
                        float(c[i])))
    return out


def sweep_reversal_setups(h1: _F):
    """Gate-passing sweep_reversal candidates (deadcensus:
    context, score, geometry floor, friction — hierarchy-lane
    registry gate)."""
    from ..execution.friction_gate import assess_entry_friction
    from ..execution.geometry_floor import assess_geometry
    from ..reader.reader import MarketReader
    from .sweep_reversal import SweepReversalPlaybook
    df = h1.df.set_index(pd.DatetimeIndex(h1.df["time"]))
    pb = SweepReversalPlaybook()
    ctx = EngineContext(df=df, states=MarketReader().read(df),
                        years=1.0, instrument="XAUUSD")
    out = []
    for cand in pb.candidates(ctx):
        sig = cand.outcome.signal
        try:
            ok, _ = pb.check_context(cand, ctx)
        except Exception:  # noqa: BLE001
            ok = False
        entry = sig.entry_ref or (
            sum(sig.entry_zone) / 2 if sig.entry_zone else 0)
        geo = assess_geometry(
            entry=entry, invalidation=sig.invalidation,
            targets=sig.targets, direction=sig.direction,
            atr=sig.atr)
        fric = assess_entry_friction(
            entry=entry, stop=sig.broker_stop or sig.invalidation,
            spread_price=0.24)
        if ok and cand.base_score >= pb.live_threshold \
                and not geo.refused \
                and not getattr(fric, "refused", False):
            i = cand.entry_index
            out.append((h1.end[i], int(sig.direction),
                        float(sig.broker_stop
                              or sig.invalidation),
                        float(h1.c[i])))
    return out


def indicator_setups(m15: _F, shape: str):
    """M15 indicator setups (indicators lane, exact measured
    definitions of scripts/indicator_variants.py)."""
    h, lo, c = m15.h, m15.lo, m15.c
    atr = atr_series(h, lo, c)
    r = _rsi14(c)
    out = []
    def add(i, d, stop=None):
        out.append((m15.end[i], d,
                    float(stop if stop is not None
                          else c[i] - d * atr[i]), float(c[i])))
    hh = pd.Series(h).rolling(14).max()
    ll = pd.Series(lo).rolling(14).min()
    stoch = ((pd.Series(c) - ll)
             / (hh - ll).replace(0, np.nan) * 100
             ).rolling(3).mean().to_numpy()
    tp = (h + lo + c) / 3
    sma_tp = pd.Series(tp).rolling(20).mean()
    md = pd.Series(tp).rolling(20).apply(
        lambda x: np.mean(np.abs(x - x.mean())), raw=True)
    cci = ((pd.Series(tp) - sma_tp)
           / (0.015 * md.replace(0, np.nan))).to_numpy()
    vol = m15.df["tick_volume"].to_numpy(float) \
        if "tick_volume" in m15.df else np.ones(len(c))
    day = pd.DatetimeIndex(m15.df["time"]).floor("D")
    vwap = (pd.Series(tp * vol).groupby(day).cumsum().to_numpy()
            / pd.Series(vol).groupby(day).cumsum().to_numpy())
    ema20 = pd.Series(c).ewm(span=20, adjust=False).mean().to_numpy()
    bb_mid = pd.Series(c).rolling(20).mean()
    bb_sd = pd.Series(c).rolling(20).std()
    bb_up = (bb_mid + 2 * bb_sd).to_numpy()
    bb_lo = (bb_mid - 2 * bb_sd).to_numpy()
    width = (bb_up - bb_lo) / np.maximum(bb_mid.to_numpy(), 1e-9)
    width_pct = pd.Series(width).rolling(100).rank(
        pct=True).to_numpy()
    up_m = np.diff(h, prepend=h[0])
    dn_m = -np.diff(lo, prepend=lo[0])
    plus = np.where((up_m > dn_m) & (up_m > 0), up_m, 0.0)
    minus = np.where((dn_m > up_m) & (dn_m > 0), dn_m, 0.0)
    def wilder(x):
        return pd.Series(x).ewm(alpha=1 / 14,
                                adjust=False).mean().to_numpy()
    pdi = 100 * wilder(plus) / np.maximum(atr, 1e-9)
    mdi = 100 * wilder(minus) / np.maximum(atr, 1e-9)
    dx = 100 * np.abs(pdi - mdi) / np.maximum(pdi + mdi, 1e-9)
    adx = pd.Series(dx).ewm(alpha=1 / 14,
                            adjust=False).mean().to_numpy()
    don_h = pd.Series(h).rolling(20).max().shift(1).to_numpy()
    don_l = pd.Series(lo).rolling(20).min().shift(1).to_numpy()
    poc = np.full(len(c), np.nan)
    if shape == "poc_reclaim":
        for i in range(200, len(c)):
            seg_c, seg_v = c[i - 200:i], vol[i - 200:i]
            bins = np.linspace(seg_c.min(), seg_c.max(), 51)
            idx = np.clip(np.digitize(seg_c, bins) - 1, 0, 49)
            w = np.bincount(idx, weights=seg_v, minlength=50)
            poc[i] = (bins[w.argmax()]
                      + bins[w.argmax() + 1]) / 2
    for i in range(210, len(c)):
        if shape == "rsi_cross":
            if r[i - 1] >= 70 > r[i]: add(i, -1)
            if r[i - 1] <= 30 < r[i]: add(i, 1)
        elif shape == "rsi_50":
            if r[i - 1] <= 50 < r[i]: add(i, 1)
            if r[i - 1] >= 50 > r[i]: add(i, -1)
        elif shape == "stoch_cross" and not np.isnan(stoch[i]):
            if stoch[i - 1] >= 80 > stoch[i]: add(i, -1)
            if stoch[i - 1] <= 20 < stoch[i]: add(i, 1)
        elif shape == "cci_cross" and not np.isnan(cci[i]):
            if cci[i - 1] >= 100 > cci[i]: add(i, -1)
            if cci[i - 1] <= -100 < cci[i]: add(i, 1)
        elif shape == "vwap_reclaim":
            if c[i - 1] <= vwap[i - 1] and c[i] > vwap[i]:
                add(i, 1, vwap[i] - 0.5 * atr[i])
            if c[i - 1] >= vwap[i - 1] and c[i] < vwap[i]:
                add(i, -1, vwap[i] + 0.5 * atr[i])
        elif shape == "poc_reclaim" and not np.isnan(poc[i]):
            if c[i - 1] <= poc[i - 1] and c[i] > poc[i]:
                add(i, 1, poc[i] - 0.5 * atr[i])
            if c[i - 1] >= poc[i - 1] and c[i] < poc[i]:
                add(i, -1, poc[i] + 0.5 * atr[i])
        elif shape == "keltner_break":
            if c[i] > ema20[i] + 2 * atr[i] and \
                    c[i - 1] <= ema20[i - 1] + 2 * atr[i - 1]:
                add(i, 1, ema20[i])
            if c[i] < ema20[i] - 2 * atr[i] and \
                    c[i - 1] >= ema20[i - 1] - 2 * atr[i - 1]:
                add(i, -1, ema20[i])
        elif shape == "bb_squeeze_break" and width_pct[i - 1] < 0.2:
            if c[i] > bb_up[i]: add(i, 1, float(bb_mid.iloc[i]))
            if c[i] < bb_lo[i]: add(i, -1, float(bb_mid.iloc[i]))
        elif shape == "donchian_break":
            if c[i] > don_h[i] and c[i - 1] <= don_h[i - 1]:
                add(i, 1, don_l[i])
            if c[i] < don_l[i] and c[i - 1] >= don_l[i - 1]:
                add(i, -1, don_h[i])
        elif shape == "adx_trend_pullback" and adx[i] > 25:
            if pdi[i] > mdi[i] and c[i - 1] <= ema20[i - 1] \
                    and c[i] > ema20[i]:
                add(i, 1, ema20[i] - atr[i])
            if mdi[i] > pdi[i] and c[i - 1] >= ema20[i - 1] \
                    and c[i] < ema20[i]:
                add(i, -1, ema20[i] + atr[i])
    return out


def candle_setups(f: _F, pattern: str, ha_candles: bool = False):
    """Candlestick-pattern setups (candle-hier lane 2026-12-12,
    predeclared in scripts/candle_hier_variants.py): taxonomy
    pattern completing on the setup frame, direction from the
    taxonomy (indecision names never produced), stop beyond the
    3-bar pattern extreme -/+ 0.1 ATR.  ``ha_candles`` runs the
    same taxonomy on Heikin Ashi OHLC of the setup frame; stop
    still from real bars (the level that invalidates)."""
    from ..live.candle_taxonomy import patterns_at
    atr = atr_series(f.h, f.lo, f.c)
    if ha_candles:
        o, h, lo, c = f.ha
    else:
        o, h, lo, c = f.o, f.h, f.lo, f.c

    def _scan():
        return [(i, name, d)
                for i in range(210, len(f.c))
                for name, d in patterns_at(
                    o, h, lo, c, float(atr[i]), i)]

    hits = _cached(("candle", _frame_key(f.tf, f.df), ha_candles),
                   _scan)
    out = []
    for i, name, d in hits:
        if name != pattern or d == 0:
            continue
        if d > 0:
            stop = float(f.lo[max(0, i - 2):i + 1].min()
                         - 0.1 * atr[i])
        else:
            stop = float(f.h[max(0, i - 2):i + 1].max()
                         + 0.1 * atr[i])
        out.append((f.end[i], int(d), stop, float(f.c[i])))
    return out


class _HierarchyBase(Playbook):
    live = True
    live_threshold = 0.0
    session_scope = "any"
    hunting_ground = HuntingGround()
    regime_scope = "both"
    target_r = 1.5
    measured = ""
    shape = ""
    base_cls = None
    base_tf = ""
    base_route = ""
    bias_kind = "ema"       # ema | ha | ema_counter
    trigger_kind = "m1_bos"  # m1_bos | ha_m5
    _scan_tf: ClassVar[str] = "M5"

    def __init__(self, *, spread: float = 0.24) -> None:
        self.spread = float(spread)
        self._fr = {}

    def set_frames(self, m5_df=None, h1_df=None, h4_df=None,
                   d1_df=None, m15_df=None, m1_df=None) -> None:
        for tf, df in (("M5", m5_df), ("H1", h1_df), ("H4", h4_df),
                       ("D1", d1_df), ("M15", m15_df),
                       ("M1", m1_df)):
            self._fr[tf] = _norm(df)

    # -- setup collectors: (close_time, dir, stop, price) --------
    def _setups(self, fr):
        if self.shape == "macd":
            m1 = fr["M1"]
            df = m1.df.set_index(pd.DatetimeIndex(m1.df["time"]))
            ctx = EngineContext(df=df, states=[], years=1.0,
                                instrument="XAUUSD")
            return [(m1.end[cand.entry_index],
                     int(cand.outcome.signal.direction),
                     float(cand.outcome.signal.invalidation),
                     float(m1.c[cand.entry_index]))
                    for cand in MacdMomentumPlaybook().candidates(ctx)]
        if self.shape == "cisd":
            m15 = fr["M15"]
            return [(m15.end[t.index], int(t.direction),
                     float(t.stop), float(m15.c[t.index]))
                    for t in gen_triggers(m15.df)
                    if t.kind == "cisd"]
        if self.shape == "cloud":
            m15 = fr["M15"]
            ich = ichimoku_trades(m15.df, fr["H1"].df, fr["H4"].df)
            return [(m15.end[i], int(d), float(stop),
                     float(m15.c[i]))
                    for (i, d, stop, _n)
                    in ich.get("cloud_break_nobias", [])]
        if self.shape == "fib":
            return fib_setups(fr["M15"])
        if self.shape == "ifvg":
            return ifvg_setups(fr["M15"])
        if self.shape == "bpr":
            return bpr_setups(fr["M15"])
        if self.shape == "eqraid":
            return eqraid_setups(fr["M15"])
        if self.shape == "divergence":
            return divergence_setups(fr["M15"])
        if self.shape == "stochrsi":
            return stochrsi_setups(fr["M15"])
        if self.shape.startswith("ind:"):
            return indicator_setups(fr["M15"], self.shape[4:])
        if self.shape.startswith(("candle:", "candleha:")):
            ha = self.shape.startswith("candleha:")
            _k, tf, pattern = self.shape.split(":", 2)
            return candle_setups(fr[tf], pattern, ha_candles=ha)
        if self.base_cls is not None:
            return self._registry_setups(fr)
        return []

    def _registry_setups(self, fr):
        """Hierarchy2 earners: the base playbook's own candidates
        on its native frame, measured gates (score, geometry,
        friction; H1-roster context), exact pipeline of
        scripts/hierarchy2_variants.py."""
        import inspect

        from ..execution.friction_gate import assess_entry_friction
        from ..execution.geometry_floor import assess_geometry
        from ..reader.reader import MarketReader
        f = fr[self.base_tf]
        df = f.df.set_index(pd.DatetimeIndex(f.df["time"]))
        states = MarketReader().read(df) \
            if self.base_tf in ("H1", "H4", "D1") else []
        pb = self.base_cls()
        if hasattr(pb, "set_frames"):
            kw = {tf.lower() + "_df": fr[tf].df
                  for tf in fr if tf in TF_MIN}
            params = inspect.signature(pb.set_frames).parameters
            try:
                pb.set_frames(**{k: v for k, v in kw.items()
                                 if k in params})
            except TypeError:
                pb.set_frames(fr["M5"].df, fr.get("H1").df
                              if fr.get("H1") else None,
                              fr.get("H4").df
                              if fr.get("H4") else None)
        ctx = EngineContext(df=df, states=states, years=1.0,
                            instrument="XAUUSD")
        out = []
        for cand in pb.candidates(ctx):
            sig = cand.outcome.signal
            if cand.base_score < pb.live_threshold:
                continue
            if self.base_route == "h1_roster":
                try:
                    ok, _ = pb.check_context(cand, ctx)
                except Exception:  # noqa: BLE001
                    ok = False
                if not ok:
                    continue
            entry = sig.entry_ref or (
                sum(sig.entry_zone) / 2 if sig.entry_zone else 0)
            stop = float(sig.broker_stop or sig.invalidation)
            geo = assess_geometry(
                entry=entry, invalidation=sig.invalidation,
                targets=sig.targets, direction=sig.direction,
                atr=sig.atr)
            fric = assess_entry_friction(
                entry=entry, stop=stop, spread_price=self.spread)
            if geo.refused or getattr(fric, "refused", False):
                continue
            i = cand.entry_index
            if 0 <= i < len(f.c):
                out.append((f.end[i], int(sig.direction), stop,
                            float(f.c[i])))
        return out

    def _bias_ok(self, fr, t, d):
        if self.bias_kind == "ha":
            f = fr["H4"]
            i = f.closed_idx(t)
            if i < 200:
                return False
            ha_o, _h, _l, ha_c = f.ha
            return (ha_c[i] - ha_o[i]) * d > 0 and \
                (ha_c[i] - f.ema200[i]) * d > 0
        want = -d if self.bias_kind == "ema_counter" else d
        for tf in ("D1", "H4"):
            f = fr[tf]
            i = f.closed_idx(t)
            if i < 200 or (f.c[i] - f.ema200[i]) * want <= 0:
                return False
        return True

    def candidates(self, ctx: EngineContext) -> list[Candidate]:
        m5df = _norm(ctx.df)
        if m5df is None or len(m5df) < 320:
            return []
        need = {"M5": m5df, "H1": self._fr.get("H1"),
                "H4": self._fr.get("H4"), "D1": self._fr.get("D1"),
                "M15": self._fr.get("M15"), "M1": self._fr.get("M1")}
        if (self.shape in ("cisd", "cloud", "fib", "ifvg", "bpr",
                           "eqraid", "divergence", "stochrsi")
                or self.shape.startswith("ind:")) \
                and need["M15"] is None:
            return []
        if self.base_cls is not None and need.get(
                self.base_tf) is None:
            return []
        if self.shape.startswith(("candle:", "candleha:")) \
                and need.get(self.shape.split(":")[1]) is None:
            return []
        if self.shape == "macd" and need["M1"] is None:
            return []
        if self.trigger_kind == "m1_bos" and need["M1"] is None:
            return []
        if need["H4"] is None or need["D1"] is None:
            return []
        # live scan windows (tail), warmup preserved by size
        tail = {"M1": 30000, "M15": 4000, "H1": 4000}
        fr = {}
        for tf, df in need.items():
            if df is None:
                continue
            if tf in tail and len(df) > tail[tf]:
                df = df.iloc[-tail[tf]:].reset_index(drop=True)
            fr[tf] = _prep_frame(tf, df)
        m5 = fr["M5"]
        bos1 = _prep_bos(fr["M1"]) if "M1" in fr else []
        bos1_t = np.array([fr["M1"].end[i] for i, _ in bos1]) \
            if bos1 else np.array([], dtype="datetime64[ns]")
        bos5 = _prep_bos(m5) \
            if self.trigger_kind == "m5_bos" else []
        bos5_t = np.array([m5.end[i] for i, _ in bos5]) \
            if bos5 else np.array([], dtype="datetime64[ns]")
        ha_o, ha_h, ha_l, ha_c = m5.ha

        def trigger(t, d, stop):
            deadline = t + np.timedelta64(4, "h")
            if self.trigger_kind == "ha_m5":
                a = int(np.searchsorted(m5.end, t, side="right"))
                for k in range(a, len(m5.c)):
                    if m5.end[k] > deadline:
                        return None
                    if (m5.c[k] - stop) * d <= 0:
                        return None
                    rng = max(ha_h[k] - ha_l[k], 1e-12)
                    if (ha_c[k] - ha_o[k]) * d <= 0:
                        continue
                    opp = (ha_h[k] - max(ha_o[k], ha_c[k])) if d > 0 \
                        else (min(ha_o[k], ha_c[k]) - ha_l[k])
                    if opp <= 0.25 * rng:
                        return k, float(m5.c[k])
                return None
            if self.trigger_kind == "m5_bos":
                events, times_ev, ev_fr = bos5, bos5_t, m5
            else:
                events, times_ev, ev_fr = bos1, bos1_t, fr["M1"]
            j = int(np.searchsorted(times_ev, t, side="right"))
            trig = None
            while j < len(events) and times_ev[j] <= deadline:
                if events[j][1] != d:
                    return None
                trig = events[j][0]
                break
            if trig is None:
                return None
            a = int(np.searchsorted(m5.end, t, side="right"))
            b = int(np.searchsorted(m5.end, ev_fr.end[trig],
                                    side="right"))
            seg = m5.c[a:b]
            if len(seg) and ((seg - stop) * d <= 0).any():
                return None
            idx = m5.closed_idx(ev_fr.end[trig])
            if idx < 0:
                return None
            return idx, float(m5.c[idx])

        try:
            setups = sorted(self._setups(fr), key=lambda r: r[0])
        except Exception as exc:  # noqa: BLE001 — fail closed
            self.last_error = f"{type(exc).__name__}: {exc}"
            return []
        atr = atr_series(m5.h, m5.lo, m5.c)
        times = pd.DatetimeIndex(m5df["time"])
        out: list[Candidate] = []
        active_until = -1
        for setup in setups:
            t, d, stop = setup[0], setup[1], setup[2]
            setup_target = setup[4] if len(setup) > 4 else None
            if not self._bias_ok(fr, t, d):
                continue
            got = trigger(t, d, stop)
            if got is None:
                continue
            i, entry = got
            if i <= active_until or i >= len(m5df):
                continue
            risk = (entry - stop) * d
            if risk <= 0 or self.spread / risk > 0.10:
                continue
            if setup_target is not None:
                target = float(setup_target)
                if (target - entry) * d <= 0:
                    continue
            else:
                target = entry + d * self.target_r * risk
            trig = Trigger(self.shape, i, d, float(entry),
                           float(stop), float(target))
            sim = simulate(m5df, trig, spread=self.spread,
                           timeout=_TIMEOUT)
            if sim is None:
                if i != len(m5df) - 1:
                    continue
                sim = {"r": -self.spread / risk, "exit": i,
                       "why": "open"}
            exit_idx, why = int(sim["exit"]), str(sim["why"])
            if why == "timeout" and exit_idx == len(m5df) - 1 \
                    and i + 1 + _TIMEOUT > len(m5df):
                why = "open"
            active_until = exit_idx
            atr_i = float(atr[i])
            legs = floor_legs(entry, stop, target, d, atr_i)
            ev = {"trigger": self.shape, "bias": self.bias_kind,
                  "ltf_trigger": self.trigger_kind,
                  "measured": self.measured}
            context = {
                "entry": entry, "stop": stop, "target": target,
                "targets": [target], "direction": d, **legs,
                self.name: ev, "score": SLEEVE_BASE_SCORE,
                "score_kind": "sleeve_placeholder",
                "assessment": {
                    "verdict": ("signal" if legs["floor_passed"]
                                else "rejected"),
                    "render": (
                        f"{self.name} {'LONG' if d > 0 else 'SHORT'}"
                        f" @ {entry:.2f} stop {stop:.2f} target "
                        f"{target:.2f} "
                        f"({(target - entry) * d / risk:.2f}R) — "
                        f"{self.measured}"),
                },
            }
            sig = GoldenSignal(
                index=i, timestamp=times[i], direction=d,
                score=SLEEVE_BASE_SCORE, kind=self.name,
                factors=[self.name, self.shape],
                entry_zone=(entry, entry), entry_ref=entry,
                invalidation=stop, targets=[target], atr=atr_i)
            sig.live_context = dict(context)
            out.append(Candidate(
                playbook=self.name,
                outcome=Outcome(
                    signal=sig, entry_index=i, exit_index=exit_idx,
                    exit_reason=why, r_net=float(sim["r"]),
                    hold_bars=exit_idx - i),
                base_score=SLEEVE_BASE_SCORE,
                thesis=context["assessment"]["render"]
                + f"; exit {why} {sim['r']:+.3f}R net",
                context=context))
        return out

    def check_live_signal(self, signal, ctx: EngineContext,
                          context: dict | None = None
                          ) -> tuple[bool, str]:
        c = context or getattr(signal, "live_context", None) or {}
        need = ("entry", "stop", "target", "direction", self.name)
        missing = [k for k in need if k not in c]
        if missing:
            return False, f"missing setup facts: {missing}"
        d = int(c["direction"])
        entry, stop, target = (float(c["entry"]), float(c["stop"]),
                               float(c["target"]))
        risk = (entry - stop) * d
        if risk <= 0:
            return False, f"stop on the wrong side (risk {risk:.4f})"
        if self.shape == "fib":
            if (target - entry) * d <= 0:
                return False, "ext1618 target behind entry"
            return True, ""
        if abs((target - entry) * d
               - self.target_r * risk) > 1e-6 * risk:
            return False, "target != 1.5R — the measured shape"
        return True, ""

    def live_signal(self, states: list, t: int, df=None) -> list:
        if df is None or t < 0 or t >= len(df):
            return []
        sub = df.iloc[:t + 1]
        ctx = EngineContext(df=sub, states=[], years=0.0)
        return [cand.outcome.signal
                for cand in self.candidates(ctx)
                if cand.signal_index == t]


class MacdHierM1Playbook(_HierarchyBase):
    name = "macd_hier_m1"
    shape = "macd"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = "hierarchy +0.191R n=144 (hierarchy lane)"
    description = ("MACD engine setups inside D1+H4 EMA200 bias "
                   "with sequenced M1 BOS trigger")
    context_description = (
        "M5 clock. Fires only where a MACD-engine setup completes "
        "the hierarchy sequence; without threaded M1/H4/D1 frames "
        "it produces nothing.")


class CisdHaHierPlaybook(_HierarchyBase):
    name = "cisd_ha_hier"
    shape = "cisd"
    bias_kind = "ha"
    trigger_kind = "ha_m5"
    measured = "HA hierarchy +0.189R n=50 (hierarchy lane)"
    description = ("CISD setups inside H4 Heikin Ashi bias with "
                   "M5 Heikin Ashi trigger sequence")
    context_description = (
        "M5 clock. Without threaded M15/H4/D1 frames it produces "
        "nothing.")


class CloudHierM1Playbook(_HierarchyBase):
    name = "cloud_hier_m1"
    shape = "cloud"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = "hierarchy +0.319R n=37 (hierarchy lane)"
    description = ("Ichimoku cloud-break setups inside D1+H4 "
                   "EMA200 bias with M1 BOS trigger sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")


class CloudHaHierPlaybook(_HierarchyBase):
    name = "cloud_ha_hier"
    shape = "cloud"
    bias_kind = "ha"
    trigger_kind = "ha_m5"
    measured = "HA hierarchy +0.192R n=30 thin (hierarchy lane)"
    description = ("Cloud-break setups inside H4 Heikin Ashi bias "
                   "with M5 Heikin Ashi trigger sequence")
    context_description = (
        "M5 clock. Without threaded M15/H1/H4/D1 frames it "
        "produces nothing.")


class FibHierM1Playbook(_HierarchyBase):
    name = "fib_hier_m1"
    shape = "fib"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = ("hierarchy ext1618 target +0.280R n=77 "
                "(deadcensus lane; 1.5R was +0.099R)")
    description = ("Fib continuation (50-61.8% hold) inside "
                   "D1+H4 EMA200 bias with M1 BOS trigger")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


# Hierarchy2 lane 2026-12-12: remaining single-clock registry
# shapes measured hierarchically (scripts/hierarchy2_variants.py,
# predeclared, wire rule exp>0 both halves n>=30 and exp>solo).
# Four earners; thin shapes retracement/v_reversal/two_touch/
# ob_retest still thin after extended approaches — named in
# record, not wired, not dead.


class SweepReversalHaHierPlaybook(_HierarchyBase):
    name = "sweep_reversal_ha_hier"
    shape = "sweep_reversal"
    base_cls = SweepReversalPlaybook
    base_tf = "H1"
    base_route = "h1_roster"
    bias_kind = "ha"
    trigger_kind = "ha_m5"
    measured = ("HA hierarchy +0.116R n=36 halves "
                "+0.065/+0.168 (hierarchy2 lane); solo -0.035R")
    description = ("Sweep-reversal setups inside H4 Heikin Ashi "
                   "bias with M5 Heikin Ashi trigger sequence")
    context_description = (
        "M5 clock. Without threaded H1/H4/D1 frames it "
        "produces nothing.")


class InversionHierM1Playbook(_HierarchyBase):
    name = "inversion_hier_m1"
    shape = "inversion"
    base_cls = InversionPlaybook
    base_tf = "H1"
    base_route = "h1_roster"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = ("hierarchy +0.350R n=30 halves "
                "+0.549/+0.151 (hierarchy2 lane); solo +0.041R")
    description = ("Inversion setups inside D1+H4 EMA200 bias "
                   "with sequenced M1 BOS trigger")
    context_description = (
        "M5 clock. Without threaded M1/H1/H4/D1 frames it "
        "produces nothing.")


class QmM5HierM1Playbook(_HierarchyBase):
    name = "qm_m5_hier_m1"
    shape = "qm_m5"
    base_cls = QMM5Playbook
    base_tf = "M5"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = ("hierarchy +0.247R n=35 halves "
                "+0.131/+0.356 (hierarchy2 lane); solo -0.027R")
    description = ("QM M5 setups inside D1+H4 EMA200 bias with "
                   "sequenced M1 BOS trigger")
    context_description = (
        "M5 clock. Without threaded M1/H4/D1 frames it "
        "produces nothing.")


class OwnerShapeHaHierPlaybook(_HierarchyBase):
    name = "owner_shape_ha_hier"
    shape = "owner_shape"
    base_cls = OwnerShapePlaybook
    base_tf = "M15"
    bias_kind = "ha"
    trigger_kind = "ha_m5"
    measured = ("HA hierarchy +0.458R n=33 halves "
                "+0.395/+0.516 (hierarchy2 lane); solo +0.164R")
    description = ("Owner-shape setups inside H4 Heikin Ashi "
                   "bias with M5 Heikin Ashi trigger sequence")
    context_description = (
        "M5 clock. Without threaded M15/H4/D1 frames it "
        "produces nothing.")


class IfvgHierM1Playbook(_HierarchyBase):
    name = "ifvg_hier_m1"
    shape = "ifvg"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = "hierarchy +0.316R n=55 (deadcensus lane)"
    description = ("M15 inversion-FVG setups inside D1+H4 "
                   "EMA200 bias with M1 BOS trigger sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class RsiDivCounterM1Playbook(_HierarchyBase):
    name = "rsi_div_counter_m1"
    shape = "divergence"
    bias_kind = "ema_counter"
    trigger_kind = "m1_bos"
    measured = "counter-bias hierarchy +0.250R n=119 (deadcensus)"
    description = ("M15 RSI divergence against D1+H4 EMA200 "
                   "bias, M1 BOS trigger in trade direction")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class StochrsiHierM1Playbook(_HierarchyBase):
    name = "stochrsi_hier_m1"
    shape = "stochrsi"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = "hierarchy +0.291R n=161 (deadcensus lane)"
    description = ("M15 StochRSI 80/20 cross setups inside "
                   "D1+H4 EMA200 bias with M1 BOS trigger")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class RsiCrossHierM1Playbook(_HierarchyBase):
    name = "rsi_cross_hier_m1"
    shape = "ind:rsi_cross"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = "hierarchy +0.563R PF 2.50 n=33 halves +0.842/+0.300; solo -0.098R (indicators lane)"
    description = ("M15 rsi_cross indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class Rsi50HierM1Playbook(_HierarchyBase):
    name = "rsi_50_hier_m1"
    shape = "ind:rsi_50"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = "hierarchy +0.280R PF 1.57 n=168 halves +0.158/+0.401 (indicators lane)"
    description = ("M15 rsi_50 indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class StochHierM1Playbook(_HierarchyBase):
    name = "stoch_hier_m1"
    shape = "ind:stoch_cross"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = "hierarchy +0.149R PF 1.27 n=104 halves +0.027/+0.270; solo -0.027R (indicators lane)"
    description = ("M15 stoch_cross indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class CciHierM1Playbook(_HierarchyBase):
    name = "cci_hier_m1"
    shape = "ind:cci_cross"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = "hierarchy +0.186R PF 1.35 n=138 halves +0.202/+0.169; solo -0.043R (indicators lane)"
    description = ("M15 cci_cross indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class VwapHierM1Playbook(_HierarchyBase):
    name = "vwap_hier_m1"
    shape = "ind:vwap_reclaim"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = "hierarchy +0.139R PF 1.25 n=149 halves +0.044/+0.233; solo -0.035R (indicators lane)"
    description = ("M15 vwap_reclaim indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class PocHierM1Playbook(_HierarchyBase):
    name = "poc_hier_m1"
    shape = "ind:poc_reclaim"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = "hierarchy +0.246R PF 1.50 n=81 halves +0.155/+0.336; solo -0.093R (indicators lane)"
    description = ("M15 poc_reclaim indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class KeltnerHierM1Playbook(_HierarchyBase):
    name = "keltner_hier_m1"
    shape = "ind:keltner_break"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = "hierarchy +0.309R PF 1.67 n=50 halves +0.145/+0.474 (indicators lane)"
    description = ("M15 keltner_break indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class BbSqueezeHierM1Playbook(_HierarchyBase):
    name = "bb_squeeze_hier_m1"
    shape = "ind:bb_squeeze_break"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = "hierarchy +0.280R PF 1.57 n=46 halves +0.493/+0.067 (indicators lane)"
    description = ("M15 bb_squeeze_break indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class DonchianHierM1Playbook(_HierarchyBase):
    name = "donchian_hier_m1"
    shape = "ind:donchian_break"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = "hierarchy +0.181R PF 1.39 n=64 halves +0.292/+0.071 (indicators lane)"
    description = ("M15 donchian_break indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")


class AdxHaHierPlaybook(_HierarchyBase):
    name = "adx_ha_hier"
    shape = "ind:adx_trend_pullback"
    bias_kind = "ha"
    trigger_kind = "ha_m5"
    measured = "hierarchy +0.139R PF 1.29 n=37 halves +0.216/+0.065 (HA bias+trigger) (indicators lane)"
    description = ("M15 adx_trend_pullback indicator setups in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")

# Candle-hier lane 2026-12-12: candlestick setups in hierarchy
# sequence (scripts/candle_hier_variants.py predeclared);
# chart-pattern hierarchy earned nothing vs solo, named in
# lane record.  One best wireable variant per earning shape.

class BearishEngulfingH1HierM1Playbook(_HierarchyBase):
    name = "bearish_engulfing_h1_hier_m1"
    shape = "candle:H1:bearish_engulfing"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = "hierarchy +0.382R PF 1.88 n=35 halves +0.240/+0.516; solo +0.020R (candle-hier lane)"
    description = ("candle:H1:bearish_engulfing candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class TweezerTopH1HierPlaybook(_HierarchyBase):
    name = "tweezer_top_h1_hier"
    shape = "candle:H1:tweezer_top"
    bias_kind = "ema"
    trigger_kind = "m5_bos"
    measured = "hierarchy +0.236R PF 1.47 n=32 halves +0.389/+0.082; solo +0.091R (candle-hier lane)"
    description = ("candle:H1:tweezer_top candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class BearishEngulfingM15HierM1Playbook(_HierarchyBase):
    name = "bearish_engulfing_m15_hier_m1"
    shape = "candle:M15:bearish_engulfing"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = "hierarchy +0.220R PF 1.43 n=148 halves +0.278/+0.161; solo +0.066R (candle-hier lane)"
    description = ("candle:M15:bearish_engulfing candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class BearishHaramiM15HierM1Playbook(_HierarchyBase):
    name = "bearish_harami_m15_hier_m1"
    shape = "candle:M15:bearish_harami"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = "hierarchy +0.274R PF 1.56 n=59 halves +0.246/+0.301; solo -0.107R (candle-hier lane)"
    description = ("candle:M15:bearish_harami candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class BullishEngulfingM15HaHierPlaybook(_HierarchyBase):
    name = "bullish_engulfing_m15_ha_hier"
    shape = "candle:M15:bullish_engulfing"
    bias_kind = "ha"
    trigger_kind = "m5_bos"
    measured = "hierarchy +0.068R PF 1.12 n=91 halves +0.045/+0.091; solo -0.058R (candle-hier lane)"
    description = ("candle:M15:bullish_engulfing candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class DarkCloudM15HierM1Playbook(_HierarchyBase):
    name = "dark_cloud_m15_hier_m1"
    shape = "candle:M15:dark_cloud_cover"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = "hierarchy +0.302R PF 1.63 n=45 halves +0.101/+0.495; solo -0.113R (candle-hier lane)"
    description = ("candle:M15:dark_cloud_cover candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class HangingManM15HierM1Playbook(_HierarchyBase):
    name = "hanging_man_m15_hier_m1"
    shape = "candle:M15:hanging_man"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = "hierarchy +0.455R PF 2.09 n=67 halves +0.396/+0.512; solo -0.069R (candle-hier lane)"
    description = ("candle:M15:hanging_man candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class MarubozuBearishM15HierM1Playbook(_HierarchyBase):
    name = "marubozu_bearish_m15_hier_m1"
    shape = "candle:M15:marubozu_bearish"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = "hierarchy +0.098R PF 1.18 n=32 halves +0.095/+0.101; solo -0.062R (candle-hier lane)"
    description = ("candle:M15:marubozu_bearish candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class ShootingStarM15HierM1Playbook(_HierarchyBase):
    name = "shooting_star_m15_hier_m1"
    shape = "candle:M15:shooting_star"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = "hierarchy +0.268R PF 1.55 n=125 halves +0.326/+0.211; solo -0.002R (candle-hier lane)"
    description = ("candle:M15:shooting_star candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class TweezerTopM15HierM1Playbook(_HierarchyBase):
    name = "tweezer_top_m15_hier_m1"
    shape = "candle:M15:tweezer_top"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = "hierarchy +0.371R PF 1.83 n=100 halves +0.460/+0.282; solo -0.018R (candle-hier lane)"
    description = ("candle:M15:tweezer_top candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class HaThreeBlackCrowsH1HaHierPlaybook(_HierarchyBase):
    name = "ha_three_black_crows_h1_ha_hier"
    shape = "candleha:H1:three_black_crows"
    bias_kind = "ha"
    trigger_kind = "ha_m5"
    measured = "hierarchy +0.325R PF 2.06 n=34 halves +0.388/+0.263; solo +0.240R (candle-hier lane)"
    description = ("candleha:H1:three_black_crows candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class HaBearishHaramiM15HierM1Playbook(_HierarchyBase):
    name = "ha_bearish_harami_m15_hier_m1"
    shape = "candleha:M15:bearish_harami"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = "hierarchy +0.299R PF 1.62 n=51 halves +0.071/+0.518; solo +0.031R (candle-hier lane)"
    description = ("candleha:M15:bearish_harami candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class HaHangingManM15HierM1Playbook(_HierarchyBase):
    name = "ha_hanging_man_m15_hier_m1"
    shape = "candleha:M15:hanging_man"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = "hierarchy +0.110R PF 1.20 n=79 halves +0.121/+0.099; solo +0.004R (candle-hier lane)"
    description = ("candleha:M15:hanging_man candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class HaInvertedHammerM15HaHierPlaybook(_HierarchyBase):
    name = "ha_inverted_hammer_m15_ha_hier"
    shape = "candleha:M15:inverted_hammer"
    bias_kind = "ha"
    trigger_kind = "m5_bos"
    measured = "hierarchy +0.121R PF 1.22 n=44 halves +0.123/+0.118; solo -0.110R (candle-hier lane)"
    description = ("candleha:M15:inverted_hammer candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class HaThreeBlackCrowsM15HierM1Playbook(_HierarchyBase):
    name = "ha_three_black_crows_m15_hier_m1"
    shape = "candleha:M15:three_black_crows"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = "hierarchy +0.364R PF 1.83 n=91 halves +0.486/+0.245; solo +0.039R (candle-hier lane)"
    description = ("candleha:M15:three_black_crows candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class HaThreeWhiteSoldiersM15HaHierPlaybook(_HierarchyBase):
    name = "ha_three_white_soldiers_m15_ha_hier"
    shape = "candleha:M15:three_white_soldiers"
    bias_kind = "ha"
    trigger_kind = "ha_m5"
    measured = "hierarchy +0.360R PF 1.93 n=39 halves +0.639/+0.096; solo +0.008R (candle-hier lane)"
    description = ("candleha:M15:three_white_soldiers candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class HaTweezerTopM15HierM1Playbook(_HierarchyBase):
    name = "ha_tweezer_top_m15_hier_m1"
    shape = "candleha:M15:tweezer_top"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = "hierarchy +0.337R PF 1.74 n=48 halves +0.110/+0.563; solo +0.015R (candle-hier lane)"
    description = ("candleha:M15:tweezer_top candlestick setup in "
                   "multi-timeframe hierarchy sequence")
    context_description = (
        "M5 clock. Without threaded M1/M15/H1/H4/D1 frames it "
        "produces nothing.")

class BprHierM1Playbook(_HierarchyBase):
    name = "bpr_hier_m1"
    shape = "bpr"
    bias_kind = "ema"
    trigger_kind = "m1_bos"
    measured = ("hierarchy +0.287R n=102 halves +0.373/+0.201 "
                "(SMC-depth lane); limit-midpoint form +0.134R")
    description = ("M15 balanced price range setups inside "
                   "D1+H4 EMA200 bias with M1 BOS trigger")
    context_description = (
        "M5 clock. Without threaded M1/M15/H4/D1 frames it "
        "produces nothing.")

