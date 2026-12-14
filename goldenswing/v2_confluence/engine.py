"""Confluence Engine v2 — 4-pillar scoring with independence guarantees.

Pillars:
1. Structure (sr_flip, swing high/low, order block)
2. Fibonacci (50%, 61.8%, 78.6% retracement)
3. Volume Profile (POC, HVN, VAH/VAL)
4. FVG (Fair Value Gap — imbalance zones)

Scoring rule (the answer to redundant weighting):
- WITHIN a category: overlapping factors at the same location are the SAME
  story told twice. Cluster by proximity (dynamic ATR threshold), keep one.
- ACROSS categories: factors from DIFFERENT mechanisms (FVG displacement vs
  VP accumulation vs structural swing) are INDEPENDENT evidence. An FVG
  overlapping a VP POC is genuine confluence — count both.
- Exception: if two factors across categories share the SAME source bar,
  they're the same event described twice (e.g. a swing high that is also an
  FVG anchor). Merge into one factor, count once.

A zone needs at least 2 independent factors to be high-quality.
"""
from __future__ import annotations

import math
import numbers
import re
from dataclasses import dataclass, field, replace

_CATEGORIES = ("structure", "fib", "vp", "fvg")


def _finite(value):
    """Finite exact number or None; str/bool never coerced
    (Factor price "100" crashed sorted() before)."""
    if isinstance(value, bool) \
            or not isinstance(value, numbers.Real):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) else None


def _sound_factor(f) -> bool:
    """A factor is evidence only with a known pillar, a
    finite positive level, a real anchor (-1 = multi-bar)
    and a string label.  Junk categories minted score."""
    return (isinstance(f, Factor)
            and f.category in _CATEGORIES
            and (_finite(f.price) or 0) > 0
            and isinstance(f.anchor_idx, numbers.Integral)
            and not isinstance(f.anchor_idx, bool)
            and int(f.anchor_idx) >= -1
            and isinstance(f.label, str) and bool(f.label.strip()))


@dataclass
class Factor:
    """A single confluence factor with provenance metadata."""
    category: str       # structure | fib | vp | fvg
    price: float        # the level price
    anchor_idx: int     # source bar index (-1 if multi-bar, e.g. VP)
    label: str          # e.g. "sr_flip", "0.618", "POC", "bullish_fvg"


@dataclass
class ConfluenceZone:
    """A price zone with independence-aware confluence scoring."""
    top: float
    bottom: float
    mid: float
    score: int                    # independent factors, 0-4
    factors: list[str] = field(default_factory=list)
    # e.g. ["structure:sr_flip", "fvg:bullish"]
    merged: list[str] = field(default_factory=list)
    # e.g. ["structure:swing_high merged into fvg:bearish (same bar)"]
    direction: int = 0            # +1 bullish zone, -1 bearish zone


def cluster_threshold(atr: float, atr_ratio: float) -> float:
    """Dynamic within-category clustering threshold.

    Wide ATR (expansion) → wider clusters (0.8 ATR).
    Tight ATR (compression) → tighter clusters (0.3 ATR).
    Normal → 0.5 ATR.
    """
    atr = _finite(atr)
    if atr is None or atr <= 0:
        return 0.0
    ratio = _finite(atr_ratio)
    if ratio is None or ratio < 0:
        return 0.0
    factor = 0.8 if ratio > 1.5 else (0.3 if ratio < 0.7 else 0.5)
    thresh = factor * atr
    return thresh if math.isfinite(thresh) else 0.0


def dedupe_within_category(factors: list[Factor], atr: float,
                           atr_ratio: float = 1.0) -> list[Factor]:
    """Cluster same-category factors by proximity. Keep the freshest per cluster.

    Two FVGs at the same price = one story. Two VP levels far apart = two stories.
    Clustering is per category (a mixed list never merges
    pillars) and anchored to each cluster's FIRST level:
    comparing to the previous level chained 100/100.4/100.8
    into one cluster at a 0.5 threshold — far levels are
    different stories however many stepping stones sit between.
    """
    factors = [f for f in factors if _sound_factor(f)] \
        if isinstance(factors, (list, tuple)) else []
    if not factors:
        return []
    # thresh == 0 (no usable ATR) clusters exact-equal levels
    # only: proximity beyond identity is unmeasured.
    thresh = cluster_threshold(atr, atr_ratio)
    out: list[Factor] = []
    for category in _CATEGORIES:
        group = sorted((f for f in factors
                        if f.category == category),
                       key=lambda f: float(f.price))
        if not group:
            continue
        clusters: list[list[Factor]] = [[group[0]]]
        for f in group[1:]:
            if abs(float(f.price)
                   - float(clusters[-1][0].price)) <= thresh:
                clusters[-1].append(f)
            else:
                clusters.append([f])
        out.extend(max(c, key=lambda f: int(f.anchor_idx))
                   for c in clusters)
    return out


def dedupe_cross_category(factors: list[Factor]) -> tuple[list[Factor], list[str]]:
    """Merge factors that share the same source bar.

    Same bar = same market event = one factor, not two.
    Factors with anchor_idx == -1 (multi-bar, e.g. VP) never merge.
    Returns (surviving factors, merge notes).  Inputs are never
    mutated — a merged keeper is a copy.
    """
    factors = [f for f in factors if _sound_factor(f)] \
        if isinstance(factors, (list, tuple)) else []
    # The same object listed twice is ONE factor; the id-drop
    # below used to drop both copies.
    seen: set[int] = set()
    unique: list[Factor] = []
    for f in factors:
        if id(f) not in seen:
            seen.add(id(f))
            unique.append(f)
    factors = unique
    by_bar: dict[int, list[Factor]] = {}
    for f in factors:
        if int(f.anchor_idx) >= 0:
            by_bar.setdefault(int(f.anchor_idx), []).append(f)
    merged_notes = []
    drop = set()
    swaps: dict[int, Factor] = {}
    # Priority when merging: fvg > structure > fib (most specific mechanism first)
    priority = {"fvg": 0, "structure": 1, "fib": 2, "vp": 3}
    for bar, group in by_bar.items():
        if len(group) > 1:
            group_sorted = sorted(
                group, key=lambda f: priority.get(f.category, 9))
            keeper = group_sorted[0]
            for other in group_sorted[1:]:
                drop.add(id(other))
                merged_notes.append(
                    f"{other.category}:{other.label} merged into "
                    f"{keeper.category}:{keeper.label} (same bar {bar})"
                )
                keeper = replace(
                    keeper, label=f"{keeper.label}+{other.label}")
            swaps[id(group_sorted[0])] = keeper
    survivors = [swaps.get(id(f), f) for f in factors
                 if id(f) not in drop]
    return survivors, merged_notes


def _tol(price: float, atr, tol_atr) -> float | None:
    """Proximity tolerance, or None when unmeasured.  No ATR
    (or a zero/negative tolerance) means proximity cannot be
    judged — exact-price coincidence at atr=0 minted score.
    An overflowing tolerance is corrupt, not infinite reach."""
    atr = _finite(atr)
    tol_atr = _finite(tol_atr)
    if atr is None or atr <= 0 or tol_atr is None or tol_atr <= 0:
        return None
    tol = tol_atr * atr
    if not math.isfinite(tol) or tol <= 0 \
            or not math.isfinite(price + tol) \
            or not math.isfinite(price - tol):
        return None
    return tol


def _label_direction(category: str, label: str) -> int:
    """Directional vote from EXACT label tokens: "unsupported"
    is not support, "bullishness" is not bullish."""
    tokens = [t for t in re.split(r"[^a-z]+", label.lower()) if t]
    if category == "fvg":
        if "bullish" in tokens and "bearish" not in tokens:
            return 1
        if "bearish" in tokens and "bullish" not in tokens:
            return -1
    if category == "structure":
        if "support" in tokens and "resistance" not in tokens:
            return 1
        if "resistance" in tokens and "support" not in tokens:
            return -1
    return 0


def score_confluence(
    price: float,
    structure: list[Factor] | None = None,
    fib: list[Factor] | None = None,
    vp: list[Factor] | None = None,
    fvg: list[Factor] | None = None,
    atr: float = 0.0,
    atr_ratio: float = 1.0,
    tol_atr: float = 0.3,
) -> ConfluenceZone:
    """Score confluence AT a price level.

    Only factors within tol_atr of `price` count — a swing high 200 points
    away is not confluence with this zone. This is the proximity gate the
    legacy score_zone had; the Factor API must not drop it.

    Each category's factors are deduplicated within-category first.
    Cross-category factors survive unless they share a source bar.
    A factor filed under the wrong category list does not count
    (its pillar is what it IS, not where it was filed), and an
    unmeasured ATR/tolerance scores nothing.
    """
    price = _finite(price)
    if price is None or price <= 0:
        return ConfluenceZone(top=0.0, bottom=0.0, mid=0.0,
                              score=0)
    tol = _tol(price, atr, tol_atr)
    if tol is None:
        return ConfluenceZone(top=price, bottom=price, mid=price,
                              score=0)
    all_factors: list[Factor] = []
    for category, cat_factors in (("structure", structure),
                                  ("fib", fib), ("vp", vp),
                                  ("fvg", fvg)):
        if isinstance(cat_factors, (list, tuple)) and cat_factors:
            near = [f for f in cat_factors
                    if _sound_factor(f)
                    and f.category == category
                    and abs(float(f.price) - price) <= tol]
            all_factors.extend(
                dedupe_within_category(near, atr, atr_ratio))

    survivors, merged_notes = dedupe_cross_category(all_factors)

    if not survivors:
        return ConfluenceZone(top=price + tol, bottom=price - tol,
                              mid=price, score=0)

    direction = 0
    votes = sum(_label_direction(f.category, f.label)
                for f in survivors)
    if votes > 0:
        direction = 1
    elif votes < 0:
        direction = -1

    return ConfluenceZone(
        top=price + tol,
        bottom=price - tol,
        mid=price,
        # Score is independent PILLARS (0-4), not raw factor
        # count: two clusters of one category are one pillar.
        score=len({f.category for f in survivors}),
        factors=[f"{f.category}:{f.label}" for f in survivors],
        merged=merged_notes,
        direction=direction,
    )


def is_high_quality(zone: ConfluenceZone, min_factors: int = 2) -> bool:
    """Check if a zone meets the minimum confluence threshold.
    A degenerate minimum never makes an empty zone quality,
    and a forged zone (score 999, inf bounds, score beyond
    its own factor list) is never quality."""
    if not isinstance(zone, ConfluenceZone):
        return False
    if isinstance(min_factors, bool) \
            or not isinstance(min_factors, numbers.Integral) \
            or not 1 <= int(min_factors) <= len(_CATEGORIES):
        return False
    score = zone.score
    if isinstance(score, bool) \
            or not isinstance(score, numbers.Integral) \
            or not 0 <= int(score) <= len(_CATEGORIES):
        return False
    top, bottom, mid = (_finite(zone.top), _finite(zone.bottom),
                        _finite(zone.mid))
    if top is None or bottom is None or mid is None \
            or not (0 < bottom <= mid <= top):
        return False
    if zone.direction not in (-1, 0, 1) \
            or isinstance(zone.direction, bool):
        return False
    if not isinstance(zone.factors, (list, tuple)) \
            or not all(isinstance(f, str) and f
                       for f in zone.factors) \
            or int(score) > len(zone.factors):
        return False
    return int(score) >= int(min_factors)


# ---------------------------------------------------------------------------
# Legacy single-call API (kept for backward compat with existing scripts)
# ---------------------------------------------------------------------------

_STRUCTURE_LABELS = frozenset({
    "sr_flip", "swing_high", "swing_low", "order_block",
    "support", "resistance", "bullish_ob", "bearish_ob",
    "demand", "supply"})
_VP_LABELS = frozenset({"POC", "HVN", "VAH", "VAL", "LVN"})


def score_zone(price: float, atr: float,
               structure_levels: list[tuple[float, str]] | None = None,
               fib_levels: list[tuple[float, float]] | None = None,
               vp_levels: list[str] | None = None,
               tol_atr: float = 0.3) -> ConfluenceZone:
    """Legacy scoring without provenance metadata.

    NOTE: without anchor indices, cross-category same-bar merging cannot
    apply. Prefer score_confluence with Factor objects for live use.
    Labels/ratios are exact: a fib ratio of 999, a VP level of
    "anything", or atr=0 proximity mints nothing.
    """
    price = _finite(price)
    if price is None or price <= 0:
        return ConfluenceZone(top=0.0, bottom=0.0, mid=0.0,
                              score=0)
    tol = _tol(price, atr, tol_atr)
    if tol is None:
        return ConfluenceZone(top=price, bottom=price, mid=price,
                              score=0)
    factors = []

    if isinstance(structure_levels, (list, tuple)):
        for item in structure_levels:
            if not (isinstance(item, (list, tuple))
                    and len(item) == 2):
                continue
            lp, label = item
            lp = _finite(lp)
            if lp is not None and lp > 0 \
                    and label in _STRUCTURE_LABELS \
                    and abs(lp - price) <= tol:
                factors.append(f"structure:{label}")
                break

    if isinstance(fib_levels, (list, tuple)):
        for item in fib_levels:
            if not (isinstance(item, (list, tuple))
                    and len(item) == 2):
                continue
            lp, ratio = item
            lp, ratio = _finite(lp), _finite(ratio)
            if lp is not None and lp > 0 \
                    and ratio is not None and 0.0 < ratio <= 1.0 \
                    and abs(lp - price) <= tol:
                factors.append(f"fib:{ratio}")
                break

    if isinstance(vp_levels, (list, tuple)):
        for vpl in vp_levels:
            if vpl in _VP_LABELS:
                factors.append(f"vp:{vpl}")
                break

    return ConfluenceZone(
        top=price + tol,
        bottom=price - tol,
        mid=price,
        score=len(factors),
        factors=factors,
    )
