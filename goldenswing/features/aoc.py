"""Area of Concentration (AOC) — the pivot zone (Phase 4.5).

Mined from a trading comment section the owner brought in
(2026-10-11): *"AOC — AREA OF CONCENTRATION, or your pivot zone:
support & resistance levels."*  The concept: where several
INDEPENDENT level families agree within a tight band — a liquidity
pool, a trendline, a demand zone, a Fib level and the daily swing
high all sitting inside half an ATR of each other — a real trader
treats the area as a pivot, not any one of the levels alone.

The system already *has* all the levels; it never measured their
concentration.  This family does:

1. **Harvest** every live level at the bar from confirmed state only
   (pools, supply/demand zones, order blocks, FVGs, trendlines, Fib
   levels, daily swings, the dealing-range EQ).  Mitigated/swept
   structures are excluded by construction — every source below is
   an *active* list.
2. **Cluster** levels within ``aoc_tol_atr`` of each other (greedy
   price sweep, cluster span capped at 1.0 ATR so a dense ladder of
   pools cannot fuse into one meaningless mega-zone).
3. **Score** each cluster = sum of ``weight x recency`` over members:
   concentration, not size.  A fresh pool + a fresh zone + an active
   trendline agreeing outranks a lone strong pool.

Family priors (hand-set, documented — the same honesty standard as
the detector's other priors):

- ``pool`` 0.8 + 0.2 x strength  — strength counts the swing points
  clustered at the level, so equal highs/lows count more;
- ``sd_zone`` 1.0 fresh / 0.6 tested — a tested zone is partly spent;
- ``ob`` 1.0 — institutional footprints are first-class levels;
- ``fvg`` 0.7 — gaps are reaction levels, softer than blocks;
- ``trendline`` 1.0 ACTIVE / 0.6 FORMING — the retest validates;
- ``fib`` 0.7 — a Fib level means something only as confluence;
- ``daily`` 1.2 — daily swings are the market's agreed pivots;
- ``eq`` 0.5 — the dealing-range equilibrium, a soft magnet.

Recency: ``0.5 + 0.5 * 2^(-age / half_life)`` — a fresh level counts
twice an ancient one, but an old unmitigated level never drops to
zero (a six-month high is still a high).  Timeless levels (fib
levels of the current leg, today's daily swings, the current EQ)
carry age 0.

An AOC needs ``aoc_min_families`` (2) DISTINCT families; a MAJOR
pivot zone needs ``aoc_major_families`` (3).  Families dedupe inside
a cluster — two pools and a zone is 2 families, not 3.

Causality: ``compute`` is a pure function of the bar's confirmed
``MarketState`` and its partially-built ``FeatureSet`` (zones,
trendlines, fib) — all themselves causal.  No df access, no
forward reference.  The truncation test proves it.
"""
from __future__ import annotations

import math
from operator import attrgetter

from .config import FeatureConfig

_PRICE_OF = attrgetter("price")
_SCORE_OF = attrgetter("score")
from .state import AOCMember, AOCState, AOCZone

#: family -> base weight (see module docstring for the rationale)
_POOL_W = 0.8
_POOL_STRENGTH_W = 0.2
_ZONE_FRESH_W = 1.0
_ZONE_TESTED_W = 0.6
_OB_W = 1.0
_FVG_W = 0.7
_TL_ACTIVE_W = 1.0
_TL_FORMING_W = 0.6
_FIB_W = 0.7
_DAILY_W = 1.2
_EQ_W = 0.5

#: a cluster may never span more than this (ATR) — the anti-fusion cap
_MAX_SPAN_ATR = 1.0

#: Family bitmask (perf4): harvest mints only these eight
#: families, so a cluster's distinct-family set is a mask;
#: the sorted tuple per mask is precomputed once instead
#: of a set + sort per cluster per bar.
_FAMILY_BIT = {name: 1 << i for i, name in enumerate(
    ("daily", "eq", "fib", "fvg", "ob", "pool",
     "sd_zone", "trendline"))}
_FAMILY_TUPLES = tuple(
    tuple(name for name, bit in _FAMILY_BIT.items()
          if mask & bit)
    for mask in range(256))


def _recency(age: int, half_life: float) -> float:
    # half_life 0 crashed, negative made recency explode past 1
    if not math.isfinite(half_life) or half_life <= 0:
        return 0.5
    try:
        age = max(0, float(age))
    except (TypeError, ValueError):
        return 0.5
    if not math.isfinite(age):
        return 0.5
    return 0.5 + 0.5 * (2.0 ** (-age / half_life))


def harvest(s, fs, cfg: FeatureConfig, t: int,
            _rec_cache: dict | None = None) -> list[AOCMember]:
    """Every live level at bar ``t`` as (family, price, weight,
    recency).

    CAUSALITY CONTRACT: the reader snapshots ``pools_above/below``,
    ``active_fvgs`` and ``active_obs`` per bar from objects it then
    keeps mutating (``mitigated_at``/``swept_at`` are set in place by
    later bars).  List MEMBERSHIP is the causal truth — a structure
    in the list was live at this bar.  Re-checking ``.active`` here
    would read *future* mutations, so this function trusts the
    lists and never re-checks the flags."""
    out: list[AOCMember] = []
    hl = cfg.aoc_recency_half_life
    hl_ok = math.isfinite(hl) and hl > 0
    append = out.append
    isfinite = math.isfinite

    # Inlined add() (perf3): identical guards/arithmetic, no
    # per-level closure call.  inf/negative levels and inf
    # weights minted inf-score zones — refused as before.
    cache_get = _rec_cache.get if _rec_cache is not None \
        else None

    def _rec(created_at) -> float | None:
        # Recency is a pure function of age (perf4): the
        # compute loop shares one cache across bars, so
        # the pow runs once per distinct age, not once
        # per member per bar.  Identical float result.
        # Int created_at (every real structure) skips the
        # float()/isfinite guards — age is a finite int.
        if type(created_at) is int:
            if not hl_ok:
                return 0.5
            age = max(t - created_at, 0)
            if cache_get is not None:
                rec = cache_get(age)
                if rec is None:
                    rec = 0.5 + 0.5 * (2.0 ** (-age / hl))
                    _rec_cache[age] = rec
                return rec
            return 0.5 + 0.5 * (2.0 ** (-age / hl))
        try:
            age = t - float(created_at)
        except (TypeError, ValueError):
            return None
        if not hl_ok or not isfinite(age):
            return 0.5
        if age < 0:
            age = 0.0
        if cache_get is not None:
            rec = cache_get(age)
            if rec is None:
                rec = 0.5 + 0.5 * (2.0 ** (-age / hl))
                _rec_cache[age] = rec
            return rec
        return 0.5 + 0.5 * (2.0 ** (-age / hl))

    # liquidity pools (the list holds only pools live at this bar)
    for pools in (s.pools_above, s.pools_below):
        for pool in pools:
            strength = pool.strength
            strength = strength if isfinite(strength) else 1
            price = pool.price
            weight = _POOL_W + _POOL_STRENGTH_W * max(1, strength)
            if not (isfinite(price) and price > 0
                    and isfinite(weight) and weight >= 0):
                continue
            rec = _rec(pool.created_at)
            if rec is not None:
                append(AOCMember("pool", float(price),
                                 weight, rec))

    # supply / demand zones (the full live list, not just the nearest)
    for z in fs.zones.active:
        price = 0.5 * (z.top + z.bottom)
        if not (isfinite(price) and price > 0):
            continue
        rec = _rec(z.created_at)
        if rec is not None:
            append(AOCMember(
                "sd_zone", float(price),
                _ZONE_FRESH_W if z.freshness == "fresh"
                else _ZONE_TESTED_W, rec))

    # order blocks and fair value gaps (the lists hold only the
    # structures live at this bar — see the contract above)
    for ob in s.active_obs:
        price = 0.5 * (ob.top + ob.bottom)
        if not (isfinite(price) and price > 0):
            continue
        rec = _rec(ob.created_at)
        if rec is not None:
            append(AOCMember("ob", float(price),
                             _OB_W, rec))
    for g in s.active_fvgs:
        price = g.midpoint
        if not (isfinite(price) and price > 0):
            continue
        rec = _rec(g.created_at)
        if rec is not None:
            append(AOCMember("fvg", float(price),
                             _FVG_W, rec))

    # trendlines — the line's value AT this bar, live lines only
    for ln in fs.trendlines.active:
        if ln.state not in ("FORMING", "ACTIVE"):
            continue
        price = ln.anchor1_price + ln.slope * (t - ln.anchor1_index)
        if not (isfinite(price) and price > 0):
            continue
        rec = _rec(ln.created_at)
        if rec is not None:
            append(AOCMember(
                "trendline", float(price),
                _TL_ACTIVE_W if ln.state == "ACTIVE"
                else _TL_FORMING_W, rec))

    # Fib levels of the current leg (timeless while the leg is current)
    for _frac, price in fs.fib.levels:
        if isfinite(price) and price > 0:
            append(AOCMember("fib", float(price),
                             _FIB_W, 1.0))

    # daily swings (today's agreed pivots) and the dealing-range EQ
    for price in (s.daily_swing_high, s.daily_swing_low):
        if price is not None and isfinite(price) and price > 0:
            append(AOCMember("daily", float(price),
                             _DAILY_W, 1.0))
    if isfinite(s.range_high) and isfinite(s.range_low):
        price = 0.5 * (s.range_high + s.range_low)
        if isfinite(price) and price > 0:
            append(AOCMember("eq", float(price),
                             _EQ_W, 1.0))

    return out


def cluster(levels: list[AOCMember], tol: float,
            max_span: float) -> list[list[AOCMember]]:
    """Greedy price-ordered clustering: a level joins the open cluster
    when it sits within ``tol`` of the last member, unless that would
    push the cluster wider than ``max_span``."""
    isfinite = math.isfinite
    levels = [m for m in levels
              if isfinite(m.price) and m.price > 0
              and isfinite(m.weight) and isfinite(m.recency)]
    return _cluster_valid(levels, tol, max_span)


def _cluster_valid(levels, tol, max_span):
    # The greedy sweep itself (perf4 split): harvest's
    # members are already finite/positive by construction,
    # so the compute loop skips cluster()'s re-validation
    # filter; tol/max_span are still checked here.
    if not (math.isfinite(tol) and tol >= 0
            and math.isfinite(max_span) and max_span >= 0):
        return []
    clusters: list[list[AOCMember]] = []
    for m in sorted(levels, key=_PRICE_OF):
        if clusters and m.price - clusters[-1][-1].price <= tol \
                and m.price - clusters[-1][0].price <= max_span:
            clusters[-1].append(m)
        else:
            clusters.append([m])
    return clusters


def _zone_of(members: list[AOCMember],
             fams: tuple | None = None,
             _sorted: bool = False) -> AOCZone:
    # sum() over list comps (perf3): CPython's float sum is
    # Neumaier-compensated — a hand += loop rounds
    # differently in the last ulp, so the sums stay sum().
    sw = sum([m.weight * m.recency for m in members])
    cw = sum([m.weight * m.recency * m.price
              for m in members])
    if _sorted:
        # Cluster members are price-ordered: the ends ARE
        # the extremes (identical values to the scan).
        bottom, top = members[0].price, members[-1].price
    else:
        top = bottom = members[0].price
        for m in members:
            if m.price > top:
                top = m.price
            elif m.price < bottom:
                bottom = m.price
    center = cw / sw if sw > 0 else members[0].price
    if fams is None:
        fams = tuple(sorted({m.family for m in members}))
    return AOCZone(center, top, bottom, top - bottom,
                   fams, sw, tuple(members))


def compute(df, states, cfg: FeatureConfig,
            feature_sets) -> list[AOCState]:
    """One :class:`AOCState` per bar.  ``feature_sets`` are the
    partially-built FeatureSets (zones/trendlines/fib already
    filled); the engine attaches the result afterwards."""
    n = len(states)
    out: list[AOCState] = []
    rec_cache: dict = {}
    family_bit = _FAMILY_BIT
    family_tuples = _FAMILY_TUPLES
    min_families = cfg.aoc_min_families
    for t in range(n):
        s = states[t]
        if not (math.isfinite(s.atr) and s.atr > 0):
            out.append(AOCState())      # no ruler: no concentration
            continue
        atr_t = s.atr
        tol = cfg.aoc_tol_atr * atr_t
        max_span = _MAX_SPAN_ATR * atr_t
        zones: list[AOCZone] = []
        for members in _cluster_valid(
                harvest(s, feature_sets[t], cfg, t, rec_cache),
                tol, max_span):
            mask = 0
            for m in members:
                mask |= family_bit[m.family]
            if mask.bit_count() >= min_families:
                zones.append(_zone_of(
                    members, family_tuples[mask], True))
        zones.sort(key=_SCORE_OF, reverse=True)
        zones = zones[:cfg.aoc_max_zones] if cfg.aoc_max_zones > 0 else []
        close = s.close if math.isfinite(s.close) else float("nan")
        # Nearest above/below in one pass (perf4): strict
        # comparisons keep the first zone on a center tie,
        # exactly min()/max() over the score-ordered list.
        above = below = None
        for z in zones:
            if z.center > close and (above is None
                                     or z.center
                                     < above.center):
                above = z
            elif z.center < close and (below is None
                                       or z.center
                                       > below.center):
                below = z
        out.append(AOCState(
            zones=tuple(zones),
            above=above, below=below,
            above_dist_atr=((above.center - close) / atr_t
                            if above is not None else math.nan),
            below_dist_atr=((close - below.center) / atr_t
                            if below is not None else math.nan),
        ))
    return out
