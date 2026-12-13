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

import numpy as np
import pandas as pd

from goldenswing.live.atr import atr_series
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
    out = np.full(len(x), np.nan)
    if len(x) < n:
        return out
    k = 2.0 / (n + 1)
    v = float(np.mean(x[:n]))
    out[n - 1] = v
    for i in range(n, len(x)):
        v = x[i] * k + v * (1 - k)
        out[i] = v
    return out


def _struct_series(df: pd.DataFrame) -> np.ndarray:
    """Structure direction in [-1,1] per bar from confirmed swings:
    HH+HL -> +1, LH+LL -> -1, mixed -> +-0.5, unknown -> 0."""
    h = df["high"].to_numpy(float)
    lo = df["low"].to_numpy(float)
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
    c = df["close"].to_numpy(float)
    e50, e200 = ema(c, 50), ema(c, 200)
    out = np.zeros(len(df))
    ok = np.isfinite(e200)
    out[ok & (c > e200) & (e50 > e200)] = 1
    out[ok & (c < e200) & (e50 < e200)] = -1
    mixed = ok & (out == 0)
    out[mixed] = np.sign(c[mixed] - e200[mixed]) * 0.5
    return out


def _asof(htf: pd.DataFrame, values: np.ndarray, tf: str,
          entry: pd.DataFrame, entry_tf: str) -> np.ndarray:
    """HTF value from last bar closed by entry-bar close."""
    end = (pd.to_datetime(htf["time"], utc=True)
           + pd.Timedelta(minutes=DUR[tf])).to_numpy()
    q = (pd.to_datetime(entry["time"], utc=True)
         + pd.Timedelta(minutes=DUR[entry_tf])).to_numpy()
    idx = np.searchsorted(end, q, side="right") - 1
    out = np.zeros(len(entry))
    ok = idx >= 0
    out[ok] = values[idx[ok]]
    return out


class TrendContext:
    """Trend evidence per entry bar + entry-TF organs."""

    def __init__(self, frames: dict, entry_tf: str):
        self.tf = entry_tf
        self.df = frames[entry_tf]
        df = self.df
        self.h = df["high"].to_numpy(float)
        self.lo = df["low"].to_numpy(float)
        self.c = df["close"].to_numpy(float)
        self.o = df["open"].to_numpy(float)
        self.atr = atr_series(self.h, self.lo, self.c)
        self.ema20 = ema(self.c, 20)
        self.ema50 = ema(self.c, 50)
        self.entry_struct = _struct_series(df)
        comp = {}
        for tf in ("D1", "H4"):
            comp[f"{tf}_struct"] = _asof(
                frames[tf], _struct_series(frames[tf]), tf, df, entry_tf)
            comp[f"{tf}_ema"] = _asof(
                frames[tf], _ema_dir(frames[tf]), tf, df, entry_tf)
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
        s = self.score[i]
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
        raise ValueError(gate)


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
        if (entry - stop) * d <= 0 or not _risk_ok(ctx, i, entry, stop):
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
            extreme = ctx.h[max(0, i - 23):i - 3].max() \
                if i >= 24 else ctx.h[:i].max()
            pull = ctx.lo[win].min()
            depth = extreme - pull
        else:
            extreme = ctx.lo[max(0, i - 23):i - 3].min() \
                if i >= 24 else ctx.lo[:i].min()
            pull = ctx.h[win].max()
            depth = pull - extreme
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
                    touched = ctx.lo[touch_win].min() <= e + 0.10 * a
                    rejected = ctx.c[i] > e and (
                        conf or (min(ctx.o[i], ctx.c[i]) - ctx.lo[i])
                        >= 0.5 * abs(ctx.c[i] - ctx.o[i]))
                    stop = ctx.lo[i - 5:i + 1].min() - 0.10 * a
                else:
                    touched = ctx.h[touch_win].max() >= e - 0.10 * a
                    rejected = ctx.c[i] < e and (
                        conf or (ctx.h[i] - max(ctx.o[i], ctx.c[i]))
                        >= 0.5 * abs(ctx.c[i] - ctx.o[i]))
                    stop = ctx.h[i - 5:i + 1].max() + 0.10 * a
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
    i, d = t.index, t.direction
    risk = abs(t.entry - t.stop)
    if risk <= 0 or i + 1 >= n:
        return None
    cost = spread / risk
    horizon = HORIZON[ctx.tf]
    end = min(n, i + 1 + horizon)
    fixed_r = {"fixed15": 1.5, "fixed2": 2.0, "fixed3": 3.0,
               "fixed2_choch": 2.0}.get(mode)
    target = t.entry + d * fixed_r * risk if fixed_r else None
    stop = t.stop
    mfe = 0.0
    for j in range(i + 1, end):
        # favourable excursion available before this bar's stop test
        # is counted only if the stop survives the bar (stop-first).
        fav = (ctx.h[j] - t.entry) / risk if d > 0 \
            else (t.entry - ctx.lo[j]) / risk
        stopped = ctx.lo[j] <= stop if d > 0 else ctx.h[j] >= stop
        if stopped:
            fill = min(float(ctx.o[j]), stop) if d > 0 \
                else max(float(ctx.o[j]), stop)  # gap fills at open
            r = (fill - t.entry) * d / risk - cost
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
            if np.isfinite(swing):
                cand = swing - 0.10 * ctx.atr[j] if d > 0 \
                    else swing + 0.10 * ctx.atr[j]
                stop = max(stop, cand) if d > 0 else min(stop, cand)
        if mode in ("choch", "trail_choch", "fixed2_choch") \
                and j > i + 2:
            swing = ctx.last_lo[j] if d > 0 else ctx.last_hi[j]
            if np.isfinite(swing) and ((d > 0 and ctx.c[j] < swing)
                                       or (d < 0 and ctx.c[j] > swing)):
                r = (ctx.c[j] - t.entry) * d / risk - cost
                return {"r": float(r), "exit": j, "why": "choch",
                        "mfe": float(mfe),
                        "giveback": float(mfe - r), "hold": j - i}
    j = end - 1
    r = (ctx.c[j] - t.entry) * d / risk - cost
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
        if r is None:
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
    """Registration-ready triggers for one measured shape."""
    return trend_trades(frames, entry_tf, gate)[method]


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
            sim = simulate_exit(full, trig, self.exit_mode,
                                spread=self.spread)
            if sim is not None and cand.outcome.exit_reason != "open":
                cand.outcome.r_net = float(sim["r"])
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
        if abs(float(ev.get("trend_score", 0))) < 2.5:
            return False, "trend conviction below measured gate 2.5"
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
