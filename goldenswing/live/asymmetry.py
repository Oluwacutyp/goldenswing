"""Asymmetry Score — the rework's single decision number (spec §2).

Replaces the STATE 3-5 AND-chain's permission logic on the arrival
path: six evidence blocks, each scored on its own terms, summed to
0-100.  Confirmations (sweep / displacement / CHoCH / FVG) do NOT
live here — they are funding events (live/funding.py consumers in
the runner) that release size against a score that already
authorized layer 1.  The only hard lines are elsewhere (risk,
invalidation, manipulation, caps — spec §3.1/§4.4); this module
never gates, it measures.

Design rules (program directive, owner 2026-10-21):
- Components are a REGISTRY: name -> (evaluator, max points).
  P3 adds components / styles by registration, not surgery.
- Style floors are config data (STYLE_FLOORS), not constants
  buried in call sites.
- NO timeframe role is a premise: the caller passes the frames it
  chose (style presets pick defaults); every component reads only
  the frame it is handed.
- Every input comes from frames / ATR / zones / DXY the engine
  already loads.  Where the ideal input does not exist in the
  engine today, the component degrades to a stated neutral and
  flags it — nothing is invented:
  * per-pivot ATR *at formation* is not stored by find_swings;
    spacing uses the causal ATR of the frame up to each pivot
    (atr14 of the prefix), which is the same series the engine
    itself would have seen at that bar.
  * narrative STATE 6 acceptance evidence has no numeric feed;
    it is not a component (spec §2 scope note).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable

import numpy as np
import pandas as pd

from .confirmation import BREAK_BODY_WICK_MIN, BREAK_MIN_ATR
from .dxy import dxy_bonus
from .multitf import atr14, find_swings
from .patterns import session_label
from .zones import SWING_N

# ------------------------------------------------------------- config

#: Block maxima (owner-reviewed weights, spec §2).  Sum = 100.
DEFAULT_WEIGHTS: dict[str, float] = {
    "structure": 30.0,
    "efficiency": 25.0,
    "pullback": 15.0,
    "location": 15.0,
    "session": 10.0,
    "macro": 5.0,
}

#: Per-style score floors (spec §3.3 v2).  Registry-shaped: P3
#: registers new styles here without touching the scorer.  The
#: ZONE_PATH row is the P1 arrival path: floor 50 + Location >= 12
#: as a trade-TYPE condition (without the zone, this is not that
#: trade), NO structure minimum.  Open-space rows are config for
#: build 2 — declared so the registry is complete, unused by P1.
STYLE_FLOORS: dict[str, dict] = {
    "ZONE_PATH": {"floor": 50.0, "min_location": 12.0,
                  "min_structure": 0.0},
    "MACRO_SWING_OPEN": {"floor": 60.0, "min_location": 0.0,
                         "min_structure": 15.0, "min_efficiency": 10.0,
                         "min_structure_efficiency": 35.0},
    "INTRADAY_CONTINUATION": {"floor": 65.0, "min_location": 0.0,
                              "min_structure": 18.0,
                              "min_efficiency": 12.0, "min_pullback": 6.0,
                              "min_structure_efficiency": 35.0},
    "MICRO_SCALP_OPEN": {"floor": 55.0, "min_location": 0.0,
                         "min_structure": 15.0, "min_efficiency": 10.0,
                         "min_structure_efficiency": 35.0},
    "RANGE": {"floor": 45.0, "min_location": 8.0,
              "min_structure": 0.0},
}


def floor_for(path: str) -> dict:
    """Floor row for a decision path (copy — callers may not
    mutate the registry).  A non-string / unknown path reads as
    the default ZONE_PATH row, never a crash."""
    if not isinstance(path, str):
        return dict(STYLE_FLOORS["ZONE_PATH"])
    return dict(STYLE_FLOORS.get(path, STYLE_FLOORS["ZONE_PATH"]))


# ------------------------------------------------------------- types

@dataclass
class ScoreContext:
    """Everything a component may read.  Built by the caller from
    state the engine already holds; components never fetch."""

    direction: int                      # +1 long / -1 short
    frame: pd.DataFrame | None = None   # trigger-TF closed bars
    atr: float = 0.0                    # ATR on the trigger frame
    price: float = 0.0
    style: str = ""
    zone: dict | None = None            # armed zone (zones.to_dict)
    opposing_zone: dict | None = None   # nearest opposing zone dict
    range_frame: pd.DataFrame | None = None  # dealing-range frame
    verdict: dict | None = None         # hierarchy verdict (macro)
    dxy_corr: float | None = None
    session_info: dict | None = None    # patterns.session_label()
    # --- P3 inputs (all optional; absent = P1 behaviour) --------
    smt_direction: int = 0              # live SMT event direction
    smt_context: str = ""               # "reversal" | "trend"
    adr_consumed_pct: float | None = None   # day fuel gauge (S8)
    adr_applies: bool = False           # continuation-family trade
    day_levels: list | None = None      # session/prior extremes


@dataclass
class ComponentResult:
    name: str
    points: float
    max_points: float
    subs: dict = field(default_factory=dict)
    flags: list = field(default_factory=list)


@dataclass
class AsymmetryScore:
    total: float
    direction: int
    flipped: bool
    components: dict = field(default_factory=dict)  # name -> result
    weights: dict = field(default_factory=dict)
    #: Step 16: when the structure block flipped, the evidence for
    #: it — {"direction", "pivot", "breach_atr", "opposite_total"}
    #: (opposite_total None when no re-score was taken).  Consumers
    #: weigh this; the score itself never gates.
    flip_evidence: dict | None = None

    def component(self, name: str) -> float:
        from ..finite import finite_or
        r = self.components.get(name)
        return finite_or(r.points, 0.0) if r is not None else 0.0

    def breakdown(self) -> dict:
        """Journal/status shape (spec §6): every component's
        points, sub-scores and flags, plus the total."""
        from ..finite import finite_or, sanitize_finite
        out = {"total": round(finite_or(self.total, 0.0), 2),
               "direction": _direction(self.direction),
               "flipped": bool(self.flipped)}
        for name, r in self.components.items():
            out[name] = {
                "points": round(finite_or(r.points, 0.0), 2),
                "max": finite_or(r.max_points, 0.0),
                "subs": {k: (round(float(v), 3)
                             if isinstance(v, (int, float))
                             and not isinstance(v, bool)
                             and math.isfinite(float(v)) else
                             sanitize_finite(v))
                         for k, v in r.subs.items()},
                "flags": list(r.flags),
            }
        if self.flip_evidence:
            fe = self.flip_evidence
            out["flip_evidence"] = {
                "direction": _direction(
                    fe.get("direction", self.direction)),
                "pivot": round(finite_or(fe.get("pivot"), 0.0), 3),
                "breach_atr": round(
                    finite_or(fe.get("breach_atr"), 0.0), 3),
                "opposite_total": (
                    None if fe.get("opposite_total") is None
                    else round(finite_or(fe["opposite_total"], 0.0),
                               2))}
        return out


# ------------------------------------------------------------- helpers

def _clamp01(x: float) -> float:
    from ..finite import clamp_finite
    return clamp_finite(x, 0.0, 1.0, 0.0)


def _finite_pos(x) -> float | None:
    """A finite, strictly positive, non-bool number, else None.
    Prices, ATRs and levels are never bool/str/NaN/inf/<=0 — a
    corrupt reading is ABSENT evidence, never a fabricated one."""
    if isinstance(x, (bool, str, bytes)):
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and v > 0 else None


def _direction(x) -> int:
    """Exactly +1 / -1 (integral floats allowed), else 0.  A
    direction of 0/2/NaN/True/"1" is not a side — scoring it as
    short (the old ``direction > 0`` else-branch) fabricated a
    whole opposite-side read."""
    if isinstance(x, (bool, str, bytes)):
        return 0
    try:
        v = float(x)
    except (TypeError, ValueError):
        return 0
    return int(v) if v in (1.0, -1.0) else 0


def _sound_frame(frame, *, ohlc: bool = True):
    """The frame if every bar is geometrically possible, else
    None.  One corrupt bar (NaN/inf/negative/inverted, missing or
    non-numeric column) voids the read: components measured
    through it fabricated points (inverted bars scored full
    efficiency; an inf high scored full location curve)."""
    if not isinstance(frame, pd.DataFrame):
        return None
    cols = ("open", "high", "low", "close") if ohlc \
        else ("high", "low")
    if not set(cols).issubset(frame.columns):
        return None
    if not len(frame):
        return frame
    try:
        arr = {}
        for c in cols:
            if not pd.api.types.is_numeric_dtype(frame[c]) \
                    or pd.api.types.is_bool_dtype(frame[c]):
                return None
            arr[c] = frame[c].to_numpy(dtype=float)
    except Exception:  # noqa: BLE001 — corrupt input is absent
        return None
    for c in cols:
        if not np.all(np.isfinite(arr[c])) \
                or not np.all(arr[c] > 0):
            return None
    if np.any(arr["high"] < arr["low"]):
        return None
    if ohlc and (np.any(arr["high"] < np.maximum(arr["open"],
                                                 arr["close"]))
                 or np.any(arr["low"] > np.minimum(arr["open"],
                                                   arr["close"]))):
        return None
    return frame


def _clean_zone(zone):
    """Armed zone dict with a possible band, else an invalid
    marker (present-but-corrupt is NOT absent: re-grading it as
    a pullback / open road fabricated points)."""
    if zone is None:
        return None
    if not isinstance(zone, dict):
        return {"_invalid": True}
    top = _finite_pos(zone.get("top"))
    bottom = _finite_pos(zone.get("bottom"))
    if top is None or bottom is None or top < bottom:
        return {"_invalid": True}
    out = dict(zone)
    out["top"], out["bottom"] = top, bottom
    if not out.get("lifecycle"):
        t = out.get("touches", 0)
        if isinstance(t, (bool, str, bytes)):
            return {"_invalid": True}
        try:
            t = float(t)
        except (TypeError, ValueError):
            return {"_invalid": True}
        if not math.isfinite(t) or t < 0:
            return {"_invalid": True}
        out["touches"] = int(t)
    return out


def _clean_opposing(opp):
    if opp is None:
        return None
    if not isinstance(opp, dict):
        return {"_invalid": True}
    level = _finite_pos(opp.get("level"))
    if level is None:
        return {"_invalid": True}
    out = dict(opp)
    out["level"] = level
    return out


def _normalized_ctx(ctx: ScoreContext) -> ScoreContext:
    """Degenerate-input seam: every field the components read is
    proven here once, so no component re-derives trust.  Clean
    contexts pass through value-identical."""
    dxy = ctx.dxy_corr
    if isinstance(dxy, (bool, str, bytes)):
        dxy = None
    else:
        try:
            dxy = float(dxy) if dxy is not None else None
        except (TypeError, ValueError):
            dxy = None
        if dxy is not None and not (math.isfinite(dxy)
                                    and -1.0 <= dxy <= 1.0):
            dxy = None
    adr = ctx.adr_consumed_pct
    if isinstance(adr, (bool, str, bytes)):
        adr = None
    else:
        try:
            adr = float(adr) if adr is not None else None
        except (TypeError, ValueError):
            adr = None
        if adr is not None and not (math.isfinite(adr) and adr >= 0):
            adr = None
    levels = None
    if isinstance(ctx.day_levels, (list, tuple)):
        levels = [v for v in (_finite_pos(x)
                              for x in ctx.day_levels)
                  if v is not None] or None
    return ScoreContext(
        direction=_direction(ctx.direction),
        frame=_sound_frame(ctx.frame),
        atr=_finite_pos(ctx.atr) or 0.0,
        price=_finite_pos(ctx.price) or 0.0,
        style=ctx.style if isinstance(ctx.style, str) else "",
        zone=_clean_zone(ctx.zone),
        opposing_zone=_clean_opposing(ctx.opposing_zone),
        range_frame=_sound_frame(ctx.range_frame, ohlc=False),
        verdict=ctx.verdict if isinstance(ctx.verdict, dict)
        else None,
        dxy_corr=dxy,
        session_info=ctx.session_info
        if isinstance(ctx.session_info, dict) else None,
        smt_direction=_direction(ctx.smt_direction),
        smt_context=ctx.smt_context
        if ctx.smt_context in ("reversal", "trend") else "",
        adr_consumed_pct=adr,
        adr_applies=ctx.adr_applies is True,
        day_levels=levels)


def _atr_prefix(frame: pd.DataFrame, upto: int, fallback: float) -> float:
    """Causal ATR at bar ``upto`` (what the engine saw then)."""
    fb = _finite_pos(fallback) or 0.0
    try:
        return _finite_pos(atr14(frame.iloc[:upto + 1])) or fb
    except Exception:
        return fb


def _pivots(frame: pd.DataFrame, direction: int):
    """Defended-side pivots (HLs for long, LHs for short) from the
    engine's own swing detector, oldest -> newest."""
    highs, lows = find_swings(frame["high"].to_numpy(dtype=float),
                              frame["low"].to_numpy(dtype=float),
                              SWING_N)
    return lows if direction > 0 else highs


def _spacing_map(dist_atr: float) -> float:
    """<= ~1 ATR full marks; ~3 ATR zero (owner-session curve)."""
    return _clamp01(1.0 - (dist_atr - 1.0) / 2.0)


# ------------------------------------------------------------- components

def _structure(ctx: ScoreContext, max_points: float) -> ComponentResult:
    """Structure integrity: geometric mean of spacing / frequency /
    defense over close-confirmed defended-side pivots.  Geometric
    on purpose: no sub-score compensates for a dead one (a wide
    stop is not excused by frequent pivots)."""
    res = ComponentResult("structure", 0.0, max_points)
    frame = ctx.frame
    if frame is None or len(frame) < 2 * SWING_N + 5 or ctx.atr <= 0:
        res.flags.append("structure_no_data")
        res.subs = {"spacing": 0.0, "frequency": 0.0, "defense": 0.0}
        return res
    close = frame["close"].to_numpy(dtype=float)
    pivots = _pivots(frame, ctx.direction)
    if not pivots:
        res.flags.append("structure_no_pivots")
        res.subs = {"spacing": 0.0, "frequency": 0.0, "defense": 0.0}
        return res
    # --- flip rule (survey 4.4): the flip fires ONLY on a break
    # the structure system itself can see — a close through the
    # last defended pivot by >= BREAK_MIN_ATR on a body-dominated
    # bar (body/wick >= BREAK_BODY_WICK_MIN) closing in the break
    # direction.  Those are the exact criteria confirmation
    # (_find_breaks) and the event detector
    # (multitf.detect_bos_msch_choch) use for a break.  The old
    # rule flipped the evaluated side on ANY 0.1-ATR close through
    # the pivot, including wick-dominated bars the detector reads
    # as no break at all — the two halves of the engine held
    # contradictory definitions of a turn.
    last_pos, last_price = pivots[-1]
    breach = BREAK_MIN_ATR * ctx.atr
    after = close[last_pos + 1:]
    if len(after):
        # Qualifying bars only: through the pivot AND shaped like
        # a break.  The excursion evidence is measured on those
        # bars — a wick that ran far through the pivot is not the
        # break's evidence.
        bar_open = frame["open"].to_numpy(dtype=float)
        bar_high = frame["high"].to_numpy(dtype=float)
        bar_low = frame["low"].to_numpy(dtype=float)
        qualifying = []
        for i in range(last_pos + 1, len(frame)):
            c = float(close[i])
            through = (c < last_price - breach) if ctx.direction > 0 \
                else (c > last_price + breach)
            if not through:
                continue
            o = float(bar_open[i])
            body = abs(c - o)
            wick = max(float(bar_high[i]) - float(bar_low[i]) - body,
                       0.0)
            body_wick = body / wick if wick > 0 else float("inf")
            if body_wick < BREAK_BODY_WICK_MIN:
                continue
            if ctx.direction > 0 and not c < o:
                continue
            if ctx.direction < 0 and not c > o:
                continue
            qualifying.append(c)
        if qualifying:
            res.flags.append("structure_flip")
            # Step 16: the flip's EVIDENCE rides the result — the
            # defended pivot and how far the breaking closes ran
            # through it — so a consumer can name what flipped
            # instead of inheriting a bare verdict.
            if ctx.direction > 0:
                excursion = float(last_price - min(qualifying))
            else:
                excursion = float(max(qualifying) - last_price)
            res.subs = {"spacing": 0.0, "frequency": 0.0,
                        "defense": 0.0, "flip": 1.0,
                        "pivot": float(last_price),
                        "breach_atr": (excursion / ctx.atr
                                       if ctx.atr > 0 else 0.0)}
            return res
    # --- spacing: median inter-pivot distance (formation ATR)
    # blended with the live distance to the last defended pivot
    # (the stop distance actually being underwritten).
    if len(pivots) >= 2:
        dists = []
        for (p0, v0), (p1, v1) in zip(pivots[:-1], pivots[1:]):
            a = _atr_prefix(frame, p1, ctx.atr)
            if a > 0:
                dists.append(abs(v1 - v0) / a)
        spacing_form = _spacing_map(float(np.median(dists))) \
            if dists else 0.3
    else:
        spacing_form = 0.3
    # No real price: the live stop distance is unmeasured — the
    # formation spacing stands alone, never a fabricated live
    # distance off price 0/NaN (which read as a tight stop).
    live_dist = abs(ctx.price - last_price) / ctx.atr \
        if ctx.price > 0 else None
    spacing = 0.5 * spacing_form + 0.5 * _spacing_map(live_dist) \
        if live_dist is not None else spacing_form
    # --- frequency: recency-decayed confirmed-pivot count over
    # the trailing ~80 bars (half-life ~20 bars).
    n = len(frame)
    freq_raw = 0.0
    for pos, _ in pivots:
        age = (n - 1) - pos
        if age <= 80:
            freq_raw += 0.5 ** (age / 20.0)
    frequency = _clamp01(freq_raw / 3.0)
    # --- defense: pivots tested (a later wick within 0.25 ATR)
    # and held (no break-shaped close through).  Latest pivot
    # double-weighted — it is the one the stop hides behind.
    # Nothing tested yet: the held ratio over all pivots is the
    # evidence available.
    highs = frame["high"].to_numpy(dtype=float)
    lows = frame["low"].to_numpy(dtype=float)

    def _held(pos: int, price: float) -> bool:
        # Survey 4.4-remainder (lane 26): a pivot is held unless
        # some bar in the segment closes through it AND is shaped
        # like a break — the detector's own criteria, the same
        # definition the flip rule above uses (close through by
        # >= BREAK_MIN_ATR on a body-dominated bar, body/wick >=
        # BREAK_BODY_WICK_MIN, closing in the break direction).
        # A wick-dominated close-through is a probe, not a break:
        # the old read failed the defense on any 0.1-ATR close,
        # the same contradiction lane 24 fixed for the flip.
        seg = close[pos + 1:]
        if not len(seg):
            return True
        bar_open = frame["open"].to_numpy(dtype=float)
        bar_high = frame["high"].to_numpy(dtype=float)
        bar_low = frame["low"].to_numpy(dtype=float)
        for i in range(pos + 1, len(frame)):
            c = float(close[i])
            through = (c < price - breach) if ctx.direction > 0 \
                else (c > price + breach)
            if not through:
                continue
            o = float(bar_open[i])
            body = abs(c - o)
            wick = max(float(bar_high[i]) - float(bar_low[i]) - body,
                       0.0)
            body_wick = body / wick if wick > 0 else float("inf")
            if body_wick < BREAK_BODY_WICK_MIN:
                continue
            if ctx.direction > 0 and not c < o:
                continue
            if ctx.direction < 0 and not c > o:
                continue
            return False
        return True

    def _tested(pos: int, price: float) -> bool:
        if ctx.direction > 0:
            seg = lows[pos + 2:]
            return bool(len(seg) and (seg <= price + 0.25 * ctx.atr).any())
        seg = highs[pos + 2:]
        return bool(len(seg) and (seg >= price - 0.25 * ctx.atr).any())

    tested = [(p, v) for p, v in pivots if _tested(p, v)]
    pool = tested if tested else pivots
    wsum = 0.0
    hsum = 0.0
    for i, (p, v) in enumerate(pool):
        w = 2.0 if (p, v) == pivots[-1] else 1.0
        wsum += w
        if _held(p, v):
            hsum += w
    defense = (hsum / wsum) if wsum > 0 else 0.0
    if not tested:
        res.flags.append("defense_untested")
    geo = (max(spacing, 0.0) * max(frequency, 0.0)
           * max(defense, 0.0)) ** (1.0 / 3.0)
    res.points = max_points * geo
    res.subs = {"spacing": round(spacing, 3),
                "spacing_formation": round(spacing_form, 3),
                **({"live_dist_atr": round(live_dist, 2)}
                   if live_dist is not None else {}),
                "frequency": round(frequency, 3),
                "defense": round(defense, 3),
                "pivots": float(len(pivots))}
    return res


def _leg_window(frame: pd.DataFrame, direction: int, bars: int = 40):
    """(start_pos, extreme_price) of the current directional leg:
    from the most extreme counter-price of the last ``bars`` bars
    to the last close."""
    sub = frame.tail(bars)
    if direction > 0:
        pos = int(np.argmin(sub["low"].to_numpy(dtype=float)))
        extreme = float(sub["low"].iloc[pos])
    else:
        pos = int(np.argmax(sub["high"].to_numpy(dtype=float)))
        extreme = float(sub["high"].iloc[pos])
    return len(frame) - len(sub) + pos, extreme


def _efficiency(ctx: ScoreContext, max_points: float) -> ComponentResult:
    """Leg efficiency: directional progress per unit of travel on
    the current leg + body dominance of the leg's bars."""
    res = ComponentResult("efficiency", 0.0, max_points)
    frame = ctx.frame
    if frame is None or len(frame) < 10 or ctx.atr <= 0:
        res.flags.append("efficiency_no_data")
        res.subs = {"leg_efficiency": 0.0, "body_dominance": 0.0}
        return res
    start, extreme = _leg_window(frame, ctx.direction)
    seg = frame.iloc[start:]
    highs = seg["high"].to_numpy(dtype=float)
    lows = seg["low"].to_numpy(dtype=float)
    closes = seg["close"].to_numpy(dtype=float)
    opens = seg["open"].to_numpy(dtype=float)
    path = float(np.sum(np.abs(np.diff(
        np.concatenate([[extreme], closes])))))
    net = abs(float(closes[-1]) - extreme) if len(closes) else 0.0
    leg_eff = _clamp01(net / path) if path > 0 else 0.0
    rng = np.maximum(highs - lows, 1e-9)
    body = np.abs(closes - opens) / rng
    with_dir = ((closes - opens) * ctx.direction) > 0
    dom = float(np.mean(body[with_dir])) if bool(with_dir.any()) else 0.0
    against = float(np.mean(body[~with_dir])) \
        if bool((~with_dir).any()) else 0.0
    body_dom = _clamp01(dom - 0.5 * against)
    score01 = 0.6 * leg_eff + 0.4 * body_dom
    res.points = max_points * score01
    res.subs = {"leg_efficiency": round(leg_eff, 3),
                "body_dominance": round(body_dom, 3),
                "leg_bars": float(len(seg))}
    return res


def _pullback(ctx: ScoreContext, max_points: float) -> ComponentResult:
    """Pullback discipline / arrival character (spec §2.3 + A5).

    At a zone (arrival context): the approach leg INTO the zone is
    graded — a sharp, impulsive arrival scores high (initiative
    exhausting into the level); a corrective stair-step grind
    scores low (every step built overhead structure).  Away from a
    zone: the current counter-move is graded as a pullback —
    shallow + corrective scores, deep or impulsive scores 0.
    """
    res = ComponentResult("pullback", 0.0, max_points)
    frame = ctx.frame
    if frame is None or len(frame) < 10 or ctx.atr <= 0:
        res.flags.append("pullback_no_data")
        res.subs = {"depth_frac": 0.0, "character": 0.0}
        return res
    close = frame["close"].to_numpy(dtype=float)
    high = frame["high"].to_numpy(dtype=float)
    low = frame["low"].to_numpy(dtype=float)
    zone = ctx.zone
    if zone is not None and zone.get("_invalid"):
        res.flags.append("pullback_zone_invalid")
        res.subs = {"depth_frac": 0.0, "character": 0.0}
        return res
    if zone is not None:
        # Approach leg: from the last bar price sat >= 0.5 ATR
        # outside the band (on the approach side) to now.
        top, bottom = float(zone["top"]), float(zone["bottom"])
        start = max(0, len(frame) - 30)
        for i in range(len(frame) - 1, max(0, len(frame) - 31), -1):
            outside = (close[i] < bottom - 0.5 * ctx.atr) \
                if ctx.direction > 0 else \
                (close[i] > top + 0.5 * ctx.atr)
            if outside:
                start = i
                break
        seg_c = close[start:]
        seg_h, seg_l = high[start:], low[start:]
        if len(seg_c) >= 2:
            path = float(np.sum(np.abs(np.diff(seg_c))))
            net = abs(float(seg_c[-1]) - float(seg_c[0]))
            eff = _clamp01(net / path) if path > 0 else 0.0
            rng = np.maximum(seg_h - seg_l, 1e-9)
            opens = frame["open"].to_numpy(dtype=float)[start:]
            body = np.abs(seg_c - opens) / rng
            overlaps = 0
            for i in range(1, len(seg_c)):
                lo = max(seg_l[i], seg_l[i - 1])
                hi = min(seg_h[i], seg_h[i - 1])
                if hi >= lo:
                    overlaps += 1
            overlap_ratio = overlaps / max(1, len(seg_c) - 1)
            char = _clamp01(0.5 * eff + 0.5 * float(np.mean(body)))
            if overlap_ratio > 0.7:
                char *= 0.6
                res.flags.append("arrival_stairstep")
            elif eff >= 0.7:
                res.flags.append("arrival_impulsive")
            res.points = max_points * char
            res.subs = {"arrival_efficiency": round(eff, 3),
                        "arrival_body": round(float(np.mean(body)), 3),
                        "overlap_ratio": round(overlap_ratio, 3),
                        "approach_bars": float(len(seg_c))}
            return res
    # Pullback context: depth of the current counter-move against
    # the last impulse leg + its character.
    start, extreme = _leg_window(frame, -ctx.direction, bars=40)
    # The impulse leg runs the other way: from the extreme BEFORE
    # the counter-move's origin.  Depth = counter-move size / the
    # impulse that preceded it, both read off the same window.
    seg = frame.iloc[max(0, start - 40):]
    if len(seg) < 5:
        res.subs = {"depth_frac": 0.0, "character": 0.0}
        return res
    closes = seg["close"].to_numpy(dtype=float)
    cur = float(close[-1])
    if ctx.direction > 0:
        peak = float(np.max(seg["high"].to_numpy(dtype=float)))
        trough_before = float(np.min(
            seg["low"].to_numpy(dtype=float)[:int(
                np.argmax(seg["high"].to_numpy(dtype=float))) + 1]))
        impulse = peak - trough_before
        depth = (peak - cur) / impulse if impulse > 0 else 0.0
    else:
        trough = float(np.min(seg["low"].to_numpy(dtype=float)))
        peak_before = float(np.max(
            seg["high"].to_numpy(dtype=float)[:int(
                np.argmin(seg["low"].to_numpy(dtype=float))) + 1]))
        impulse = peak_before - trough
        depth = (cur - trough) / impulse if impulse > 0 else 0.0
    depth = _clamp01(depth)
    opens = seg["open"].to_numpy(dtype=float)
    rng = np.maximum(seg["high"].to_numpy(dtype=float)
                     - seg["low"].to_numpy(dtype=float), 1e-9)
    body = np.abs(closes - opens) / rng
    counter_bodies = body[-max(3, len(seg) // 3):]
    impulsive_counter = float(np.mean(counter_bodies)) \
        if len(counter_bodies) else 0.0
    if depth > 0.62:
        pts01 = 0.0
        res.flags.append("pullback_deep")
    elif impulsive_counter >= 0.65 and depth > 0.25:
        pts01 = 0.0
        res.flags.append("pullback_impulsive")
    else:
        pts01 = _clamp01(1.0 - max(0.0, depth - 0.382) / (0.618 - 0.382))
        pts01 *= _clamp01(1.2 - impulsive_counter)
    res.points = max_points * pts01
    res.subs = {"depth_frac": round(depth, 3),
                "character": round(impulsive_counter, 3)}
    return res


def _location(ctx: ScoreContext, max_points: float) -> ComponentResult:
    """Location & draw (spec §2.4): curve position (30%) + zone
    context (40%, graded by the CORRECTED zone grade + lifecycle)
    + draw to the next opposing magnet (30%)."""
    res = ComponentResult("location", 0.0, max_points)
    subs = {"curve": 0.0, "zone": 0.0, "draw": 0.0}
    if ctx.price <= 0:
        # Curve/zone/draw are all price-relative: no real price,
        # no location points (NaN price read curve position as
        # premium/discount full marks).
        res.flags.append("location_no_price")
        res.subs = subs
        return res
    frame = ctx.range_frame if ctx.range_frame is not None \
        else ctx.frame
    # --- curve position within the dealing range
    if frame is not None and len(frame) >= 20:
        win = frame.tail(120)
        hi = float(win["high"].max())
        lo = float(win["low"].min())
        if hi > lo:
            pos = (ctx.price - lo) / (hi - lo)
            if ctx.direction > 0:
                curve01 = _clamp01(1.5 - 1.5 * max(0.0, pos - 0.25) / 0.75) \
                    if pos > 0.25 else 1.0
                if pos >= 0.75:
                    curve01 = 0.0
            else:
                curve01 = _clamp01(1.5 - 1.5 * max(0.0, 0.75 - pos) / 0.75) \
                    if pos < 0.75 else 1.0
                if pos <= 0.25:
                    curve01 = 0.0
            subs["curve"] = curve01 * 0.30
            subs["curve_pos"] = round(pos, 3)
    # --- zone context: the corrected grade (score after A1) +
    # lifecycle (A2).  A used-up zone contributes nothing and is
    # flagged — the decision flow abandons it before floors.
    zone = ctx.zone
    if zone is not None and zone.get("_invalid"):
        res.flags.append("zone_invalid")
        zone = None
        subs["zone_invalid"] = 1.0
    if zone is not None and ctx.atr > 0:
        top, bottom = float(zone["top"]), float(zone["bottom"])
        lifecycle = str(zone.get("lifecycle") or "")
        if not lifecycle:
            touches = int(zone.get("touches", 0) or 0)
            status = str(zone.get("status", "active"))
            lifecycle = "used_up" if status != "active" or touches >= 3 \
                else ("fresh" if touches == 0 else "tested")
        tier = str(zone.get("tier", "MINOR"))
        if lifecycle == "used_up":
            res.flags.append("zone_used_up")
        else:
            inside = bottom <= ctx.price <= top
            dist = 0.0 if inside else min(
                abs(ctx.price - top), abs(ctx.price - bottom)) / ctx.atr
            # An armed_band zone is the setup's own entry level
            # (marked by the hierarchy, no ZoneStore grade): the
            # at-the-level share is credited in full — inventing a
            # MINOR/tested discount for it would grade a level the
            # system itself armed below a level it merely stored.
            armed_band = zone.get("armed_band") is True
            base = 6.0 if tier == "MAJOR" or armed_band else 4.0
            if inside:
                z = base
            elif dist <= 0.5:
                z = base * 0.5
            else:
                z = 0.0
            if lifecycle == "tested" and not armed_band:
                z *= 0.75
            subs["zone"] = (z / 6.0) * 0.40
            subs["zone_lifecycle"] = lifecycle
    # --- draw: room to the next opposing magnet.  For an
    # at-zone trade the draw is the opposing structural zone
    # (§2.4: the magnet the position's own ladder targets) or,
    # when none is known, the open-road default below — the P1
    # contract the ZONE_PATH Location >= 12 condition is built
    # on.  P3: day levels (unswept Asia/London extremes,
    # prior-day high/low — S3's session liquidity objects) feed
    # the draw of OPEN-SPACE trades (no zone context): there
    # the day's liquidity map is the location read.  They never
    # reprice an at-zone trade by mere proximity — session
    # extremes sit within ~1 ATR of most intraday entries and
    # a session pool ahead is the trade's first waypoint, not
    # its terminus (the P3 pullback regression: an Asia extreme
    # 0.7 ATR ahead compressed location to 11.1 < 12 where P1
    # read the open road).  The journey geometry keeps its own
    # nearest-magnet read for open-space decisions.
    opp = ctx.opposing_zone
    draw_level = None
    opp_invalid = bool(opp is not None and opp.get("_invalid"))
    if opp is not None and not opp_invalid:
        draw_level = float(opp["level"])
    if draw_level is None and not opp_invalid and zone is None \
            and not subs.get("zone_invalid") \
            and ctx.day_levels and ctx.atr > 0:
        ahead = [float(x) for x in ctx.day_levels
                 if (float(x) - ctx.price) * ctx.direction
                 > 0.2 * ctx.atr]
        if ahead:
            draw_level = min(ahead,
                             key=lambda x: abs(x - ctx.price))
            subs["draw_source"] = "day_level"
    if draw_level is not None and ctx.atr > 0:
        d = abs(draw_level - ctx.price) / ctx.atr
        subs["draw"] = _clamp01((d - 0.5) / 1.5) * 0.30
        subs["draw_atr"] = round(d, 2)
    elif opp_invalid or subs.get("zone_invalid"):
        # A corrupt magnet/zone is not an open road.
        subs["draw"] = 0.0
        res.flags.append("draw_invalid")
    else:
        subs["draw"] = 0.8 * 0.30  # no known magnet: open road,
        # small uncertainty discount (input absent, not invented)
        res.flags.append("draw_unmeasured")
    res.points = max_points * _clamp01(
        subs["curve"] + subs["zone"] + subs["draw"])
    res.subs = {k: (round(v, 3) if isinstance(v, float) else v)
                for k, v in subs.items()}
    return res


def _session(ctx: ScoreContext, max_points: float) -> ComponentResult:
    """Session & vol character (spec §2.5): killzone/session quality
    (7) + volume character (3).  A scalar on aggression, never a
    gate — thin hours score low, they do not forbid."""
    res = ComponentResult("session", 0.0, max_points)
    info = ctx.session_info
    if info is None and ctx.frame is not None and len(ctx.frame):
        try:
            info = session_label(ctx.frame.index[-1])
        except Exception:
            info = None
    sess_pts = 0.5  # neutral when unknown
    if info:
        if info.get("in_killzone") is True:
            sess_pts = 1.0
        elif str(info.get("session", "")) in ("london", "new_york",
                                              "london_ny_overlap"):
            sess_pts = 0.75
        elif str(info.get("session", "")) == "asia":
            sess_pts = 0.35
    vol_pts = 0.5
    frame = ctx.frame
    if frame is not None and "volume" in frame.columns \
            and len(frame) >= 21:
        try:
            if not pd.api.types.is_numeric_dtype(frame["volume"]) \
                    or pd.api.types.is_bool_dtype(frame["volume"]):
                raise ValueError("volume dtype")
            v = frame["volume"].to_numpy(dtype=float)[-21:]
            if not np.all(np.isfinite(v)) or np.any(v < 0):
                raise ValueError("volume corrupt")
            mean = float(np.mean(v[:-1]))
            ratio = float(v[-1]) / mean if mean > 0 else 0.0
            if not math.isfinite(ratio):
                raise ValueError("volume ratio")
            vol_pts = 1.0 if ratio >= 1.0 else (
                0.6 if ratio >= 0.7 else 0.3)
            res.subs["volume_ratio"] = round(ratio, 2)
        except Exception:
            res.flags.append("volume_unmeasured")
    else:
        res.flags.append("volume_unmeasured")
    res.points = max_points * (0.7 * sess_pts + 0.3 * vol_pts)
    res.subs.update({"session_pts": round(sess_pts, 2),
                     "vol_pts": round(vol_pts, 2)})
    # --- S8 fuel gauge (P3): past ~85% ADR consumed, a
    # CONTINUATION trade is buying the tail of the day's range —
    # the block de-rates (priced, NEVER gated: trend days print
    # 120-150% and the extension is allowed, it just scores what
    # it is).  Only the runner knows the trade's family, so the
    # de-rate applies only when ctx.adr_applies is set.
    if ctx.adr_applies and ctx.adr_consumed_pct is not None \
            and ctx.adr_consumed_pct >= 85.0:
        pct = float(ctx.adr_consumed_pct)
        if pct >= 150.0:
            factor = 0.30
        elif pct >= 100.0:
            factor = 0.80 - (pct - 100.0) / 50.0 * 0.35
        else:
            factor = 1.0 - (pct - 85.0) / 15.0 * 0.20
        res.points *= factor
        res.flags.append("adr_spent")
        res.subs["adr_consumed_pct"] = round(pct, 1)
        res.subs["adr_factor"] = round(factor, 2)
    return res


def _macro(ctx: ScoreContext, max_points: float) -> ComponentResult:
    """Macro alignment (spec §2.6): hierarchy verdict legs as
    CONTEXT (gate 0 demoted — the verdict informs, never permits)
    + DXY colour.  Opposing HTF biases bleed the block toward 0;
    they never veto."""
    res = ComponentResult("macro", 0.0, max_points)
    aligned = 0.0
    legs = 0.0
    verdict = ctx.verdict or {}
    for key in ("bias_d1", "bias_h4"):
        b = verdict.get(key)
        if b is None:
            continue
        if isinstance(b, bool):
            continue
        b = _direction(b) if b != 0 else 0
        if b == 0 and verdict.get(key) not in (0, 0.0):
            continue  # corrupt leg: absent, not opposing
        legs += 1.0
        if b == ctx.direction:
            aligned += 1.0
        elif b == 0:
            aligned += 0.5
    base01 = (aligned / legs) if legs else 0.5
    if not legs:
        res.flags.append("macro_no_verdict")
    bonus, _ = dxy_bonus(ctx.dxy_corr)
    res.subs = {"aligned": round(base01, 2), "dxy_bonus": bonus}
    # --- S7 SMT (P3): a live structural divergence event is
    # transmission EVIDENCE, stronger than the correlation
    # coefficient's drift.  In REVERSAL contexts it REPLACES the
    # +/-0.5 nudge (+1.5 of the block when the event backs the
    # trade, 0 when it fights it — the nudge's noise is dropped
    # either way).  In trend contexts it augments (+0.75 aligned).
    if ctx.smt_direction:
        aligned_smt = ctx.smt_direction == ctx.direction
        if ctx.smt_context == "reversal":
            bonus = 0.0
            smt_pts = 1.5 if aligned_smt else 0.0
            res.flags.append("smt_replaces_nudge")
        else:
            smt_pts = 0.75 if aligned_smt else 0.0
        from ..finite import clamp_finite
        res.points = clamp_finite(
            max_points * base01 + bonus + smt_pts, 0.0, max_points, 0.0)
        res.subs["smt_pts"] = smt_pts
        res.subs["smt_direction"] = int(ctx.smt_direction)
        return res
    pts = max_points * base01 + bonus
    from ..finite import clamp_finite
    res.points = clamp_finite(pts, 0.0, max_points, 0.0)
    return res


# ------------------------------------------------------------- registry

#: Component registry (program directive: plug-in, not surgery).
#: name -> evaluator(ctx, max_points) -> ComponentResult.
COMPONENTS: dict[str, Callable] = {
    "structure": _structure,
    "efficiency": _efficiency,
    "pullback": _pullback,
    "location": _location,
    "session": _session,
    "macro": _macro,
}


def register_component(name: str, evaluator: Callable,
                       weight: float) -> None:
    """Register (or replace) a score component + its weight.
    P3's extension point.  A corrupt registration (non-string
    name, non-callable, NaN/inf/negative weight) is refused
    loudly — it would poison every later score's total."""
    if not isinstance(name, str) or not name \
            or not callable(evaluator):
        raise ValueError("invalid component registration")
    w = _finite_pos(weight)
    if isinstance(weight, bool) or (w is None and weight != 0):
        raise ValueError("invalid component weight")
    COMPONENTS[name] = evaluator
    DEFAULT_WEIGHTS[name] = w or 0.0


def _clean_weights(weights) -> dict:
    """Component weights actually used: a finite non-negative
    override wins; a corrupt override (NaN/inf/negative/str)
    falls back to the registered default — never a NaN total,
    never negative points.  Unknown names are ignored."""
    out = {}
    for name in COMPONENTS:
        default = _finite_pos(DEFAULT_WEIGHTS.get(name)) or 0.0
        if isinstance(weights, dict) and name in weights:
            v = weights[name]
            if v == 0 and not isinstance(v, bool):
                out[name] = 0.0
            else:
                out[name] = _finite_pos(v)
                if out[name] is None:
                    out[name] = default
        else:
            out[name] = default
    return out


def _run_component(name: str, fn: Callable, ctx: ScoreContext,
                   max_points: float) -> ComponentResult:
    """One component, contained: a raising evaluator or a
    degenerate result (NaN/inf/negative/over-max points) reads
    as zero points with a flag — the score stays a finite
    0..sum(weights) measurement, never a crash or a poisoned
    total journaled as fact."""
    from ..finite import clamp_finite
    try:
        r = fn(ctx, max_points)
    except Exception:  # noqa: BLE001 — corrupt input is absent
        return ComponentResult(name, 0.0, max_points,
                               flags=["component_error"])
    if not isinstance(r, ComponentResult):
        return ComponentResult(name, 0.0, max_points,
                               flags=["component_error"])
    r.name = name
    r.max_points = max_points
    r.points = clamp_finite(r.points, 0.0, max_points, 0.0)
    if not isinstance(r.subs, dict):
        r.subs = {}
    if not isinstance(r.flags, list):
        r.flags = [str(r.flags)]
    return r


def score_asymmetry(ctx: ScoreContext, *,
                    weights: dict | None = None,
                    allow_flip: bool = True) -> AsymmetryScore:
    """Score one candidate direction.  The flip rule lives here:
    if the structure component reports a break through the last
    defended pivot — a close through it by >= 0.1 ATR on a
    body-dominated bar, the detector's own break criteria (survey
    4.4) — the WHOLE score is recomputed for the opposite
    direction and returned with ``flipped=True`` (a flipped score
    can never fund the original direction).

    ``allow_flip=False`` is the AT-ZONE evaluation (the caller —
    the arrival decision flow — decides when it applies): the
    approach into a zone characteristically closes through minor
    trigger-frame pivots ON THE WAY IN, which is arrival, not a
    thesis flip; the zone's far edge is the invalidation that
    governs there (§5 probe-death rule).  The score then prices
    the trade's OWN direction with the structure block zeroed
    against it (flag ``structure_flip_against``) — the flip
    evidence still costs the trade its entire structure share."""
    ctx = _normalized_ctx(ctx)
    w = _clean_weights(weights)
    if ctx.direction == 0:
        # No side, no score: direction 0/2/NaN used to score as
        # a full short read.
        components = {
            name: ComponentResult(name, 0.0, w[name],
                                  flags=["invalid_direction"])
            for name in COMPONENTS}
        return AsymmetryScore(total=0.0, direction=0,
                              flipped=False, components=components,
                              weights=w)
    struct = _run_component("structure", COMPONENTS["structure"],
                            ctx, w.get("structure", 30.0))

    def _flip_evidence(opposite_total: float | None) -> dict | None:
        # Step 16: the first-pass structure result carries the
        # flip's evidence (pivot + breach); keep it on whichever
        # score leaves this function — the old code discarded it
        # on the flip branch, leaving consumers a bare verdict.
        if "structure_flip" not in struct.flags:
            return None
        from ..finite import finite_or
        return {"direction": int(ctx.direction),
                "pivot": finite_or(struct.subs.get("pivot"), 0.0),
                "breach_atr": finite_or(
                    struct.subs.get("breach_atr"), 0.0),
                "opposite_total": (
                    None if opposite_total is None
                    else finite_or(opposite_total, 0.0))}

    if "structure_flip" in struct.flags and not allow_flip:
        struct.points = 0.0
        struct.flags.append("structure_flip_against")
        components = {"structure": struct}
        total = 0.0
        for name, fn in COMPONENTS.items():
            if name == "structure":
                continue
            r = _run_component(name, fn, ctx, w.get(name, 0.0))
            components[name] = r
            total += r.points
        return AsymmetryScore(total=float(total),
                              direction=ctx.direction,
                              flipped=False, components=components,
                              weights=w,
                              flip_evidence=_flip_evidence(None))
    if "structure_flip" in struct.flags and not getattr(
            ctx, "_flip_guard", False):
        flipped_ctx = ScoreContext(
            direction=-ctx.direction, frame=ctx.frame, atr=ctx.atr,
            price=ctx.price, style=ctx.style, zone=ctx.zone,
            opposing_zone=ctx.opposing_zone,
            range_frame=ctx.range_frame, verdict=ctx.verdict,
            dxy_corr=ctx.dxy_corr, session_info=ctx.session_info,
            smt_direction=ctx.smt_direction,
            smt_context=ctx.smt_context,
            adr_consumed_pct=ctx.adr_consumed_pct,
            adr_applies=ctx.adr_applies,
            day_levels=ctx.day_levels)
        flipped_ctx._flip_guard = True  # type: ignore[attr-defined]
        out = score_asymmetry(flipped_ctx, weights=weights)
        out.flipped = True
        out.flip_evidence = _flip_evidence(out.total)
        return out
    components = {"structure": struct}
    total = struct.points
    for name, fn in COMPONENTS.items():
        if name == "structure":
            continue
        r = _run_component(name, fn, ctx, w.get(name, 0.0))
        components[name] = r
        total += r.points
    return AsymmetryScore(total=float(total), direction=ctx.direction,
                          flipped=False, components=components,
                          weights=w)
