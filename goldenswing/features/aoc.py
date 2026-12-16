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
from operator import attrgetter, itemgetter

from .config import FeatureConfig

_PRICE_OF = attrgetter("price")
_SCORE_OF = itemgetter(0)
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
_BIT_POOL = _FAMILY_BIT["pool"]
_BIT_SD = _FAMILY_BIT["sd_zone"]
_BIT_OB = _FAMILY_BIT["ob"]
_BIT_FVG = _FAMILY_BIT["fvg"]
_BIT_TL = _FAMILY_BIT["trendline"]
_BIT_FIB = _FAMILY_BIT["fib"]
_BIT_DAILY = _FAMILY_BIT["daily"]
_BIT_EQ = _FAMILY_BIT["eq"]
_FAMILY_TUPLES = tuple(
    tuple(name for name, bit in _FAMILY_BIT.items()
          if mask & bit)
    for mask in range(256))


def _pos_num(x) -> bool:
    """Finite positive real, never bool/string: a junk level is
    absent, and isfinite("4000") must not crash the harvest."""
    # perf14 exact-type fast path (bool's type is bool, so it
    # falls through to the isinstance verdict); subclasses and
    # numpy scalars keep the original check verbatim.
    _t = type(x)
    if _t is float:
        return math.isfinite(x) and x > 0
    if _t is int:
        return x > 0
    return isinstance(x, (int, float)) and not isinstance(x, bool) \
        and math.isfinite(x) and x > 0


def _member_ok(m) -> bool:
    """A cluster member with a real price and POSITIVE weight
    and recency: a negative-weight member subtracted from the
    concentration score and dragged the centre — it is not
    evidence of concentration at all."""
    try:
        return _pos_num(m.price) and _pos_num(m.weight) \
            and _pos_num(m.recency)
    except AttributeError:
        return False


def _recency(age: int, half_life: float) -> float:
    # half_life 0 crashed, negative made recency explode past 1
    if isinstance(half_life, bool) or isinstance(age, bool):
        return 0.5
    try:
        half_life = float(half_life)
    except (TypeError, ValueError):
        return 0.5
    if not math.isfinite(half_life) or half_life <= 0:
        return 0.5
    try:
        age = max(0, float(age))
    except (TypeError, ValueError):
        return 0.5
    if not math.isfinite(age):
        return 0.5
    return 0.5 + 0.5 * (2.0 ** (-age / half_life))


def _harvest_tuples(s, fs, cfg: FeatureConfig, t: int,
                    rec_cache: dict, tpl_caches: dict | None,
                    rec_list: list | None = None):
    """Harvest as plain tuples ``(price, seq, weight, recency,
    family, bit)`` (perf5): the compute loop clusters/scores
    ~28 members per bar and only the clusters that pass
    ``aoc_min_families`` ever need real ``AOCMember`` objects —
    minting a frozen dataclass per member per bar (222k on the
    M15 warmup frame) was the family's top cost.  ``seq`` is the
    harvest order, so a plain tuple sort reproduces the stable
    price sort exactly (ties keep harvest order, never compare
    past ``seq``).

    ``tpl_caches`` (compute-loop only): per-family
    ``id(structure) -> template``.  The reader snapshots hold the
    SAME structure objects on every bar they live, and harvest
    reads their final field values on every bar (list membership
    is the causal truth — see harvest()); caching the first read
    inside one compute() call is therefore identical, and the
    objects stay alive via ``states``/``feature_sets`` for the
    whole call, so ids cannot recycle.  ``None`` template =
    refused level.  Trendline templates keep the raw anchor /
    slope: the line's price still moves with ``t``.
    """
    out: list[tuple] = []
    append = out.append
    seq = 0  # perf7: == len(out) at each append
    hl = cfg.aoc_recency_half_life
    hl_ok = math.isfinite(hl) and hl > 0
    isfinite = math.isfinite
    cache_get = rec_cache.get
    rec_len = len(rec_list) if rec_list is not None else 0

    # Recency inlined at each site (perf5): _rec was 222k calls
    # on the M15 frame.  Identical arithmetic/guards: int
    # created_at skips float()/isfinite, junk created_at refuses
    # the member, degenerate half-life reads 0.5, and the shared
    # age cache makes the pow run once per distinct age.

    # liquidity pools (the list holds only pools live at this bar)
    bit = _BIT_POOL
    tpl = tpl_caches.get(bit) if tpl_caches is not None else None
    if tpl_caches is not None and tpl is None:
        tpl = tpl_caches[bit] = {}
    for pools in (s.pools_above, s.pools_below):
        for pool in pools:
            if tpl is not None:
                oid = id(pool)
                try:
                    tmpl = tpl[oid]
                except KeyError:
                    strength = pool.strength
                    strength = strength if _pos_num(strength) else 1
                    price = pool.price
                    weight = _POOL_W + _POOL_STRENGTH_W * max(
                        1, strength)
                    tmpl = (float(price), weight,
                            pool.created_at) if (
                        _pos_num(price)
                        and isfinite(weight) and weight >= 0) else None
                    tpl[oid] = tmpl
            else:
                strength = pool.strength
                strength = strength if _pos_num(strength) else 1
                price = pool.price
                weight = _POOL_W + _POOL_STRENGTH_W * max(1, strength)
                tmpl = (float(price), weight, pool.created_at) if (
                    _pos_num(price)
                    and isfinite(weight) and weight >= 0) else None
            if tmpl is None:
                continue
            price, weight, created_at = tmpl
            if rec_list is not None and type(created_at) is int:
                age = t - created_at
                rec = rec_list[age] if 0 <= age < rec_len else (
                    rec_list[0] if age < 0 else
                    0.5 + 0.5 * (2.0 ** (-age / hl)))
            elif type(created_at) is int:
                if not hl_ok:
                    rec = 0.5
                else:
                    age = max(t - created_at, 0)
                    rec = cache_get(age)
                    if rec is None:
                        rec = 0.5 + 0.5 * (2.0 ** (-age / hl))
                        rec_cache[age] = rec
            else:
                try:
                    age = t - float(created_at)
                except (TypeError, ValueError):
                    continue
                if not hl_ok or not isfinite(age):
                    rec = 0.5
                else:
                    if age < 0:
                        age = 0.0
                    rec = cache_get(age)
                    if rec is None:
                        rec = 0.5 + 0.5 * (2.0 ** (-age / hl))
                        rec_cache[age] = rec
            append((price, seq, weight, rec, "pool", bit)); seq += 1

    # supply / demand zones (the full live list, not just the nearest)
    bit = _BIT_SD
    tpl = tpl_caches.get(bit) if tpl_caches is not None else None
    if tpl_caches is not None and tpl is None:
        tpl = tpl_caches[bit] = {}
    for z in fs.zones.active:
        if tpl is not None:
            oid = id(z)
            try:
                tmpl = tpl[oid]
            except KeyError:
                price = z.bottom + 0.5 * (z.top - z.bottom) \
                    if _pos_num(z.top) and _pos_num(z.bottom) \
                    and z.top >= z.bottom else float("nan")
                tmpl = (float(price),
                        _ZONE_FRESH_W if z.freshness == "fresh"
                        else _ZONE_TESTED_W,
                        z.created_at) if (
                    _pos_num(price)) else None
                tpl[oid] = tmpl
        else:
            price = z.bottom + 0.5 * (z.top - z.bottom) \
                if _pos_num(z.top) and _pos_num(z.bottom) \
                and z.top >= z.bottom else float("nan")
            tmpl = (float(price),
                    _ZONE_FRESH_W if z.freshness == "fresh"
                    else _ZONE_TESTED_W,
                    z.created_at) if (
                _pos_num(price)) else None
        if tmpl is None:
            continue
        price, weight, created_at = tmpl
        if rec_list is not None and type(created_at) is int:
            age = t - created_at
            rec = rec_list[age] if 0 <= age < rec_len else (
                rec_list[0] if age < 0 else
                0.5 + 0.5 * (2.0 ** (-age / hl)))
        elif type(created_at) is int:
            if not hl_ok:
                rec = 0.5
            else:
                age = max(t - created_at, 0)
                rec = cache_get(age)
                if rec is None:
                    rec = 0.5 + 0.5 * (2.0 ** (-age / hl))
                    rec_cache[age] = rec
        else:
            try:
                age = t - float(created_at)
            except (TypeError, ValueError):
                continue
            if not hl_ok or not isfinite(age):
                rec = 0.5
            else:
                if age < 0:
                    age = 0.0
                rec = cache_get(age)
                if rec is None:
                    rec = 0.5 + 0.5 * (2.0 ** (-age / hl))
                    rec_cache[age] = rec
        append((price, seq, weight, rec, "sd_zone", bit)); seq += 1

    # order blocks and fair value gaps (the lists hold only the
    # structures live at this bar — see the contract in harvest())
    bit = _BIT_OB
    tpl = tpl_caches.get(bit) if tpl_caches is not None else None
    if tpl_caches is not None and tpl is None:
        tpl = tpl_caches[bit] = {}
    for ob in s.active_obs:
        if tpl is not None:
            oid = id(ob)
            try:
                tmpl = tpl[oid]
            except KeyError:
                price = ob.bottom + 0.5 * (ob.top - ob.bottom) \
                    if _pos_num(ob.top) and _pos_num(ob.bottom) \
                    and ob.top >= ob.bottom else float("nan")
                tmpl = (float(price), _OB_W, ob.created_at) if (
                    _pos_num(price)) else None
                tpl[oid] = tmpl
        else:
            price = ob.bottom + 0.5 * (ob.top - ob.bottom) \
                if _pos_num(ob.top) and _pos_num(ob.bottom) \
                and ob.top >= ob.bottom else float("nan")
            tmpl = (float(price), _OB_W, ob.created_at) if (
                _pos_num(price)) else None
        if tmpl is None:
            continue
        price, weight, created_at = tmpl
        if rec_list is not None and type(created_at) is int:
            age = t - created_at
            rec = rec_list[age] if 0 <= age < rec_len else (
                rec_list[0] if age < 0 else
                0.5 + 0.5 * (2.0 ** (-age / hl)))
        elif type(created_at) is int:
            if not hl_ok:
                rec = 0.5
            else:
                age = max(t - created_at, 0)
                rec = cache_get(age)
                if rec is None:
                    rec = 0.5 + 0.5 * (2.0 ** (-age / hl))
                    rec_cache[age] = rec
        else:
            try:
                age = t - float(created_at)
            except (TypeError, ValueError):
                continue
            if not hl_ok or not isfinite(age):
                rec = 0.5
            else:
                if age < 0:
                    age = 0.0
                rec = cache_get(age)
                if rec is None:
                    rec = 0.5 + 0.5 * (2.0 ** (-age / hl))
                    rec_cache[age] = rec
        append((price, seq, weight, rec, "ob", bit)); seq += 1

    bit = _BIT_FVG
    tpl = tpl_caches.get(bit) if tpl_caches is not None else None
    if tpl_caches is not None and tpl is None:
        tpl = tpl_caches[bit] = {}
    for g in s.active_fvgs:
        if tpl is not None:
            oid = id(g)
            try:
                tmpl = tpl[oid]
            except KeyError:
                price = g.midpoint
                tmpl = (float(price), _FVG_W, g.created_at) if (
                    _pos_num(price)) else None
                tpl[oid] = tmpl
        else:
            price = g.midpoint
            tmpl = (float(price), _FVG_W, g.created_at) if (
                _pos_num(price)) else None
        if tmpl is None:
            continue
        price, weight, created_at = tmpl
        if rec_list is not None and type(created_at) is int:
            age = t - created_at
            rec = rec_list[age] if 0 <= age < rec_len else (
                rec_list[0] if age < 0 else
                0.5 + 0.5 * (2.0 ** (-age / hl)))
        elif type(created_at) is int:
            if not hl_ok:
                rec = 0.5
            else:
                age = max(t - created_at, 0)
                rec = cache_get(age)
                if rec is None:
                    rec = 0.5 + 0.5 * (2.0 ** (-age / hl))
                    rec_cache[age] = rec
        else:
            try:
                age = t - float(created_at)
            except (TypeError, ValueError):
                continue
            if not hl_ok or not isfinite(age):
                rec = 0.5
            else:
                if age < 0:
                    age = 0.0
                rec = cache_get(age)
                if rec is None:
                    rec = 0.5 + 0.5 * (2.0 ** (-age / hl))
                    rec_cache[age] = rec
        append((price, seq, weight, rec, "fvg", bit)); seq += 1

    # trendlines — the line's value AT this bar, live lines only
    bit = _BIT_TL
    tpl = tpl_caches.get(bit) if tpl_caches is not None else None
    if tpl_caches is not None and tpl is None:
        tpl = tpl_caches[bit] = {}
    for ln in fs.trendlines.active:
        if tpl is not None:
            oid = id(ln)
            try:
                tmpl = tpl[oid]
            except KeyError:
                tmpl = (ln.anchor1_price, ln.slope, ln.anchor1_index,
                        _TL_ACTIVE_W if ln.state == "ACTIVE"
                        else _TL_FORMING_W,
                        ln.created_at) if ln.state in (
                    "FORMING", "ACTIVE") else None
                tpl[oid] = tmpl
        else:
            tmpl = (ln.anchor1_price, ln.slope, ln.anchor1_index,
                    _TL_ACTIVE_W if ln.state == "ACTIVE"
                    else _TL_FORMING_W,
                    ln.created_at) if ln.state in (
                "FORMING", "ACTIVE") else None
        if tmpl is None:
            continue
        anchor_price, slope, anchor_index, weight, created_at = tmpl
        if not _pos_num(anchor_price) \
                or not isinstance(slope, (int, float)) \
                or isinstance(slope, bool) \
                or not isfinite(slope) \
                or not isinstance(anchor_index, (int, float)) \
                or isinstance(anchor_index, bool):
            continue
        price = anchor_price + slope * (t - anchor_index)
        if not (_pos_num(price)):
            continue
        price = float(price)
        if rec_list is not None and type(created_at) is int:
            age = t - created_at
            rec = rec_list[age] if 0 <= age < rec_len else (
                rec_list[0] if age < 0 else
                0.5 + 0.5 * (2.0 ** (-age / hl)))
        elif type(created_at) is int:
            if not hl_ok:
                rec = 0.5
            else:
                age = max(t - created_at, 0)
                rec = cache_get(age)
                if rec is None:
                    rec = 0.5 + 0.5 * (2.0 ** (-age / hl))
                    rec_cache[age] = rec
        else:
            try:
                age = t - float(created_at)
            except (TypeError, ValueError):
                continue
            if not hl_ok or not isfinite(age):
                rec = 0.5
            else:
                if age < 0:
                    age = 0.0
                rec = cache_get(age)
                if rec is None:
                    rec = 0.5 + 0.5 * (2.0 ** (-age / hl))
                    rec_cache[age] = rec
        append((price, seq, weight, rec, "trendline", bit)); seq += 1

    # Fib levels of the current leg (timeless while the leg is current)
    bit = _BIT_FIB
    levels = fs.fib.levels
    fib_prices = None
    if tpl_caches is not None and type(levels) is tuple:
        # perf7: fib levels are an immutable tuple per leg;
        # the filtered price list is identical every bar the
        # same tuple lives.  Ref held so the id cannot recycle.
        fib_cache = tpl_caches.get(bit)
        if fib_cache is None:
            fib_cache = tpl_caches[bit] = {}
        hit = fib_cache.get(id(levels))
        if hit is None:
            fib_prices = [float(price) for _frac, price in levels
                          if _pos_num(price)]
            fib_cache[id(levels)] = (levels, fib_prices)
        else:
            fib_prices = hit[1]
    if fib_prices is None:
        fib_prices = [float(price) for _frac, price in levels
                      if _pos_num(price)]
    for price in fib_prices:
        append((price, seq, _FIB_W, 1.0, "fib", bit)); seq += 1

    # daily swings (today's agreed pivots) and the dealing-range EQ
    bit = _BIT_DAILY
    for price in (s.daily_swing_high, s.daily_swing_low):
        if price is not None and _pos_num(price):
            append((float(price), seq, _DAILY_W, 1.0,
                    "daily", bit)); seq += 1
    if isfinite(s.range_high) and isfinite(s.range_low):
        price = 0.5 * (s.range_high + s.range_low)
        if _pos_num(price):
            append((float(price), seq, _EQ_W, 1.0, "eq",
                    _BIT_EQ)); seq += 1

    return out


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
    return [AOCMember(family, price, weight, rec)
            for price, _seq, weight, rec, family, _bit
            in _harvest_tuples(
                s, fs, cfg, t,
                _rec_cache if _rec_cache is not None else {}, None)]


def cluster(levels: list[AOCMember], tol: float,
            max_span: float) -> list[list[AOCMember]]:
    """Greedy price-ordered clustering: a level joins the open cluster
    when it sits within ``tol`` of the last member, unless that would
    push the cluster wider than ``max_span``."""
    if levels is None:
        return []
    levels = [m for m in levels if _member_ok(m)]
    return _cluster_valid(levels, tol, max_span)


def _cluster_valid(levels, tol, max_span):
    # The greedy sweep itself (perf4 split): harvest's
    # members are already finite/positive by construction,
    # so the compute loop skips cluster()'s re-validation
    # filter; tol/max_span are still checked here.
    if isinstance(tol, bool) or isinstance(max_span, bool):
        return []
    try:
        tol, max_span = float(tol), float(max_span)
    except (TypeError, ValueError):
        return []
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


def _cluster_tuples(levels, tol, max_span):
    """_cluster_valid over harvest tuples (perf5): plain tuple
    sort is the stable price sort (seq breaks ties in harvest
    order); first/last price tracked, no attribute reads."""
    if isinstance(tol, bool) or isinstance(max_span, bool):
        return []
    try:
        tol, max_span = float(tol), float(max_span)
    except (TypeError, ValueError):
        return []
    if not (math.isfinite(tol) and tol >= 0
            and math.isfinite(max_span) and max_span >= 0):
        return []
    clusters: list[list[tuple]] = []
    cur: list[tuple] = []
    first = last = 0.0
    for m in sorted(levels):
        price = m[0]
        if cur and price - last <= tol and price - first <= max_span:
            cur.append(m)
            last = price
        else:
            if cur:
                clusters.append(cur)
            cur = [m]
            first = last = price
    if cur:
        clusters.append(cur)
    return clusters


def _zone_of(members: list[AOCMember],
             fams: tuple | None = None,
             _sorted: bool = False) -> AOCZone | None:
    # Empty / all-junk membership is absent, never a crash and
    # never a zone scored by negative weights.
    raw = list(members or [])
    members = [m for m in raw if _member_ok(m)]
    if not members:
        return None
    if len(members) != len(raw):
        fams = None  # excluded members take their family with them
    if _sorted:
        members = sorted(members, key=_PRICE_OF)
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
    out_append = out.append
    rec_cache: dict = {}
    tpl_caches: dict = {}
    family_tuples = _FAMILY_TUPLES
    min_families = cfg.aoc_min_families
    if isinstance(min_families, bool) \
            or not isinstance(min_families, (int, float)) \
            or not math.isfinite(min_families) \
            or min_families < 1:
        min_families = 2
    tol_atr = cfg.aoc_tol_atr
    max_zones = cfg.aoc_max_zones
    isfinite = math.isfinite
    hl = cfg.aoc_recency_half_life
    # perf7: recency by age as a list (age = t - created_at,
    # t < n; older-than-frame ages fall back to the formula
    # in harvest).  Identical arithmetic per age.
    rec_list = ([0.5 + 0.5 * (2.0 ** (-age / hl))
                 for age in range(n + 1)]
                if isfinite(hl) and hl > 0 else None)
    for t in range(n):
        s = states[t]
        atr_t = s.atr
        if not (isfinite(atr_t) and atr_t > 0):
            out_append(AOCState())  # no ruler: no concentration
            continue
        tol = tol_atr * atr_t
        max_span = _MAX_SPAN_ATR * atr_t
        # perf7: cluster-boundary sweep over the sorted
        # harvest (identical greedy rule to _cluster_tuples)
        # collecting (score, ...) candidates; AOCZone /
        # AOCMember mint only for zones surviving the
        # score sort + max_zones truncation (~27% of mints
        # on M15 were truncated away).  Sort is stable, so
        # candidate order == zone order on score ties.
        cand: list[tuple] = []
        if isfinite(tol) and tol >= 0 and isfinite(max_span) \
                and max_span >= 0:
            levels = sorted(_harvest_tuples(
                s, feature_sets[t], cfg, t,
                rec_cache, tpl_caches, rec_list))
            # perf11: sw/cw accumulated during the sweep with
            # Neumaier compensation — CPython 3.12 sum() over
            # floats is exactly this algorithm (verified vs
            # sum() on randomized terms), so the totals are
            # bit-identical without two listcomps + a members
            # slice per cluster.  A non-finite term/total (inf
            # weight overflow) marks the cluster dirty and the
            # close falls back to the original sum() verbatim.
            # cand carries (start, end) indices; members slice
            # only for zones surviving truncation.
            start = 0
            first = last = 0.0
            mask = 0
            sw_t = sw_c = cw_t = cw_c = 0.0
            dirty = False
            for i, m in enumerate(levels):
                price = m[0]
                if i > start and price - last <= tol \
                        and price - first <= max_span:
                    mask |= m[5]
                    last = price
                else:
                    if i > start and \
                            mask.bit_count() >= min_families:
                        if dirty:
                            members = levels[start:i]
                            sw = sum([x[2] * x[3]
                                      for x in members])
                            cw = sum([x[2] * x[3] * x[0]
                                      for x in members])
                        else:
                            sw = sw_t + sw_c
                            cw = cw_t + cw_c
                        bottom, top = levels[start][0], last
                        cand.append(
                            (sw, cw / sw if sw > 0 else bottom,
                             top, bottom, mask, start, i))
                    start = i
                    first = last = price
                    mask = m[5]
                    sw_t = sw_c = cw_t = cw_c = 0.0
                    dirty = False
                w = m[2] * m[3]
                cwt = w * price
                # perf12: harvest weights are >= 0 (pool checked,
                # rest positive constants), recency in [0.5, 1],
                # price > 0 — so w/cwt/sw_t/cw_t are all >= 0
                # and abs() in the Neumaier branch is identity.
                # One isfinite: cwt non-finite iff w is (price
                # finite positive) or the product overflowed.
                if not isfinite(cwt):
                    dirty = True
                    continue
                tt = sw_t + w
                if sw_t >= w:
                    sw_c += (sw_t - tt) + w
                else:
                    sw_c += (w - tt) + sw_t
                sw_t = tt
                tt = cw_t + cwt
                if cw_t >= cwt:
                    cw_c += (cw_t - tt) + cwt
                else:
                    cw_c += (cwt - tt) + cw_t
                cw_t = tt
                if not (isfinite(sw_t) and isfinite(cw_t)):
                    dirty = True
            if levels and mask.bit_count() >= min_families:
                if dirty:
                    members = levels[start:]
                    sw = sum([x[2] * x[3] for x in members])
                    cw = sum([x[2] * x[3] * x[0]
                              for x in members])
                else:
                    sw = sw_t + sw_c
                    cw = cw_t + cw_c
                bottom, top = levels[start][0], last
                cand.append((sw, cw / sw if sw > 0 else bottom,
                             top, bottom, mask, start,
                             len(levels)))
        cand.sort(key=_SCORE_OF, reverse=True)
        cand = cand[:max_zones] if max_zones > 0 else []
        zones = [AOCZone(center, top, bottom, top - bottom,
                         family_tuples[mask], sw,
                         tuple([AOCMember(m[4], m[0], m[2], m[3])
                                for m in levels[lo:hi]]))
                 for sw, center, top, bottom, mask, lo, hi
                 in cand]
        close = s.close if isfinite(s.close) else float("nan")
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
        out_append(AOCState(
            zones=tuple(zones),
            above=above, below=below,
            above_dist_atr=((above.center - close) / atr_t
                            if above is not None else math.nan),
            below_dist_atr=((close - below.center) / atr_t
                            if below is not None else math.nan),
        ))
    return out
