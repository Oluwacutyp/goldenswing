"""Sweep Reclaim Entry Engine — mined from tradewsamet (TradingView).

Owner direction 2026-12-12: material he shares is raw input for our
own judgment.  tradewsamet's catalogue (30 indicators, 25 open
source, tradewsamet.com/indicators) was mined against GoldenSwing's
measured gaps; this was the strongest measurable candidate.  His
framing, which the port keeps: a sweep is a stage, not a signal —
the trade appears only when price closes back through the level
with force.  Level lifecycle Fresh -> Armed -> Swept -> Reclaimed
-> Consumed; penetration validated on ATR-normalized depth
(0.05-0.80 ATR); reclaim within 3 bars closing through the level
with buffer, close-location and body quality; eight-component
0-100 score graded A+/A/B; combined chart+H1 EMA200 bias; stop
2x ATR, target 2R (his defaults).  A grade is not a probability —
his own warning, and the MACD engine's grade measured inverted
here, so the replay reports grade splits before anyone trusts it.

NOT registered in PLAYBOOK_REGISTRY.  GoldenSwing already carries
sweep_reversal (H1 anchor, frozen) and turtle_soup/judas_swing;
this is the M15 scored-reclaim variant, measured unregistered.
Registration is the owner's call on the lane numbers
(gs-tradingview-mining-verify/LANE_RECORD.md).

Causality: pivots confirm `strength` bars after printing; bias uses
last completed H1 candle; entry at reclaim-bar close.  Wilder ATR
via live/atr — the one ruler.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..live.atr import atr_series

SPREAD_GOLD = 0.24


@dataclass
class ReclaimSignal:
    index: int          # M15 bar index, entry at its close
    direction: int      # +1 long (low swept), -1 short (high swept)
    entry: float
    stop: float
    target: float
    level: float
    extreme: float
    score: float
    grade: str
    components: dict


def _ema(x: np.ndarray, n: int) -> np.ndarray:
    out = np.full(len(x), np.nan)
    if len(x) == 0:
        return out
    k = 2.0 / (n + 1)
    out[0] = x[0]
    for i in range(1, len(x)):
        out[i] = out[i - 1] + k * (x[i] - out[i - 1])
    return out


def _exact_num(v) -> float | None:
    if type(v) not in (int, float, np.int64, np.float64):
        return None
    try:
        out = float(v)
    except OverflowError:  # huge int absent (round12)
        return None
    return out if np.isfinite(out) else None


def _frame_ok(df) -> bool:
    # No "time" column required (battery53): simulate() never
    # reads it and detect() needs it only for H1-bias
    # alignment (guarded below, fail-closed without it).
    # Requiring it made simulate() book a flat 0.0R on a plain
    # OHLC frame instead of the gap-through-stop fill, and
    # detect() dead on DatetimeIndex runner frames.
    try:
        from .base import sound_ohlc_frame
        if not sound_ohlc_frame(df):
            return False
        # Respelled twin columns / duplicated clock (round10):
        # one bar replayed under one timestamp is not a new
        # reclaim bar, and a "Close" twin is a second price.
        from .signal_sanity import normalize_key
        seen = set()
        for col in df.columns:
            norm = normalize_key(col)
            if norm in ("open", "high", "low", "close", "time",
                        "volume"):
                if norm in seen or col != norm:
                    return False
                seen.add(norm)
        if isinstance(df.index, pd.DatetimeIndex) and (
                df.index.has_duplicates or df.index.hasnans
                or not df.index.is_monotonic_increasing):
            return False
        if "time" in df.columns:
            times = pd.to_datetime(df["time"], utc=True,
                                   errors="raise")
            if times.isna().any() or times.duplicated().any() \
                    or not times.is_monotonic_increasing:
                return False
        return True
    except Exception:  # noqa: BLE001 - corrupt is absent
        return False


def _grade(score: float) -> str:
    return "A+" if score >= 80 else "A" if score >= 65 else "B"


def detect(m15: pd.DataFrame, h1: pd.DataFrame | None = None, *,
           strength: int = 3, depth_min: float = 0.05,
           depth_max: float = 0.80, reclaim_bars: int = 3,
           bias: bool = True, cooldown: int = 5,
           stop_atr: float = 2.0, target_r: float = 2.0,
           min_score: float = 0.0) -> list[ReclaimSignal]:
    """Scored sweep-reclaim signals on M15 bars (confirmed close)."""
    # Junk params / corrupt frames are no signal (play9b):
    # strength=-1 crashed, inverted depth/stop/target and a
    # NaN min_score silently chose a different measured shape.
    if not _frame_ok(m15) or (h1 is not None and not _frame_ok(h1)) \
            or type(strength) is not int or not 1 <= strength <= 50 \
            or type(reclaim_bars) is not int \
            or not 0 <= reclaim_bars <= 1000 \
            or type(cooldown) is not int or not 0 <= cooldown <= 10000 \
            or type(bias) is not bool:
        return []
    _nums = [_exact_num(v) for v in
             (depth_min, depth_max, stop_atr, target_r, min_score)]
    if None in _nums or not 0 <= depth_min <= depth_max <= 10.0 \
            or not 0 < stop_atr <= 10.0 \
            or not 0 < target_r <= 10.0 \
            or not 0 <= min_score <= 100.0:
        return []
    # Mislabelled clocks are absent (round11): an H1-spaced
    # scan frame is not M15 reclaim bars, and an M15-spaced
    # bias frame read as H1 is lookahead.  Only judged when
    # the frame carries a clock (plain OHLC stays readable).
    from .live_band import frame_spacing_ok
    for _fr, _mins in ((m15, 15), (h1, 60)):
        if _fr is not None and len(_fr) >= 2 and (
                isinstance(_fr.index, pd.DatetimeIndex)
                or "time" in _fr.columns) \
                and not frame_spacing_ok(_fr, _mins):
            return []
    if h1 is not None and len(h1) and len(m15):
        # Foreign-scale bias frame (round10): an H1 series at
        # silver scale cannot bias a gold reclaim.
        med15 = float(np.median(m15["close"].to_numpy(float)))
        med1 = float(np.median(h1["close"].to_numpy(float)))
        if not (med15 > 0 and med15 * 0.5 <= med1 <= med15 * 2.0):
            return []
    o = m15["open"].to_numpy(float)
    h = m15["high"].to_numpy(float)
    lo = m15["low"].to_numpy(float)
    c = m15["close"].to_numpy(float)
    vol = (m15["volume"].to_numpy(float) if "volume" in m15
           else np.ones(len(m15)))
    if not np.all(np.isfinite(vol)) or np.any(vol < 0):
        vol = np.ones(len(m15))  # corrupt volume: no relvol evidence
    atr = np.asarray(atr_series(h, lo, c), dtype=float)
    ema200 = _ema(c, 200)
    n = len(m15)
    # H1 EMA200 bias, last completed H1 candle only.
    h1_bias = np.zeros(n, dtype=int)
    if h1 is not None and len(h1) and (
            ("time" in m15 and "time" in h1)
            or (isinstance(m15.index, pd.DatetimeIndex)
                and isinstance(h1.index, pd.DatetimeIndex))):
        try:
            hc = h1["close"].to_numpy(float)
            he = _ema(hc, 200)
            h1_times = h1.get("time", h1.index)
            m15_times = m15.get("time", m15.index)
            avail = (pd.to_datetime(h1_times, utc=True)
                     + pd.Timedelta(hours=1)).to_numpy()
            t = pd.to_datetime(m15_times, utc=True).to_numpy()
            # Junk/NaT/unsorted clocks cannot align causally:
            # bias stays zero, which fails the bias gate closed
            # rather than crashing or reading a future H1 bar.
            if not (pd.isna(avail).any() or pd.isna(t).any()
                    or (len(avail) > 1
                        and bool((avail[1:] < avail[:-1]).any()))
                    or (len(t) > 1
                        and bool((t[1:] < t[:-1]).any()))):
                idx = np.searchsorted(avail, t, side="right") - 1
                ok = idx >= 0
                if ok.any():
                    # Stale bias (round12): last completed H1
                    # bar days before the reclaim is history.
                    age = (t[ok] - avail[idx[ok]]).astype(
                        "timedelta64[s]").astype(float)
                    fresh = age <= 4 * 24 * 3600
                    chosen = np.flatnonzero(ok)[fresh]
                    h1_bias[chosen] = np.sign(
                        hc[idx[chosen]]
                        - he[idx[chosen]]).astype(int)
        except Exception:  # noqa: BLE001 - unreadable clock, no bias
            h1_bias = np.zeros(n, dtype=int)
    # Confirmed pivots: (confirm_index, price, side) side +1 high.
    swings = []
    for i in range(strength, n - strength):
        if h[i] == h[i - strength:i + strength + 1].max():
            swings.append((i + strength, float(h[i]), 1, i))
        if lo[i] == lo[i - strength:i + strength + 1].min():
            swings.append((i + strength, float(lo[i]), -1, i))
    signals: list[ReclaimSignal] = []
    levels: list[list] = []  # [price, side, state, sweep_i, extreme, born]
    si = 0
    last_signal = -10**9
    vol_base = pd.Series(vol).rolling(20).mean().to_numpy()
    for i in range(300, n):
        if not np.isfinite(atr[i]) or atr[i] <= 0:
            continue
        while si < len(swings) and swings[si][0] <= i:
            _, price, side, born = swings[si]
            si += 1
            if not any(s == side and abs(p - price) <= 0.08 * atr[i]
                       for p, s, *_ in levels):
                levels.append([price, side, 0, None, None, born])
        keep = []
        for lv in levels:
            price, side, state, sweep_i, extreme, born = lv
            if state == 0:
                if side == 1 and c[i] > price + 0.35 * atr[i]:
                    continue  # accepted beyond: not a reclaim candidate
                if side == -1 and c[i] < price - 0.35 * atr[i]:
                    continue
                pen = (h[i] - price) if side == 1 else (price - lo[i])
                if depth_min * atr[i] <= pen <= depth_max * atr[i]:
                    lv[2], lv[3] = 1, i
                    lv[4] = h[i] if side == 1 else lo[i]
                elif pen > depth_max * atr[i]:
                    continue  # too deep: breakout, retire
                keep.append(lv)
            else:
                extreme = (max(extreme, h[i]) if side == 1
                           else min(extreme, lo[i]))
                lv[4] = extreme
                if i - sweep_i > reclaim_bars:
                    continue
                direction = -side
                buf = (price - c[i]) if side == 1 else (c[i] - price)
                rng = max(h[i] - lo[i], 1e-12)
                loc = ((c[i] - lo[i]) / rng if direction > 0
                       else (h[i] - c[i]) / rng)
                if not (buf >= 0.05 * atr[i] and loc >= 0.7
                        and abs(c[i] - o[i]) >= 0.15 * atr[i]):
                    keep.append(lv)
                    continue
                if bias:
                    chart_ok = (c[i] > ema200[i] if direction > 0
                                else c[i] < ema200[i])
                    h1_ok = (h1_bias[i] == direction
                             if h1 is not None else True)
                    if not (chart_ok and h1_ok):
                        continue
                if i - last_signal < cooldown:
                    continue
                depth_atr = abs(extreme - price) / atr[i]
                wick = ((min(o[i], c[i]) - lo[i]) / rng if direction > 0
                        else (h[i] - max(o[i], c[i])) / rng)
                relvol = (vol[i] / vol_base[i]
                          if np.isfinite(vol_base[i]) and vol_base[i] > 0
                          else 1.0)
                comp = {
                    # his weights: depth15 close20 wick15 fresh10
                    # relvol10 displacement15 condition10 clean5
                    "depth": 15 * min(depth_atr / 0.4, 1.0),
                    "reclaim_close": 20 * min(buf / (0.25 * atr[i]), 1.0)
                    * loc,
                    "wick": 15 * min(wick / 0.5, 1.0),
                    "freshness": 10 * max(0.0, 1 - (i - born) / 200),
                    "relvol": 10 * min(relvol / 1.5, 1.0),
                    "displacement": 15 * min(
                        abs(c[i] - o[i]) / (0.5 * atr[i]), 1.0),
                    "condition": 10.0,
                    "cleanliness": 5.0,
                }
                score = float(sum(comp.values()))
                if score < min_score:
                    continue
                entry = float(c[i])
                if stop_atr * atr[i] < entry * 1e-5 \
                        or stop_atr * atr[i] > entry * 0.05 \
                        or atr[i] < entry * 1e-5:
                    continue
                stop = entry - direction * stop_atr * atr[i]
                target = entry + direction * target_r * abs(entry - stop)
                signals.append(ReclaimSignal(
                    index=i, direction=direction, entry=entry,
                    stop=float(stop), target=float(target),
                    level=float(price), extreme=float(extreme),
                    score=score, grade=_grade(score), components=comp))
                last_signal = i
        levels = keep[-40:]
    return signals


def simulate(m15: pd.DataFrame, sig: ReclaimSignal, *,
             hold: int = 64, spread: float = SPREAD_GOLD) -> float:
    """R outcome, stop-first same bar, spread charged in R."""
    # Forged signal/params book no R (play9b).
    if not _frame_ok(m15) or type(sig) is not ReclaimSignal \
            or type(hold) is not int or not 1 <= hold <= 100000 \
            or _exact_num(spread) is None or not 0 <= spread <= 100.0 \
            or type(sig.index) is not int \
            or not 300 <= sig.index < len(m15) \
            or type(sig.direction) is not int \
            or sig.direction not in (1, -1):
        return 0.0
    _px = [_exact_num(v) for v in
           (sig.entry, sig.stop, sig.target, sig.level, sig.extreme)]
    if None in _px or min(_px) <= 0 \
            or (sig.stop - sig.entry) * sig.direction >= 0 \
            or (sig.target - sig.entry) * sig.direction <= 0:
        return 0.0
    # Signal coherence (round10): entry is the reclaim bar's
    # close, level/extreme on the swept side at this scale,
    # score/grade/components the producer's own arithmetic,
    # risk/target inside the measured shape.  A forged signal
    # books no R.
    entry, stop, target, level, extreme = _px
    d = sig.direction
    close_i = float(m15["close"].iloc[sig.index])
    score = _exact_num(sig.score)
    caps = {"depth": 15.0, "reclaim_close": 20.0, "wick": 15.0,
            "freshness": 10.0, "relvol": 10.0,
            "displacement": 15.0, "condition": 10.0,
            "cleanliness": 5.0}
    comp = sig.components
    if abs(entry - close_i) > entry * 1e-6 \
            or not entry * 0.5 <= level <= entry * 2.0 \
            or not entry * 0.5 <= extreme <= entry * 2.0 \
            or (level - entry) * d >= 0 \
            or (extreme - level) * d > 0 \
            or abs(entry - stop) <= entry * 1e-5 \
            or abs(entry - stop) > entry * 0.05 \
            or (type(comp) is dict
                and (comp.get("condition") != 10.0
                     or comp.get("cleanliness") != 5.0)) \
            or abs(target - entry) > 10.0 * abs(entry - stop) \
            or score is None or not 0.0 <= score <= 100.0 \
            or type(sig.grade) is not str \
            or sig.grade != _grade(score) \
            or type(comp) is not dict or set(comp) != set(caps) \
            or any(_exact_num(comp[k]) is None
                   or not 0.0 <= _exact_num(comp[k]) <= caps[k]
                   for k in caps) \
            or abs(sum(_exact_num(comp[k]) for k in caps)
                   - score) > 1e-6:
        return 0.0
    h = m15["high"].to_numpy(float)
    lo = m15["low"].to_numpy(float)
    c = m15["close"].to_numpy(float)
    o = m15["open"].to_numpy(float)
    risk = abs(sig.entry - sig.stop)
    if risk <= 0:
        return 0.0
    target_r = abs(sig.target - sig.entry) / risk
    end = min(len(m15), sig.index + 1 + hold)
    for j in range(sig.index + 1, end):
        if sig.direction > 0:
            if lo[j] <= sig.stop:
                fill = min(float(o[j]), sig.stop)
                return (fill - sig.entry) / risk - spread / risk
            if h[j] >= sig.target:
                return target_r - spread / risk
        else:
            if h[j] >= sig.stop:
                fill = max(float(o[j]), sig.stop)
                return (sig.entry - fill) / risk - spread / risk
            if lo[j] <= sig.target:
                return target_r - spread / risk
    j = end - 1
    return sig.direction * (c[j] - sig.entry) / risk - spread / risk
