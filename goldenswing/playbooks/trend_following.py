"""Composed trend-following system (2026-12-12, owner-shared material).

Material (input, not orders): join an established trend, never predict
tops/bottoms.  Identify by structure (HH/HL vs LH/LL), 50/200 EMA and
D1/H4 direction with H1/M15 entry timing.  Entries: (1) pullback into
a value zone (OB/breaker/QM ground, proxied here by EMA50 / last
defended swing) + confirmation, (2) breakout of a key swing + hold,
(3) 20/50 EMA bounce rejection.  Exits: stop beyond swing/zone
extreme, trail behind new HL/LH, exit on CHoCH against the trend.

Doctrine: compose, sequence, conviction, multi-TF, ablate.  Trend is
EVIDENCE, never a single divine gate: D1 structure + H4 structure +
D1 EMA + H4 EMA + 0.5 x entry-TF structure, each in [-1, 1], summed
to a conviction score in [-4.5, 4.5].  Primary gate |score| >= 2.5;
labelled ablations: strong >= 3.5, structure-only, EMA-only, no gate.
HTF values are as-of the last CLOSED HTF bar at entry-bar close
(causal).  Structure uses closes and confirmed fractal swings (w=2);
a swing is knowable only w bars later.

Entries (pre-declared, fixed before measuring):
  pullback_zone: retrace >= 0.75 ATR from the recent extreme into
    EMA50 or the last defended swing level (+-0.25/0.5 ATR band),
    confirmation candle in trend direction; stop beyond the
    pullback extreme + 0.10 ATR.
  breakout_hold: close breaks the last confirmed swing in trend
    direction (BOS), next bar holds the level (retest within
    0.15 ATR, close beyond it); stop beyond the broken level.
  ema_bounce: pullback >= 0.5 ATR touches EMA20 or EMA50 within
    3 bars and rejects (wick/confirmation, close back beyond the
    EMA); stop beyond the touch extreme + 0.10 ATR.
  Risk filter: 0.35..2.5 ATR (spread friction / geometry sanity).
  One setup per method+direction per 8 entry bars.

Exits (ablated head-to-head on identical entries — where trend
systems live/die): fixed 1.5R / 2R / 3R, swing trail (behind
confirmed HL/LH), CHoCH exit (close through last HL/LH), trail+CHoCH,
fixed2R+CHoCH.  Stop-first intrabar, $0.24 spread charged in R,
horizon 10 trading days in entry bars (labelled measurement bound,
exit at close; validity in live use is conviction, not the clock).
Metrics include MFE, give-back (MFE - realised) and tail capture
(share >= 3R, max R) — a trend exit is judged on the tail it keeps,
not only expectancy.  Non-overlap one-at-a-time per variant; halves
split by entry-bar index midpoint.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from goldenswing.live.atr import atr_series
from goldenswing.playbooks.common import _float_array
from goldenswing.playbooks.market_maker import DUR
from goldenswing.playbooks.owner_method import (
    Trigger,
    confirmation_candle,
    swings,
)

SPREAD = 0.24
HORIZON = {"M5": 2880, "M15": 960, "H1": 240, "H4": 60}
EXIT_MODES = ("fixed15", "fixed2", "fixed3", "trail", "choch",
              "trail_choch", "fixed2_choch")
GATES = ("primary", "strong", "struct_only", "ema_only", "no_gate")
METHODS = ("pullback_zone", "breakout_hold", "ema_bounce", "combined")


def ema(x: np.ndarray, n: int) -> np.ndarray:
    """EMA over sound values only: a corrupt (non-finite) input
    is absent — it neither seeds nor poisons the recursion for
    every later bar.  Clean input is byte-identical."""
    # Exact numeric series + length (round10): string bars
    # coerced, a lying int subclass seeded the recursion.
    arr = _float_array(x)
    if arr is None:
        try:
            size = len(x)
        except Exception:  # noqa: BLE001
            size = 0
        return np.full(size if type(size) is int
                       and 0 <= size <= 10_000_000 else 0,
                       np.nan)
    x = arr
    out = np.full(len(x), np.nan)
    if type(n) not in (int, np.int8, np.int16, np.int32,
                       np.int64, np.uint8, np.uint16,
                       np.uint32, np.uint64) \
            or not 1 <= int(n) <= 100000:
        return out
    n = int(n)
    k = 2.0 / (n + 1)
    seed: list[float] = []
    v = None
    for i in range(len(x)):
        if not np.isfinite(x[i]):
            continue
        if v is None:
            seed.append(float(x[i]))
            if len(seed) < n:
                continue
            v = float(np.mean(seed))
        else:
            v = x[i] * k + v * (1 - k)
        out[i] = v
    return out


def _struct_series(df: pd.DataFrame) -> np.ndarray:
    """Structure direction in [-1,1] per bar from confirmed swings:
    HH+HL -> +1, LH+LL -> -1, mixed -> +-0.5, unknown -> 0."""
    try:
        h = df["high"].to_numpy(float).copy()
        lo = df["low"].to_numpy(float).copy()
    except Exception:  # noqa: BLE001 — degenerate input is absent, never a crash
        return np.zeros(0)
    bad = ~(np.isfinite(h) & np.isfinite(lo) & (h > 0)
            & (lo > 0) & (h >= lo))
    h[bad] = np.nan
    lo[bad] = np.nan
    out = np.zeros(len(df))
    highs: list[float] = []
    lows: list[float] = []
    sw = swings(h, lo)
    si = 0
    cur = 0.0
    for i in range(len(df)):
        while si < len(sw) and sw[si][0] + 2 <= i:
            _idx, price, kind = sw[si]
            (highs if kind > 0 else lows).append(price)
            si += 1
            if len(highs) >= 2 and len(lows) >= 2:
                cur = ((1 if highs[-1] > highs[-2] else -1)
                       + (1 if lows[-1] > lows[-2] else -1)) / 2
        out[i] = cur
    return out


def _ema_dir(df: pd.DataFrame) -> np.ndarray:
    try:
        c = df["close"].to_numpy(float).copy()
    except Exception:  # noqa: BLE001 — degenerate input is absent, never a crash
        return np.zeros(0)
    c[~(np.isfinite(c) & (c > 0))] = np.nan
    e50, e200 = ema(c, 50), ema(c, 200)
    out = np.zeros(len(df))
    ok = np.isfinite(e200)
    out[ok & (c > e200) & (e50 > e200)] = 1
    out[ok & (c < e200) & (e50 < e200)] = -1
    mixed = ok & (out == 0) & np.isfinite(c)
    out[mixed] = np.sign(c[mixed] - e200[mixed]) * 0.5
    return out


def _asof(htf: pd.DataFrame, values: np.ndarray, tf: str,
          entry: pd.DataFrame, entry_tf: str) -> np.ndarray:
    """HTF value from last bar closed by entry-bar close."""
    try:
        out = np.zeros(len(entry))
    except Exception:  # noqa: BLE001 — degenerate input is absent, never a crash
        return np.zeros(0)
    if type(tf) is not str or type(entry_tf) is not str \
            or tf not in DUR or entry_tf not in DUR:
        return out
    try:
        values = np.asarray(values, dtype=float)
        end = (pd.to_datetime(htf["time"], utc=True)
               + pd.Timedelta(minutes=DUR[tf])).to_numpy()
        q = (pd.to_datetime(entry["time"], utc=True)
             + pd.Timedelta(minutes=DUR[entry_tf])).to_numpy()
    except Exception:  # noqa: BLE001 — degenerate input is absent, never a crash
        return out
    if len(end) != len(values) or len(end) == 0:
        return out
    # Sort by completion: searchsorted on an unsorted HTF clock
    # reads bars that had not closed yet (lookahead).  NaT
    # completions/queries are absent, never matched.
    end_ns = pd.DatetimeIndex(end).asi8
    q_ns = pd.DatetimeIndex(q).asi8
    nat = np.iinfo(np.int64).min
    keep = end_ns != nat
    if not keep.any():
        return out
    order = np.argsort(end_ns[keep], kind="stable")
    end_sorted = end_ns[keep][order]
    vals_sorted = values[keep][order]
    idx = np.searchsorted(end_sorted, q_ns, side="right") - 1
    ok = (idx >= 0) & (q_ns != nat)
    out[ok] = vals_sorted[idx[ok]]
    out[~np.isfinite(out)] = 0.0
    return out


class TrendContext:
    """Trend evidence per entry bar + entry-TF organs."""

    def __init__(self, frames: dict, entry_tf: str):
        # Exact clock vocabulary (round10): an unhashable or
        # evil-str entry_tf raised / aliased another clock.
        self.tf = entry_tf if type(entry_tf) is str \
            and entry_tf in HORIZON else "M15"
        if type(frames) is not dict:
            frames = {}
        self.df = frames.get(self.tf) \
            if type(entry_tf) is str and entry_tf in HORIZON \
            else None
        entry_tf = self.tf
        df = self.df
        try:
            if type(df) is not pd.DataFrame or any(
                    list(df.columns).count(k) != 1
                    or not pd.api.types.is_numeric_dtype(df[k].dtype)
                    or pd.api.types.is_bool_dtype(df[k].dtype)
                    for k in ("high", "low", "close", "open")):
                raise ValueError("degenerate frame")
            cols = [df[k].to_numpy(float).copy()
                    for k in ("high", "low", "close", "open")]
            if len({len(a) for a in cols}) != 1:
                raise ValueError("ragged frame")
            self.h, self.lo, self.c, self.o = cols
        except Exception:  # noqa: BLE001 — degenerate input is absent, never a crash
            self.h = self.lo = self.c = self.o = np.zeros(0)
            self.df = pd.DataFrame(
                {"open": [], "high": [], "low": [], "close": []})
            df = self.df
        if len(self.c):
            sound = (np.isfinite(self.o) & np.isfinite(self.h)
                     & np.isfinite(self.lo) & np.isfinite(self.c)
                     & (self.o > 0) & (self.h > 0)
                     & (self.lo > 0) & (self.c > 0)
                     & (self.h >= self.lo))
            for arr in (self.o, self.h, self.lo, self.c):
                arr[~sound] = np.nan
        self.atr = atr_series(self.h, self.lo, self.c)
        self.ema20 = ema(self.c, 20)
        self.ema50 = ema(self.c, 50)
        self.entry_struct = _struct_series(df)
        comp = {}
        for tf in ("D1", "H4"):
            # Absent HTF frame is degenerate-absent evidence
            # (round6), never a KeyError bricking the scan.
            htf = frames.get(tf)
            if htf is None:
                comp[f"{tf}_struct"] = np.zeros(len(df))
                comp[f"{tf}_ema"] = np.zeros(len(df))
                continue
            comp[f"{tf}_struct"] = _asof(
                htf, _struct_series(htf), tf, df, entry_tf)
            comp[f"{tf}_ema"] = _asof(
                htf, _ema_dir(htf), tf, df, entry_tf)
        self.comp = comp
        self.score = (comp["D1_struct"] + comp["H4_struct"]
                      + comp["D1_ema"] + comp["H4_ema"]
                      + 0.5 * self.entry_struct)
        # confirmed swing state per bar (for breakout/trail/choch)
        self.swings = swings(self.h, self.lo)
        self.last_hi = np.full(len(df), np.nan)
        self.last_lo = np.full(len(df), np.nan)
        hi = lo_ = np.nan
        si = 0
        for i in range(len(df)):
            while si < len(self.swings) and self.swings[si][0] + 2 <= i:
                _idx, price, kind = self.swings[si]
                if kind > 0:
                    hi = price
                else:
                    lo_ = price
                si += 1
            self.last_hi[i] = hi
            self.last_lo[i] = lo_

    def gate_dir(self, i: int, gate: str) -> int:
        if isinstance(i, bool) \
                or not isinstance(i, (int, np.integer)) \
                or not 0 <= i < len(self.score) \
                or gate not in GATES:
            return 0
        s = self.score[i]
        if not np.isfinite(s):
            return 0
        d = 1 if s > 0 else -1 if s < 0 else 0
        if gate == "primary":
            return d if abs(s) >= 2.5 else 0
        if gate == "strong":
            return d if abs(s) >= 3.5 else 0
        if gate == "struct_only":
            v = self.comp["D1_struct"][i] + self.comp["H4_struct"][i]
            return (1 if v >= 1.5 else -1 if v <= -1.5 else 0)
        if gate == "ema_only":
            v = self.comp["D1_ema"][i] + self.comp["H4_ema"][i]
            return (1 if v >= 1.5 else -1 if v <= -1.5 else 0)
        if gate == "no_gate":
            if d:
                return d
            e = self.c[i] - self.ema50[i]
            return 1 if e > 0 else -1 if e < 0 else 0
        return 0


def _risk_ok(ctx: TrendContext, i: int, entry: float,
             stop: float) -> bool:
    risk = abs(entry - stop)
    a = ctx.atr[i]
    return bool(np.isfinite(a) and a > 0
                and 0.35 * a <= risk <= 2.5 * a)


def gen_entries(ctx: TrendContext, gate: str = "primary") -> dict:
    """{method: [Trigger]} for one gate; combined = union deduped."""
    df, n = ctx.df, len(ctx.df)
    out: dict[str, list[Trigger]] = {m: [] for m in METHODS}
    last_gen: dict[tuple, int] = {}

    def add(method, i, d, stop):
        if i - last_gen.get((method, d), -99) < 8:
            return
        entry = float(ctx.c[i])
        if not (np.isfinite(entry) and np.isfinite(stop)) \
                or (entry - stop) * d <= 0 \
                or not _risk_ok(ctx, i, entry, stop):
            return
        risk = abs(entry - stop)
        out[method].append(Trigger(
            f"trend_{method}", int(i), int(d), entry, float(stop),
            entry + d * 2.0 * risk))
        last_gen[(method, d)] = i

    # breakout events: close through last confirmed swing (level kept)
    bos: dict[int, tuple[int, float]] = {}
    hi = lo_ = None
    si = 0
    for i in range(n):
        while si < len(ctx.swings) and ctx.swings[si][0] + 2 <= i:
            _idx, price, kind = ctx.swings[si]
            if kind > 0:
                hi = price
            else:
                lo_ = price
            si += 1
        if hi is not None and ctx.c[i] > hi:
            bos[i] = (1, hi)
            hi = None
        if lo_ is not None and ctx.c[i] < lo_:
            bos[i] = (-1, lo_)
            lo_ = None

    for i in range(60, n):
        d = ctx.gate_dir(i, gate)
        if d == 0 or not np.isfinite(ctx.atr[i]) or ctx.atr[i] <= 0:
            continue
        a = ctx.atr[i]
        # (2) breakout + hold: BOS at i-1, hold at i
        if i - 1 in bos and bos[i - 1][0] == d:
            level = bos[i - 1][1]
            if d > 0 and ctx.lo[i] >= level - 0.15 * a \
                    and ctx.c[i] > level:
                add("breakout_hold", i, d, level - 0.10 * a)
            if d < 0 and ctx.h[i] <= level + 0.15 * a \
                    and ctx.c[i] < level:
                add("breakout_hold", i, d, level + 0.10 * a)
        # pullback geometry shared by (1) and (3)
        win = slice(i - 11, i + 1)
        if d > 0:
            extreme = np.nanmax(ctx.h[max(0, i - 23):i - 3]) \
                if i >= 24 else np.nanmax(ctx.h[:i])
            pull = np.nanmin(ctx.lo[win])
            depth = extreme - pull
        else:
            extreme = np.nanmin(ctx.lo[max(0, i - 23):i - 3]) \
                if i >= 24 else np.nanmin(ctx.lo[:i])
            pull = np.nanmax(ctx.h[win])
            depth = pull - extreme
        if not np.isfinite(depth) or not np.isfinite(ctx.c[i]):
            continue
        conf = confirmation_candle(df, i, d) is not None
        # (1) pullback into value zone + confirmation
        if depth >= 0.75 * a and conf:
            levels = [ctx.ema50[i]]
            defended = ctx.last_lo[i] if d > 0 else ctx.last_hi[i]
            if np.isfinite(defended):
                levels.append(defended)
            for lv in levels:
                if not np.isfinite(lv):
                    continue
                touched = (lv - 0.5 * a <= pull <= lv + 0.25 * a) \
                    if d > 0 else \
                    (lv - 0.25 * a <= pull <= lv + 0.5 * a)
                if touched:
                    stop = pull - 0.10 * a if d > 0 else pull + 0.10 * a
                    add("pullback_zone", i, d, stop)
                    break
        # (3) EMA20/50 bounce rejection
        if depth >= 0.5 * a:
            for e in (ctx.ema20[i], ctx.ema50[i]):
                if not np.isfinite(e):
                    continue
                touch_win = slice(i - 2, i + 1)
                if d > 0:
                    touched = np.nanmin(ctx.lo[touch_win]) <= e + 0.10 * a
                    rejected = ctx.c[i] > e and (
                        conf or (min(ctx.o[i], ctx.c[i]) - ctx.lo[i])
                        >= 0.5 * abs(ctx.c[i] - ctx.o[i]))
                    stop = np.nanmin(ctx.lo[i - 5:i + 1]) - 0.10 * a
                else:
                    touched = np.nanmax(ctx.h[touch_win]) >= e - 0.10 * a
                    rejected = ctx.c[i] < e and (
                        conf or (ctx.h[i] - max(ctx.o[i], ctx.c[i]))
                        >= 0.5 * abs(ctx.c[i] - ctx.o[i]))
                    stop = np.nanmax(ctx.h[i - 5:i + 1]) + 0.10 * a
                if touched and rejected:
                    add("ema_bounce", i, d, stop)
                    break
    seen = set()
    for method in ("pullback_zone", "ema_bounce", "breakout_hold"):
        for t in out[method]:
            if (t.index, t.direction) in seen:
                continue
            seen.add((t.index, t.direction))
            out["combined"].append(t)
    out["combined"].sort(key=lambda t: t.index)
    return out


def simulate_exit(ctx: TrendContext, t: Trigger, mode: str,
                  spread: float = SPREAD) -> dict | None:
    """One trade under one exit mode. Stop-first; MFE/give-back kept."""
    n = len(ctx.df)
    # Exact snapshot, read once (round11): string/lying
    # entry/stop coerced, and t.entry/t.stop were re-read
    # inside the walk (callback TOCTOU).
    _exact = (int, float, np.float16, np.float32, np.float64,
              np.int8, np.int16, np.int32, np.int64,
              np.uint8, np.uint16, np.uint32, np.uint64)
    def _num(v):
        if type(v) not in _exact:
            return None
        try:
            out = float(v)
        except (OverflowError, ValueError):
            return None
        return out if math.isfinite(out) else None
    try:
        i_raw, d_raw = t.index, t.direction
        entry, stop0 = _num(t.entry), _num(t.stop)
        spread_v = _num(spread)
    except Exception:  # noqa: BLE001 — degenerate input is absent, never a crash
        return None
    d = int(d_raw) if type(d_raw) in _exact \
        and _num(d_raw) in (1.0, -1.0) else 0
    if type(mode) is not str or mode not in EXIT_MODES or d == 0 \
            or type(i_raw) not in (int, np.int8, np.int16,
                                   np.int32, np.int64,
                                   np.uint8, np.uint16,
                                   np.uint32, np.uint64) \
            or not 0 <= int(i_raw) < n \
            or entry is None or stop0 is None \
            or not 0 < entry <= 10 ** 7 \
            or not 0 < stop0 <= 10 ** 7 \
            or spread_v is None or not 0 <= spread_v <= 100 \
            or (entry - stop0) * d < entry * 1e-5 \
            or (entry - stop0) * d > entry:
        return None
    i, spread = int(i_raw), spread_v
    risk = abs(entry - stop0)
    if risk <= 0 or i + 1 >= n:
        return None
    cost = spread / risk
    horizon = HORIZON.get(ctx.tf, 240)
    end = min(n, i + 1 + horizon)
    fixed_r = {"fixed15": 1.5, "fixed2": 2.0, "fixed3": 3.0,
               "fixed2_choch": 2.0}.get(mode)
    target = entry + d * fixed_r * risk if fixed_r else None
    stop = stop0
    mfe = 0.0
    for j in range(i + 1, end):
        if not np.all(np.isfinite(
                [ctx.o[j], ctx.h[j], ctx.lo[j], ctx.c[j]])) \
                or min(ctx.o[j], ctx.h[j], ctx.lo[j],
                       ctx.c[j]) <= 0 \
                or ctx.h[j] < ctx.lo[j] \
                or not 0.5 * entry <= ctx.o[j] <= 2.0 * entry:
            # Corrupt/foreign bar voids the outcome: skipping
            # it booked exits past a stop nobody saw (round11).
            return None
        # favourable excursion available before this bar's stop test
        # is counted only if the stop survives the bar (stop-first).
        fav = (ctx.h[j] - entry) / risk if d > 0 \
            else (entry - ctx.lo[j]) / risk
        stopped = ctx.lo[j] <= stop if d > 0 else ctx.h[j] >= stop
        if stopped:
            fill = min(float(ctx.o[j]), stop) if d > 0 \
                else max(float(ctx.o[j]), stop)  # gap fills at open
            r = (fill - entry) * d / risk - cost
            return {"r": float(r), "exit": j, "why": "stop",
                    "mfe": float(mfe), "giveback": float(mfe - r),
                    "hold": j - i}
        mfe = max(mfe, fav)
        if target is not None and ((d > 0 and ctx.h[j] >= target)
                                   or (d < 0 and ctx.lo[j] <= target)):
            r = fixed_r - cost
            return {"r": float(r), "exit": j, "why": "target",
                    "mfe": float(max(mfe, fixed_r)),
                    "giveback": float(max(mfe, fixed_r) - r),
                    "hold": j - i}
        if mode in ("trail", "trail_choch"):
            swing = ctx.last_lo[j] if d > 0 else ctx.last_hi[j]
            if np.isfinite(swing) and np.isfinite(ctx.atr[j]):
                cand = swing - 0.10 * ctx.atr[j] if d > 0 \
                    else swing + 0.10 * ctx.atr[j]
                if np.isfinite(cand) and cand > 0:
                    stop = max(stop, cand) if d > 0 \
                        else min(stop, cand)
        if mode in ("choch", "trail_choch", "fixed2_choch") \
                and j > i + 2:
            swing = ctx.last_lo[j] if d > 0 else ctx.last_hi[j]
            if np.isfinite(swing) and ((d > 0 and ctx.c[j] < swing)
                                       or (d < 0 and ctx.c[j] > swing)):
                r = (ctx.c[j] - entry) * d / risk - cost
                return {"r": float(r), "exit": j, "why": "choch",
                        "mfe": float(mfe),
                        "giveback": float(mfe - r), "hold": j - i}
    if end < i + 1 + horizon:
        # Truncated horizon is unmeasured, never booked at
        # data end (round11).
        return None
    j = end - 1
    if not np.isfinite(ctx.c[j]) or ctx.c[j] <= 0:
        return None
    r = (ctx.c[j] - entry) * d / risk - cost
    return {"r": float(r), "exit": j, "why": "horizon",
            "mfe": float(mfe), "giveback": float(mfe - r),
            "hold": j - i}


def run_variant(ctx: TrendContext, triggers: list, mode: str) -> dict:
    """Non-overlap one-at-a-time; expectancy + tail/give-back stats."""
    rows, busy = [], -1
    half = len(ctx.df) // 2
    for t in sorted(triggers, key=lambda x: x.index):
        if t.index <= busy:
            continue
        r = simulate_exit(ctx, t, mode)
        if r is None or not np.isfinite(r["r"]) \
                or not np.isfinite(r["mfe"]):
            continue
        r["index"] = t.index
        r["dir"] = t.direction
        rows.append(r)
        busy = r["exit"]
    if not rows:
        return {"n": 0}
    a = np.array([r["r"] for r in rows])
    mfe = np.array([r["mfe"] for r in rows])
    gb = np.array([r["giveback"] for r in rows])
    h1 = [r["r"] for r in rows if r["index"] < half]
    h2 = [r["r"] for r in rows if r["index"] >= half]
    wins, losses = a[a > 0].sum(), -a[a < 0].sum()
    big = mfe >= 1.0
    return {
        "n": len(rows), "exp": round(float(a.mean()), 3),
        "pf": round(float(wins / losses), 2) if losses else None,
        "total": round(float(a.sum()), 1),
        "win": round(float((a > 0).mean()), 3),
        "h1": round(float(np.mean(h1)), 3) if h1 else None,
        "h2": round(float(np.mean(h2)), 3) if h2 else None,
        "n1": len(h1), "n2": len(h2),
        "avg_win": round(float(a[a > 0].mean()), 2) if (a > 0).any()
        else None,
        "avg_loss": round(float(a[a < 0].mean()), 2) if (a < 0).any()
        else None,
        "max_r": round(float(a.max()), 2),
        "tail3": round(float((a >= 3).mean()), 3),
        "mfe": round(float(mfe.mean()), 2),
        "giveback": round(float(gb[big].mean()), 2) if big.any()
        else None,
        "capture": round(float(a[big].sum() / mfe[big].sum()), 2)
        if big.any() and mfe[big].sum() > 0 else None,
        "hold": round(float(np.mean([r["hold"] for r in rows])), 1),
        "long_exp": round(float(np.mean(
            [r["r"] for r in rows if r["dir"] > 0])), 3)
        if any(r["dir"] > 0 for r in rows) else None,
        "short_exp": round(float(np.mean(
            [r["r"] for r in rows if r["dir"] < 0])), 3)
        if any(r["dir"] < 0 for r in rows) else None,
    }


def trend_trades(frames: dict, entry_tf: str,
                 gate: str = "primary") -> dict:
    ctx = TrendContext(frames, entry_tf)
    return gen_entries(ctx, gate)


def earner_triggers(frames: dict, entry_tf: str, method: str,
                    gate: str = "primary") -> list:
    """Registration-ready triggers for one measured shape.
    Unknown method/gate vocabulary is absent, never a KeyError
    (round6; the chart-pattern MTF sibling already refuses so)."""
    if type(method) is not str or type(gate) is not str \
            or method not in METHODS or gate not in GATES:
        return []
    return trend_trades(frames, entry_tf, gate).get(method, [])


# ------------------------------------------------------- registration shape
# Registered live 2026-12-12 (trend register lane).  Three measured
# shapes, each desk-native, live system = measured system:
# - trend_breakout_hold: H1 breakout_hold, primary gate, fixed 3R
#   exit: +0.545R PF 1.88 n=41, halves +0.992/+0.400.
# - trend_combined_choch: M15 combined entries, CHoCH exit
#   +0.223R — management organ live/trend_management.py enacts the
#   measured exit (no broker TP, no ladder banking).
# - trend_ema_bounce_trail: M5 ema_bounce entries, swing-trail exit
#   +0.107R — same organ, trail mode.
from goldenswing.playbooks.registered_earners import _EarnerBase


class _TrendEarnerBase(_EarnerBase):
    _scan_tf = "H1"
    method = "breakout_hold"
    exit_mode = "fixed3"
    management_mode = None  # None = fixed target; else organ mode

    def _ctx(self, scan):
        return TrendContext(
            {"D1": self._d1, "H4": self._h4, self._scan_tf: scan},
            self._scan_tf)

    def _triggers(self, scan):
        ctx = self._ctx(scan)
        pairs = []
        for t in gen_entries(ctx, "primary")[self.method]:
            risk = abs(t.entry - t.stop)
            trig = Trigger(t.kind, t.index, t.direction, t.entry,
                           t.stop,
                           t.entry + t.direction
                           * self.target_r * risk)
            pairs.append((trig, {
                "trigger": self.method,
                "trend_score": round(float(ctx.score[t.index]), 2),
                "components": {k: round(float(v[t.index]), 2)
                               for k, v in ctx.comp.items()},
                "exit_mode": self.exit_mode,
            }))
        return pairs

    def candidates(self, ctx):
        # r_net must stay the lane's: simulate the measured exit
        # over its measured horizon, not the earner base's
        # unified 96-bar fixed-target shape.
        out = super().candidates(ctx)
        from goldenswing.playbooks.registered_earners import _norm
        frame = _norm(ctx.df)
        if frame is None:
            return out
        full = TrendContext(
            {"D1": self._d1, "H4": self._h4,
             self._scan_tf: frame}, self._scan_tf)
        for cand in out:
            trig = Trigger(self.name, cand.signal_index,
                           cand.direction, cand.context["entry"],
                           cand.context["stop"],
                           cand.context["target"])
            _spread = self.spread
            sim = simulate_exit(full, trig, self.exit_mode,
                                spread=_spread)
            if sim is not None and cand.outcome.exit_reason != "open":
                cand.outcome.r_net = float(sim["r"])
                _risk = abs(cand.context["entry"]
                            - cand.context["stop"])
                if _risk > 0 and type(_spread) in (int, float) \
                        and _spread == _spread \
                        and abs(_spread) != float("inf") \
                        and _spread >= 0:
                    cand.outcome.r_gross = (
                        float(sim["r"]) + float(_spread) / _risk)
                    cand.outcome.r_risk_usd = float(_risk)
                    cand.outcome.precharged_spread_usd = \
                        float(_spread)
                else:
                    cand.outcome.r_gross = None
                    cand.outcome.r_risk_usd = None
                    cand.outcome.precharged_spread_usd = None
                cand.outcome.exit_index = int(sim["exit"])
                cand.outcome.exit_reason = str(sim["why"])
                cand.outcome.hold_bars = int(sim["hold"])
            if self.management_mode:
                # Opt into the live trend-management organ: the
                # measured exit has no fixed target, so placement
                # carries no broker TP / ladder banking and the
                # bar-close pass trails / CHoCH-exits instead.
                block = {"mode": self.management_mode,
                         "clock_tf": self._scan_tf}
                cand.context["trend_management"] = dict(block)
                cand.outcome.signal.live_context[
                    "trend_management"] = dict(block)
        return out

    def _check_evidence(self, ev, d):
        if not isinstance(ev, dict):
            return False, "trend evidence absent"
        # Exact score/components (round11): a string score
        # coerced past the measured gate, and an unbounded
        # score/components block was never the measured read
        # (score in [-4.5, 4.5], components in [-1, 1]).
        _exact = (int, float, np.float16, np.float32,
                  np.float64, np.int8, np.int16, np.int32,
                  np.int64, np.uint8, np.uint16, np.uint32,
                  np.uint64)
        raw = ev.get("trend_score", 0)
        if type(raw) not in _exact:
            return False, "trend conviction unmeasured"
        try:
            score = float(raw)
        except (OverflowError, ValueError):
            return False, "trend conviction unmeasured"
        if not math.isfinite(score) or abs(score) < 2.5 \
                or abs(score) > 4.5:
            return False, "trend conviction below measured gate 2.5"
        comps = ev.get("components")
        if comps is not None:
            if not isinstance(comps, dict) or len(comps) > 16:
                return False, "trend components degenerate"
            for v in comps.values():
                if type(v) not in _exact:
                    return False, "trend components degenerate"
                try:
                    fv = float(v)
                except (OverflowError, ValueError):
                    return False, "trend components degenerate"
                if not math.isfinite(fv) or abs(fv) > 1.0:
                    return False, "trend components degenerate"
        if ev.get("exit_mode") != self.exit_mode:
            return False, (
                f"exit mode is not the measured {self.exit_mode} "
                "shape")
        return True, ""


class TrendBreakoutHoldPlaybook(_TrendEarnerBase):
    name = "trend_breakout_hold"
    _scan_tf = "H1"
    method = "breakout_hold"
    exit_mode = "fixed3"
    target_r = 3.0
    measured = ("H1 breakout+hold in D1/H4 trend conviction, fixed "
                "3R: +0.545R PF 1.88 n=41 halves +0.992/+0.400 "
                "(trend lane)")
    description = ("Trend breakout-hold: D1/H4 structure+EMA trend "
                   "conviction >= 2.5, H1 close breaks last confirmed "
                   "swing in trend direction, next bar holds the "
                   "level; stop beyond broken level, 3R target")
    context_description = (
        "H1 entries, any session. Without threaded D1/H4 frames "
        "it produces nothing — trend is never guessed.")


class TrendCombinedChochPlaybook(_TrendEarnerBase):
    name = "trend_combined_choch"
    _scan_tf = "M15"
    method = "combined"
    exit_mode = "choch"
    management_mode = "choch"
    target_r = 2.0  # nominal geometry only; exit is CHoCH
    measured = ("M15 combined trend entries, CHoCH exit: "
                "+0.223R (trend lane)")
    description = ("Trend combined entries (pullback zone / EMA "
                   "bounce / breakout-hold) in D1/H4 trend "
                   "conviction >= 2.5 on M15; exit on CHoCH close "
                   "through last HL/LH via trend-management organ")
    context_description = (
        "M15 entries, any session. Without threaded D1/H4 frames "
        "it produces nothing — trend is never guessed. Managed "
        "by trend_management choch mode: no fixed target.")


class TrendEmaBounceTrailPlaybook(_TrendEarnerBase):
    name = "trend_ema_bounce_trail"
    _scan_tf = "M5"
    method = "ema_bounce"
    exit_mode = "trail"
    management_mode = "trail"
    target_r = 2.0  # nominal geometry only; exit is swing trail
    measured = ("M5 EMA-bounce trend entries, swing-trail exit: "
                "+0.107R (trend lane)")
    description = ("Trend EMA20/50 bounce rejection in D1/H4 "
                   "trend conviction >= 2.5 on M5; stop trails "
                   "behind new HL/LH via trend-management organ")
    context_description = (
        "M5 entries, any session. Without threaded D1/H4 frames "
        "it produces nothing — trend is never guessed. Managed "
        "by trend_management trail mode: no fixed target.")
