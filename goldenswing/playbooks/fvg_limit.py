"""FVGLimitPlaybook — limit-at-touch FVG entry (paper-live sleeve).

STATUS (2026-12-11, A/B gs-fvg-ab-verify): DOES NOT REPRODUCE on
MT5 XAUUSDm — negative on both timeframes (H2 -0.011 M15,
-0.148 H1).  The OANDA validation below does not transfer to
this feed; do NOT cite this playbook as live evidence on MT5.
Kept registered (deletion is only for unwanted capability) —
the A/B's FVG shape lives in fvg_edge_m15.

Validated: scripts/test_fvg_entry_ab.py on OANDA XAUUSD H1 2024-10->2026-10,
all zones both directions (exactly as tested):

  limit-at-touch, fill requires >=0.10 ATR edge penetration: +32.0R, PF 1.07
  limit-at-touch, fill requires >=0.05 ATR edge penetration: +106.1R, PF 1.21
  confirmation entry (wait for rejection):                    -71.4R, PF 0.82

Rules — EXACTLY as tested (the iron rule: no mixing):
  - FVGTracker feeds closed bars; each zone is traded at most ONCE
    (first touch). No repainting, strictly causal.
  - Entry: resting limit at the NEAR edge (bullish: zone top; bearish:
    zone bottom).
  - Fill realism: a touch bar fills ONLY if it penetrates the edge by at
    least MIN_FILL_PENETRATION_ATR x ATR. A graze that reverses is a miss,
    not a fill. Fill price is the limit edge (price guarantee, not fill
    guarantee).
  - Stop: far extreme +/- 0.25 ATR (catastrophic backstop).
  - Invalidation: close through the zone -> exit immediately at close.
  - Target: 1.5R fixed. Trades unresolved after 48 bars are dropped,
    as in the validation script (no timeout exits were booked).
  - Risk: 1R per trade; results in R multiples.

OPEN (not part of this validation): the long-only + bull-EMA-stack gate
from the hybrid engine, and the long/short asymmetry measured elsewhere.
Adding any of that is a new experiment, not a refactor.

Live path note: the paper executor fills at next bar's open, not at the
limit edge — the loop convention (same as fvg_midline). The batch path
grades edge fills. The SIGNAL sets are identical between paths for
penetrating first touches; the one deliberate divergence is
graze-then-penetrate (batch: no trade; live: emits on the penetrating
touch, because the live path cannot know at the touch bar whether a
later bar will penetrate). The fill-price gap between edge and
next-open is measured by the live book, not assumed away.

Live causality note: the live path uses the causal fill check
(penetration + levels, bars at/before the touch bar only) — never the
batch forward walk, which needs future bars and always failed at the
live edge. A grazed first touch does NOT consume the zone on the live
path: the zone stays live until a penetrating touch (the batch path
keeps first-touch-only grading, as validated).

ROSTER Wave-1 (audit §4, prove/fvg/AB_RECORD.md): the fixed-1.5R
exit above stays the live control until the NEW ladder A/B adopts the
Nina ladder (``_simulate_ladder`` / ``LADDER_ADOPTED``).  HTF context
(``htf_context_score``: fresh zone + trendline + fib-0.5 + POC) rides
every candidate as a SCORED input, never a veto.  Fill-R on the live
(next-open) fill vs the edge is re-measured per trade
(``remeasure_fill_r``) and reported as a per-family metric.
"""
from __future__ import annotations

import math

import numpy as np

from ..backtest.harness import Outcome
from ..contextmap import HuntingGround
from ..golden.detector import GoldenSignal
from ..live.shared_mechanisms import (
    R_FLOOR,
    LadderDeclaration,
    declare_ladder,
    ladder_progress,
)
from ..v2_confluence.fvg import FVGTracker, FVGZone
from .base import Candidate, EngineContext, Playbook
from .common import SPREAD, confirmed_swings
from .signal_sanity import (
    bar_index,
    context_of,
    facts_match_signal,
    fin_pos,
    instrument_ok,
    signal_sane,
)
from .sweep_reversal import strict_band_ok

#: Validated instruments (XAUUSD H1).
VALIDATED_INSTRUMENTS = ("XAUUSD", "GC=F")

#: 14-bar mean true range, same formula as scripts/test_fvg_entry_ab.py.
ATR_N = 14
#: Catastrophic backstop buffer beyond the far zone extreme.
STOP_BUFFER_ATR = 0.25
#: Fill realism: conservative end of the validated 0.05-0.10 band.
MIN_FILL_PENETRATION_ATR = 0.10
#: Fixed target, in R.
TARGET_R = 1.5
#: Maximum hold after entry (trades still open here were dropped in
#: the validation script — mirrored exactly).
MAX_HOLD_BARS = 48

#: Base score is a documented placeholder, NOT a measured score — the
#: sleeve was validated by R totals, not by scoring.  OOS promotion must
#: calibrate it; until then it only ranks sleeve-vs-sleeve.
SLEEVE_BASE_SCORE = 60.0

#: Nina-ladder adoption flag (roster §4b).  False until the NEW A/B
#: (prove/fvg/AB_RECORD.md) shows the ladder beating the fixed-1.5R
#: control out-of-sample; the validated winner is never edited in
#: place.  While False, candidates() and the live path keep the
#: fixed-1.5R exit exactly as validated.
LADDER_ADOPTED = False


_EXACT_NUMBERS = (int, float, np.float16, np.float32, np.float64,
                  np.int8, np.int16, np.int32, np.int64,
                  np.uint8, np.uint16, np.uint32, np.uint64)
_EXACT_INTS = (int, np.int8, np.int16, np.int32, np.int64,
               np.uint8, np.uint16, np.uint32, np.uint64)


def _strict_price(x) -> float | None:
    """Finite positive price; bool/string/NaN/inf are not prices.
    Exact scalars only (round10): a lying float subclass
    fabricated the level its stored value denied."""
    if type(x) not in _EXACT_NUMBERS:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if math.isfinite(v) and 0 < v <= 10 ** 7 else None


def _strict_nonneg(x) -> float | None:
    if type(x) not in _EXACT_NUMBERS:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError, OverflowError):
        return None
    return v if math.isfinite(v) and 0 <= v <= 10 ** 7 else None


def _bar_sound(o, h, l, c, k: int) -> bool:
    """Geometrically possible bar; a corrupt bar in the walk
    voids the outcome (unknown is not a fill, not a hold)."""
    try:
        vals = [_strict_price(o[k]), _strict_price(h[k]),
                _strict_price(l[k]), _strict_price(c[k])]
    except (TypeError, ValueError, IndexError, OverflowError):
        return False
    if None in vals:
        return False
    oo, hh, ll, cc = vals
    return all(math.isfinite(v) and v > 0 for v in vals) \
        and hh >= max(oo, cc) and ll <= min(oo, cc)


def _atr(high: np.ndarray, low: np.ndarray, close: np.ndarray,
         i: int) -> float:
    """Wilder ATR(14) at closed bar ``i`` (0.0 when ``i < 13``).

    Canonical: ``goldenswing.live.atr.atr_at``.  Called only when a
    signal fires (per event, not per bar), so the O(i) scalar is fine.
    """
    from ..live.atr import atr_at as _atr_canonical
    return _atr_canonical(high, low, close, i, ATR_N)


def _first_touch_events(high: np.ndarray, low: np.ndarray) -> list:
    """Feed the tracker bar-by-bar, return (zone, touch_idx) for the
    FIRST touch of each zone — verbatim logic from the validated A/B
    script so the sleeve can never drift from it."""
    n = len(high)
    tracker = FVGTracker(max_age_bars=100)
    events = []
    seen = set()  # one zone per formed bar -> formed_idx is unique
    for i in range(n):
        tracker.on_bar(float(high[i]), float(low[i]), i)
        for z in tracker.active():
            if i <= z.formed_idx:
                continue
            if z.formed_idx in seen:
                continue
            if z.direction == 1:
                touched = low[i] <= z.top and high[i] >= z.bottom
            else:
                touched = high[i] >= z.bottom and low[i] <= z.top
            if touched:
                seen.add(z.formed_idx)
                events.append((z, i))
    return events


def _fill(zone: FVGZone, touch_idx: int,
         h: np.ndarray, l: np.ndarray, c: np.ndarray
         ) -> tuple | None:
    """Causal fill check at the touch bar: penetration + levels.

    Uses ONLY bars at/before ``touch_idx`` (ATR window ends at the
    touch bar), so it is valid at the live edge where no future bars
    exist. Returns (entry, stop, target, risk) or None when the touch
    bar fails the penetration requirement (graze) or risk is invalid.
    """
    a = _atr(h, l, c, touch_idx)
    if a <= 0:
        return None
    buf = STOP_BUFFER_ATR * a
    min_pen = MIN_FILL_PENETRATION_ATR * a
    d = zone.direction
    edge = zone.top if d == 1 else zone.bottom      # near edge
    extreme = zone.bottom if d == 1 else zone.top   # far edge

    # --- fill realism: penetration, not a graze ---
    if d == 1:
        if not l[touch_idx] <= edge - min_pen:
            return None
    else:
        if not h[touch_idx] >= edge + min_pen:
            return None
    entry = edge

    stop = extreme - d * buf
    risk = (entry - stop) * d
    if risk <= 0:
        return None
    target = entry + TARGET_R * risk * d
    return entry, stop, target, risk


def _simulate(zone: FVGZone, touch_idx: int,
              o: np.ndarray, h: np.ndarray, l: np.ndarray,
              c: np.ndarray) -> tuple | None:
    """The validated trade machine.  Returns
    (entry, stop, target, r_multiple, exit_index, exit_reason) or None
    when the touch bar fails the penetration requirement (missed fill)
    or the trade is unresolved after MAX_HOLD_BARS (dropped, as in the
    validation script).

    Batch-only: the forward walk grades the trade with future bars,
    so this must NOT run at the live edge — the live path uses
    :func:`_fill` (causal) instead. The fill portion is shared so the
    two paths can never drift apart.
    """
    n = len(c)
    if getattr(zone, "direction", None) not in (1, -1) \
            or isinstance(getattr(zone, "direction", None), bool):
        return None
    fill = _fill(zone, touch_idx, h, l, c)
    if fill is None:
        return None
    entry, stop, target, risk = fill
    d = zone.direction

    # --- walk forward, time-ordered (backtest lane parity):
    # intrabar stop/target first (stop wins ties, gap fills at
    # open), invalidation close is bar-end knowledge; spread
    # charged once — live parity, as common.simulate_exit.
    cost_r = SPREAD / risk
    r, exit_idx, reason = None, None, None
    for k in range(touch_idx + 1, min(touch_idx + MAX_HOLD_BARS + 1, n)):
        if not _bar_sound(o, h, l, c, k) \
                or not 0.5 * entry <= float(o[k]) <= 2.0 * entry:
            return None  # corrupt/foreign bar: unmeasured
        if d == 1:
            if l[k] <= stop:
                fill = min(float(o[k]), stop)
                r, exit_idx, reason = (fill - entry) / risk, k, "stop"
                break
            if h[k] >= target:
                fill = max(float(o[k]), target)
                r, exit_idx, reason = (fill - entry) / risk, k, "target"
                break
            if c[k] < zone.bottom:
                r, exit_idx, reason = (c[k] - entry) / risk, k, "invalidation"
                break
        else:
            if h[k] >= stop:
                fill = max(float(o[k]), stop)
                r, exit_idx, reason = (entry - fill) / risk, k, "stop"
                break
            if l[k] <= target:
                fill = min(float(o[k]), target)
                r, exit_idx, reason = (entry - fill) / risk, k, "target"
                break
            if c[k] > zone.top:
                r, exit_idx, reason = (entry - c[k]) / risk, k, "invalidation"
                break
    if r is not None:
        r -= cost_r
    if r is None:
        return None  # unresolved after 48 bars: dropped, as validated
    return entry, stop, target, r, exit_idx, reason


# ------------------------------------------- roster §4b: Nina ladder (NEW
# experiment — the validated _simulate above is the control and never
# moves; the ladder is adopted only if the A/B in prove/fvg shows it
# beating the fixed-1.5R control out-of-sample)
def _pools_ahead(h: np.ndarray, l: np.ndarray, up_to: int,
                 direction: int, entry: float) -> list:
    """Opposing pools ahead of ``entry``: confirmed swing extremes
    (fractal n=3) confirmed by bar ``up_to`` — causal, bars <= up_to
    only.  The first pool is the TP1 candidate, the next is TP2."""
    highs, lows = confirmed_swings(h, l, up_to, n=3)
    if direction == 1:
        pools = [p for _, p in highs if p > entry]
    else:
        pools = [p for _, p in lows if p < entry]
    return sorted(pools, key=lambda p: (p - entry) * direction)


def declare_floor_ladder(*, entry: float, stop: float, direction: int,
                         pools=(), spread: float = SPREAD):
    """The S1 Nina ladder (``live.shared_mechanisms.declare_ladder``),
    floor-aware: TP1 is the first pool clearing the 1.50R floor
    NET of ``spread``; when no pool clears it, TP1 is the net
    floor rung itself (entry +/- (1.50R + spread) — the validated
    fixed target plus the cost of crossing, never a sub-floor
    pool and never a gross-1.50R rung that nets below the floor
    the moment any spread is paid).  TP2 is the next structure
    >= TP1 + 1R step, else the next R rung; TP3 is the open
    runner.  Fractions are the desk's standing 50/25/25.

    Strict (geo4): corrupt entry/stop/direction/spread declares
    NO ladder.  Pools are candidate structure, not declared
    targets: a pool that is not a finite positive price ahead
    of entry is absent structure (an inf pool used to become
    TP1 itself; a string pool was coerced into a level nobody
    measured) — the net floor rung is declared instead.

    The 1.50R floor is the conservative fallback from hot scalp,
    NOT a Nina number — no record settles one for this setup.
    """
    empty = LadderDeclaration(None, None, None, [])
    entry_v, stop_v = _strict_price(entry), _strict_price(stop)
    spread_v = _strict_nonneg(spread)
    if entry_v is None or stop_v is None or spread_v is None \
            or spread_v > entry_v * 0.01 \
            or type(direction) not in _EXACT_INTS \
            or int(direction) not in (1, -1):
        return empty
    d = int(direction)
    risk = (entry_v - stop_v) * d
    if not math.isfinite(risk) \
            or risk < abs(entry_v) * 1e-5:
        return empty
    if pools is None:
        pools = ()
    if not isinstance(pools, (list, tuple)):
        return empty
    ahead = []
    for pool in pools:
        v = _strict_price(pool)
        if v is None or (v - entry_v) * d <= 0:
            continue  # corrupt/behind pool: absent structure
        ahead.append(v)
    ahead = sorted(set(ahead), key=lambda p_: (p_ - entry_v) * d)
    floor_px = entry_v + d * (R_FLOOR * risk + spread_v)
    at_floor = [p_ for p_ in ahead
                if ((p_ - entry_v) * d - spread_v) / risk >= R_FLOOR]
    targets = at_floor if at_floor else [floor_px]
    lad = declare_ladder(entry=entry_v, stop=stop_v, direction=d,
                         targets=targets)
    if lad.tp1 is None:
        # Exactly-at-floor geometry can miss the shared
        # declaration's >= test by float dust; nudge the
        # declared rung by 1e-9R rather than declaring nothing.
        lad = declare_ladder(
            entry=entry_v, stop=stop_v, direction=d,
            targets=[targets[0] + d * risk * 1e-9])
    return lad

def _simulate_ladder(zone: FVGZone, touch_idx: int,
                     o: np.ndarray, h: np.ndarray, l: np.ndarray,
                     c: np.ndarray, pools=None) -> tuple | None:
    """The ladder exit machine on the VALIDATED fill model.

    Entry/stop/risk come from :func:`_fill` (byte-identical fill:
    0.10 ATR penetration, first-touch, edge price); stop and the
    48-bar hold are the control's rules.  Within a bar, time
    order: intrabar stop first (stop wins a same-bar
    stop+target), then intrabar TP legs (a gap through a leg
    fills at the open, never at the planned price the market
    jumped over), then the invalidation CLOSE — bar-end
    knowledge that never pre-empts an intrabar bank.  A corrupt
    bar in the walk voids the outcome.  Banked fractions plus
    the remaining fraction sum to 1 on every exit; at the hold,
    banked legs keep their R and the remaining fraction is
    dropped unbooked, mirroring the control's unresolved rule
    (``dropped_fraction`` in metrics names it).  ``pools``
    overrides the confirmed-swing pool list (tests / callers
    with their own structure read); None builds it causally
    from bars <= ``touch_idx``.

    Returns ``(entry, stop, r_net, exit_idx, reason, metrics)``
    or None when the touch fails the fill model, the ladder
    cannot be declared, a walk bar is corrupt, or nothing
    banked and the hold expired.  ``metrics`` carries MFE/MAE
    in R, target reach rates and the banked legs.
    """
    try:
        n = len(c)
        if not (len(o) == len(h) == len(l) == n):
            return None
    except TypeError:
        return None
    if isinstance(touch_idx, (bool, np.bool_)) \
            or not isinstance(touch_idx, (int, np.integer)) \
            or not 0 <= int(touch_idx) < n:
        return None
    touch_idx = int(touch_idx)
    fill = _fill(zone, touch_idx, h, l, c)
    if fill is None:
        return None
    entry, stop, _target, risk = fill
    d = zone.direction
    if d not in (1, -1) or _strict_price(zone.top) is None \
            or _strict_price(zone.bottom) is None \
            or not zone.top > zone.bottom:
        return None
    if pools is None:
        pools = _pools_ahead(h, l, touch_idx, d, entry)
    ladder = declare_floor_ladder(entry=entry, stop=stop, direction=d,
                                  pools=pools)
    legs = [leg for leg in (ladder.legs or [])
            if isinstance(leg, dict)]
    fracs = [_strict_nonneg(leg.get("fraction")) for leg in legs]
    prices = [_strict_price(leg.get("price")) for leg in legs]
    roles = [leg.get("role") for leg in legs]
    if ladder.tp1 is None or len(legs) != 3 \
            or roles != ["tp1", "tp2", "runner"] \
            or any(f is None or not 0 < f <= 1 for f in fracs) \
            or sum(fracs) > 1.0 + 1e-9 \
            or any(p is None or (p - entry) * d <= 0 for p in prices) \
            or not ((prices[1] - prices[0]) * d > 0
                    and (prices[2] - prices[1]) * d > 0):
        return None  # undeclared/corrupt ladder: nothing to walk
    banked: dict[str, float] = {}
    banked_roles: list[str] = []
    banked_frac = 0.0
    mfe, mae = 0.0, 0.0
    r_net = exit_idx = reason = None
    last = min(touch_idx + MAX_HOLD_BARS, n - 1)
    for k in range(touch_idx + 1, last + 1):
        if not _bar_sound(o, h, l, c, k) \
                or not 0.5 * entry <= float(o[k]) <= 2.0 * entry:
            return None  # corrupt/foreign bar: unmeasured
        mfe = max(mfe, (h[k] - entry) * d / risk)
        mae = min(mae, (l[k] - entry) * d / risk)
        banked_r = sum(banked.values())
        remaining = 1.0 - banked_frac
        # 1. intrabar stop (gap through fills at the open)
        if d == 1 and l[k] <= stop:
            fill_px = min(float(o[k]), stop)
            r_net, exit_idx, reason = (
                banked_r + remaining * (fill_px - entry) / risk,
                k, "stop")
            break
        if d == -1 and h[k] >= stop:
            fill_px = max(float(o[k]), stop)
            r_net, exit_idx, reason = (
                banked_r + remaining * (entry - fill_px) / risk,
                k, "stop")
            break
        # 2. intrabar TP legs, in ladder order; a gap through a
        #    leg fills at the open (the price actually traded).
        price = h[k] if d == 1 else l[k]
        prog = ladder_progress(ladder=ladder, direction=d, price=price,
                               banked=banked_roles, thesis_holds=True)
        for role, leg_price, frac in prog["bank"]:
            if role in banked:
                continue
            fill_px = (max(float(o[k]), leg_price) if d == 1
                       else min(float(o[k]), leg_price))
            banked[role] = frac * d * (fill_px - entry) / risk
            banked_roles.append(role)
            banked_frac += frac
        if banked_frac > 1.0 + 1e-9:
            return None  # fractions must sum to at most the position
        # 3. invalidation close (bar-end) exits what remains
        remaining = 1.0 - banked_frac
        if d == 1 and c[k] < zone.bottom:
            r_net, exit_idx, reason = (
                sum(banked.values())
                + remaining * (c[k] - entry) / risk,
                k, "invalidation")
            break
        if d == -1 and c[k] > zone.top:
            r_net, exit_idx, reason = (
                sum(banked.values())
                + remaining * (entry - c[k]) / risk,
                k, "invalidation")
            break
    if r_net is None:
        # Hold expiry: banked legs keep their R, the remaining
        # fraction is dropped (never booked) — the control's
        # unresolved rule, with the dropped share named.
        if not banked:
            return None
        r_net, exit_idx, reason = sum(banked.values()), last, "hold"
    r_net -= SPREAD / risk  # spread charged once, live parity
    if not math.isfinite(r_net):
        return None
    metrics = {
        "mfe_r": mfe, "mae_r": mae,
        "tp1_reached": "tp1" in banked,
        "tp2_reached": "tp2" in banked,
        "legs_banked": list(banked_roles),
        "banked_fraction": banked_frac,
        "dropped_fraction": (1.0 - banked_frac
                             if reason == "hold" else 0.0),
        "tp1_price": ladder.tp1, "tp2_price": ladder.tp2,
        "runner_price": ladder.runner,
        "tp1_r": legs[0]["r_multiple"],
        "tp2_r": legs[1]["r_multiple"],
    }
    return entry, stop, r_net, exit_idx, reason, metrics


# ------------------------------------------- roster §4c: HTF context
# (scored input, NOT a veto — measure first, gate later)
def htf_context_score(*, zone: FVGZone, touch_idx: int,
                      o: np.ndarray, h: np.ndarray, l: np.ndarray,
                      c: np.ndarray, volume=None) -> dict:
    """Paul-confluence HTF context as a scored input (0..4), never a
    veto: the caller records the score and trades the setup anyway —
    gating comes only after the score-vs-R measurement separates.

    Components, all causal (bars <= ``touch_idx``):

    - ``fresh_zone``: the zone formed within 24 bars of the touch
      (the CHOCH fresh scale — a conservative choice, named as such).
    - ``trendline``: the zone's near edge sits within 0.25 ATR of
      the two-point line through the last two confirmed swing lows
      (long) / highs (short), extended to the touch bar.
    - ``fib_0.5``: the near edge sits within 0.25 ATR of the 0.5
      retracement of the last confirmed swing leg (high<->low).
    - ``poc``: the near edge sits within 0.25 ATR of the volume POC
      (max-volume close bin over the last 100 bars).  0 when no
      volume series is supplied — unknown reads 0, never 1.

    The 0.25-ATR tolerance is the repo's stop-buffer scale, taken as
    the conservative choice; no record settles a tighter one.
    """
    a = _atr(h, l, c, touch_idx)
    tol = 0.25 * a if a > 0 else 0.0
    d = zone.direction
    edge = zone.top if d == 1 else zone.bottom
    comps = {"fresh_zone": 0, "trendline": 0, "fib_0.5": 0, "poc": 0}
    comps["fresh_zone"] = 1 if (touch_idx - zone.formed_idx) <= 24 else 0
    highs, lows = confirmed_swings(h, l, touch_idx, n=3)
    if d == 1 and len(lows) >= 2:
        (i1, p1), (i2, p2) = lows[-2], lows[-1]
        if i2 > i1:
            line = p2 + (p2 - p1) / (i2 - i1) * (touch_idx - i2)
            comps["trendline"] = 1 if abs(edge - line) <= tol else 0
    if d == -1 and len(highs) >= 2:
        (i1, p1), (i2, p2) = highs[-2], highs[-1]
        if i2 > i1:
            line = p2 + (p2 - p1) / (i2 - i1) * (touch_idx - i2)
            comps["trendline"] = 1 if abs(edge - line) <= tol else 0
    if highs and lows:
        (_ih, ph), (_il, pl) = highs[-1], lows[-1]
        fib_half = (ph + pl) / 2.0
        comps["fib_0.5"] = 1 if abs(edge - fib_half) <= tol else 0
    if volume is not None and a > 0:
        v = np.asarray(volume, dtype=float)
        lo = max(0, touch_idx - 99)
        closes = c[lo:touch_idx + 1]
        vols = v[lo:touch_idx + 1]
        if len(closes) >= 10 and np.isfinite(vols).all() \
                and vols.sum() > 0:
            edges = np.linspace(l[lo:touch_idx + 1].min(),
                                h[lo:touch_idx + 1].max(), 21)
            idx = np.clip(np.digitize(closes, edges) - 1, 0, 19)
            sums = np.bincount(idx, weights=vols, minlength=20)
            poc = (edges[int(np.argmax(sums))]
                   + edges[int(np.argmax(sums)) + 1]) / 2.0
            comps["poc"] = 1 if abs(edge - poc) <= tol else 0
    return {"score": sum(comps.values()), "components": comps}


# ------------------------------------------- roster §4d: fill-R
# re-measurement (per-family metric: fill-R vs edge-R)
def remeasure_fill_r(*, edge_entry: float, live_fill: float,
                     stop: float, direction: int, target: float
                     ) -> dict:
    """R on the actual live fill vs the edge fill, for one target.

    ``edge_entry`` is the limit edge the batch grades; ``live_fill``
    is the price the trade actually happens at (next bar's open on
    the live path — the paper executor fills there, not at the
    edge).  Both R's are measured on their own risk distance
    (fill-to-stop), so a worse fill shrinks the reward AND widens
    the risk.  Pure measurement — the caller journals it; the
    A/B record (prove/fvg) carries the family aggregates.
    """
    d = int(direction)
    edge_risk = (edge_entry - stop) * d
    fill_risk = (live_fill - stop) * d
    edge_r = ((target - edge_entry) * d / edge_risk
              if edge_risk > 0 else 0.0)
    fill_r = ((target - live_fill) * d / fill_risk
              if fill_risk > 0 else 0.0)
    return {"edge_r": float(edge_r), "fill_r": float(fill_r),
            "delta_r": float(fill_r - edge_r),
            "below_floor": bool(fill_r < R_FLOOR)}


def _arrays(df):
    return (
        df["open"].to_numpy(dtype=float),
        df["high"].to_numpy(dtype=float),
        df["low"].to_numpy(dtype=float),
        df["close"].to_numpy(dtype=float),
    )


class FVGLimitPlaybook(Playbook):
    name = "fvg_limit"
    description = (
        "Limit at the FVG near edge on first touch (validated A/B winner), "
        "0.10 ATR penetration fill model, 0.25 ATR stop, 1.5R target"
    )
    live = True   # paper-live capable; wiring into the loop's exec_set is
                  # the owner's decision
    live_threshold = 0.0  # every fill is graded
    context_description = (
        "XAUUSD H1, any session. The experiment measured no regime, HTF, or "
        "session restriction — the playbook declares no hunting ground of "
        "its own: it trades every first FVG touch that meets the fill "
        "model, exactly as validated."
    )
    session_scope = "any"
    hunting_ground = HuntingGround()

    # ------------------------------------------------------- batch path
    def candidates(self, ctx: EngineContext) -> list[Candidate]:
        o, h, l, c = _arrays(ctx.df)
        volume = (ctx.df["volume"].to_numpy(dtype=float)
                  if "volume" in ctx.df else None)
        out: list[Candidate] = []
        for zone, touch_idx in _first_touch_events(h, l):
            # HTF context is a SCORED input (roster §4c), never a veto:
            # recorded on every candidate, gating comes only after the
            # score-vs-R measurement separates.
            htf = htf_context_score(zone=zone, touch_idx=touch_idx,
                                    o=o, h=h, l=l, c=c, volume=volume)
            d = zone.direction
            if LADDER_ADOPTED:
                lad = _simulate_ladder(zone, touch_idx, o, h, l, c)
                if lad is None:
                    continue
                entry, stop, r, exit_idx, reason, metrics = lad
                targets = [metrics["tp1_price"], metrics["tp2_price"],
                           metrics["runner_price"]]
                exit_note = (
                    f"ladder TP1 {targets[0]:.1f} / TP2 "
                    f"{targets[1]:.1f} / runner {targets[2]:.1f}")
            else:
                sim = _simulate(zone, touch_idx, o, h, l, c)
                if sim is None:
                    continue
                entry, stop, target, r, exit_idx, reason = sim
                targets = [target]
                metrics = None
                exit_note = f"target {target:.1f} ({TARGET_R}R)"
            sig = GoldenSignal(
                index=touch_idx,
                timestamp=ctx.df.index[touch_idx],
                direction=d,
                score=SLEEVE_BASE_SCORE,
                kind=self.name,
                factors=["fvg_first_touch"],
                entry_zone=(entry, entry),
                entry_ref=entry,
                invalidation=stop,
                targets=targets,
                atr=_atr(h, l, c, touch_idx),
            )
            _risk = (entry - stop) * d
            outcome = Outcome(
                signal=sig, entry_index=touch_idx, exit_index=exit_idx,
                exit_reason=reason, r_net=r,
                hold_bars=exit_idx - touch_idx,
                # Both sims charge SPREAD/risk once (ladder
                # hold-dropped share included).
                r_gross=r + SPREAD / _risk, r_risk_usd=float(_risk),
                precharged_spread_usd=float(SPREAD),
            )
            side = "long" if d == 1 else "short"
            thesis = (
                f"fvg_limit {side} (touch bar {touch_idx}): limit at near "
                f"edge {entry:.1f} of zone {zone.bottom:.1f}-{zone.top:.1f} "
                f"(formed bar {zone.formed_idx}), fill required "
                f">={MIN_FILL_PENETRATION_ATR:.2f} ATR penetration, stop "
                f"{stop:.1f}, {exit_note}, HTF context "
                f"{htf['score']}/4 {htf['components']}"
            )
            context = {
                "touch_index": touch_idx,
                "edge": entry, "stop": stop,
                "zone_top": zone.top, "zone_bottom": zone.bottom,
                "zone_formed_idx": zone.formed_idx,
                "direction": d,
                "htf_context": htf,
            }
            if metrics is not None:
                context["ladder_metrics"] = {
                    k: v for k, v in metrics.items()}
            out.append(Candidate(
                playbook=self.name, outcome=outcome,
                base_score=SLEEVE_BASE_SCORE, thesis=thesis,
                context=context))
        return out

    def check_live_signal(self, signal, ctx: EngineContext,
                          context: dict | None = None) -> tuple[bool, str]:
        ok, reason = instrument_ok(
            ctx, VALIDATED_INSTRUMENTS, "XAUUSD H1")
        if not ok:
            return False, reason
        ok, reason = signal_sane(signal, ctx)
        if not ok:
            return False, reason
        ok, reason = strict_band_ok(signal, ctx)
        if not ok:
            return False, reason
        c = context_of(signal, context)
        need = ("touch_index", "edge", "stop", "direction")
        missing = [k for k in need if k not in c]
        if missing:
            return False, f"missing setup facts: {missing}"
        ok, reason = facts_match_signal(signal, c)
        if not ok:
            return False, reason
        touch = bar_index(c["touch_index"])
        edge, stop = fin_pos(c["edge"]), fin_pos(c["stop"])
        if touch is None or edge is None or stop is None:
            return False, "degenerate setup facts"
        if touch != signal.index:
            return False, "touch bar != signal bar"
        if (edge - stop) * signal.direction <= 0:
            return False, "stop on the wrong side of the edge"
        if "zone_top" in c or "zone_bottom" in c:
            top = fin_pos(c.get("zone_top"))
            bottom = fin_pos(c.get("zone_bottom"))
            if top is None or bottom is None or top < bottom:
                return False, "zone bounds degenerate"
        if "zone_formed_idx" in c:
            formed = bar_index(c["zone_formed_idx"])
            if formed is None or formed >= touch:
                return False, "zone formed at/after the touch"
        return True, ""

    # ------------------------------------------------------- live path
    def __init__(self) -> None:
        # Resting-limit working state: the tracker holds zone lifecycle,
        # the consumed set guarantees one trade per zone (first touch
        # only, as validated).
        self._tracker = FVGTracker(max_age_bars=100)
        self._consumed: set[int] = set()  # zone.formed_idx, traded
        self._processed = -1              # last bar run through the machine

    def _process_bar(self, o, h, l, c, t, collect,
                     timestamp=None) -> list:
        """One bar of the resting-limit machine.

        Bars <= t are always fed to the tracker (state advances); a
        fill is emitted only for bar t itself (``collect``), mirroring
        the fvg_midline pattern so the loop trades the latest close.
        """
        out = []
        self._tracker.on_bar(float(h[t]), float(l[t]), t)
        for z in self._tracker.active():
            if t <= z.formed_idx or z.formed_idx in self._consumed:
                continue
            if z.direction == 1:
                touched = l[t] <= z.top and h[t] >= z.bottom
            else:
                touched = h[t] >= z.bottom and l[t] <= z.top
            if not touched:
                continue
            # Causal fill check: only bars at/before t. A graze
            # (touch without penetration) does NOT consume the zone —
            # it stays live for a later penetrating touch. Consuming on
            # a failed sim was the live-edge bug: at the live edge the
            # old forward-walk sim always failed, so every zone died
            # on first touch without ever emitting.
            fill = _fill(z, t, h, l, c)
            if fill is None:
                continue  # graze: zone stays unconsumed, re-emittable
            self._consumed.add(z.formed_idx)
            if not collect:
                continue
            entry, stop, target, _risk = fill
            d = z.direction
            # HTF context rides the live signal as a scored input
            # (roster §4c, never a veto; no volume series on the live
            # path, so the POC component reads 0 — unknown, not 1).
            htf = htf_context_score(zone=z, touch_idx=t, o=o, h=h,
                                    l=l, c=c, volume=None)
            if LADDER_ADOPTED:
                pools = _pools_ahead(h, l, t, d, entry)
                ladder = declare_floor_ladder(
                    entry=entry, stop=stop, direction=d, pools=pools)
                targets = [ladder.tp1, ladder.tp2, ladder.runner]
            else:
                targets = [target]
            sig = GoldenSignal(
                index=t, timestamp=timestamp, direction=d,
                score=SLEEVE_BASE_SCORE, kind=self.name,
                factors=["fvg_first_touch"],
                entry_zone=(entry, entry), entry_ref=entry,
                invalidation=stop, targets=targets,
                atr=_atr(h, l, c, t),
            )
            sig.live_context = {
                "touch_index": t, "edge": entry, "stop": stop,
                "zone_top": z.top, "zone_bottom": z.bottom,
                "zone_formed_idx": z.formed_idx, "direction": d,
                "htf_context": htf,
            }
            out.append(sig)
        return out

    def live_signal(self, states: list, t: int, df=None) -> list:
        """Incremental resting-limit check at closed bar ``t``.

        Returns the signal(s) whose limit filled on bar ``t`` — the same
        signal the batch path books the trade from.
        """
        if df is None or t < 0:
            return []
        o, h, l, c = _arrays(df)
        if t >= len(o):
            return []
        # Never rewind the cursor: after a rebase replay the fresh
        # loop re-calls live_signal for the tail bars, and an
        # unconditional `self._processed = t` used to move the cursor
        # BACKWARDS (e.g. 1999 -> 1997). The next forward call then
        # re-fed bar 1998 to the strict-order FVGTracker (last=1999)
        # and crashed every tick. Already-processed bars return [].
        if t <= self._processed:
            return []
        out: list = []
        for t2 in range(self._processed + 1, t + 1):
            out.extend(self._process_bar(
                o, h, l, c, t2, collect=(t2 == t),
                timestamp=df.index[t2]))
        self._processed = t
        return out

    def export_state(self) -> dict:
        return {"processed": self._processed,
                "consumed": sorted(self._consumed),
                "tracker": self._tracker.to_dict()}

    def import_state(self, state: dict) -> None:
        state = state if isinstance(state, dict) else {}
        proc = bar_index(state.get("processed"))
        self._processed = proc if proc is not None else -1
        # Exact bar indices only: junk consumed entries
        # ("x"/None/True/NaN) restored verbatim made
        # export_state raise sorting them, reading as {}
        # forever (round7 slice C).
        raw = state.get("consumed")
        consumed = {
            int(v) for v in raw
            if bar_index(v) is not None
            and int(v) <= self._processed} if isinstance(
                raw, (list, tuple, set)) else set()
        # Bounded + cursor-reachable (round11): future
        # consumed indices pre-killed zones not yet formed,
        # and the set grew without bound.  Zones expire in
        # 100 bars; keep the most recent 10000.
        self._consumed = set(sorted(consumed)[-10000:])
        tracker_state = state.get("tracker")
        # {} means RESET (fresh load, or rebase fast-forward in runner.py).
        # Must create a FRESH tracker, never keep the stale one: rebase
        # replays from idx=0, and a stale tracker with last_idx=1999
        # crashes on out-of-order bars. This was the previous bug.
        # A corrupt/forged tracker is absent, never a brick: a
        # tracker ahead of the cursor raised ValueError out of
        # every live_signal call (the base wrapper re-raises
        # ValueError), the cursor never advanced, dead-live.
        # The validated tracker shape is fixed (max_age 100,
        # keep 5); forged params and duplicate zones are
        # normalized/deduped, consumed/processed survive.
        self._tracker = FVGTracker(max_age_bars=100)
        if isinstance(tracker_state, dict):
            cleaned = dict(tracker_state)
            cleaned["max_age_bars"] = 100
            cleaned["keep_bars"] = 5
            zones = cleaned.get("zones")
            if isinstance(zones, (list, tuple)):
                seen, deduped = set(), []
                for z in zones:
                    if not isinstance(z, dict):
                        continue
                    key = (z.get("formed_idx"), z.get("direction"),
                           z.get("top"), z.get("bottom"))
                    try:
                        if key in seen:
                            continue
                        seen.add(key)
                    except TypeError:
                        continue
                    deduped.append(z)
                cleaned["zones"] = deduped[-1000:]
            try:
                tracker = FVGTracker.from_dict(cleaned)
            except Exception:  # noqa: BLE001 - corrupt = absent
                tracker = None
            if tracker is not None and \
                    tracker.last_idx <= self._processed:
                self._tracker = tracker


class FVGLimitH4Playbook(FVGLimitPlaybook):
    """H4-clock fvg_limit (weakest lane 2026-12-12).

    Multi-TF measurement on the real MT5 export, gate-passing:
    H1 -0.034R n=252, M15 -0.007R n=894, H4 +0.077R n=79,
    halves +0.006/+0.147 — the gap-touch mechanism earns only
    on the H4 clock (thin first half named).  Exact same
    detector/fill/exit pipeline on H4 bars.
    """

    name = "fvg_limit_h4"
    description = (
        "Limit at the H4 FVG near edge on first touch, "
        "0.10 ATR penetration fill model, 0.25 ATR stop, "
        "1.5R target (H4 clock earner, weakest lane)")
    context_description = (
        "XAUUSD H4, any session. Same first-touch limit "
        "pipeline as fvg_limit, measured earning only on H4.")

    def set_frames(self, m5_df=None, h1_df=None, h4_df=None,
                   d1_df=None, m15_df=None) -> None:
        """Earner contract (runner _run_earner threads real
        frames via set_frames).  Missing here, warmup raised
        AttributeError and the engine FAILED TO START on main
        6fce2bc (preflight lane catch, 2026-12-12).  Candidates
        read ctx.df (the H4 frame) only; frames stored for
        context parity with other earners."""
        def _own(f):
            return f.copy(deep=True) \
                if type(f).__name__ == "DataFrame" else f
        self._m5, self._h1, self._h4 = (
            _own(m5_df), _own(h1_df), _own(h4_df))
        self._d1, self._m15 = _own(d1_df), _own(m15_df)
