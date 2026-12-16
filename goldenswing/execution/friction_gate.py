"""Entry friction gate (owner ruling 6, 2026-10-23).

A HARD entry refusal at the risk/execution boundary: when the
measured spread exceeds 10% of the proposed order's stop distance
(``spread / stop_distance > 0.10``), the entry is refused.  The
refusal is a fact about transaction cost relative to the risk
being taken — it sits OUTSIDE any judgment or scoring (no score,
floor, regime or bias reading can override or be overridden by
it), and it does NOT kill the setup: the candidate stays alive
for reevaluation when friction normalizes (the runner wires that
per route — the armed plan is never invalidated by this gate,
and the native M5 route holds its dedupe cursor back).

This is a SEPARATE mechanism from:
- the hard-lines cost gate (``cost_gate`` in the confluence
  engine: cost in bps vs a minimum net TP1 R — a setup-quality
  check inside gate_paper_signal / hard_line_check), and
- RiskPool's friction RESERVE (a sizing reserve inside the risk
  pool — capital allocation, not an entry refusal).
Different questions, different names, different reason codes:
this gate's code is ``risk.friction`` (funnel taxonomy category
8 — hard risk veto).

Units: the spread may arrive as a PRICE distance (the live tick
contract: ``tick["spread"] == ask - bid``; see feed/mt5.py) or in
POINTS (MT5 bar convention: the bar ``spread`` column is points,
feed/mt5.py again).  Points are normalized through the
instrument's ``point`` size (SymbolSpec.point — XAUUSDm: 0.001,
3-decimal quotes; the median 240-point bar spread is $0.24)
before any comparison: comparing points against a price-distance
stop without normalization is the classic 100x unit error this
gate exists to never make.

Fail closed: missing, non-finite or non-positive stop distance,
or a spread that cannot be measured from the supplied inputs,
refuses the entry (no crash, no order) — an unmeasurable cost is
not a free pass.
"""
from __future__ import annotations

import math
import numbers
from dataclasses import dataclass

# The owner's bound: refusal is STRICTLY above 0.10 — a ratio of
# exactly 0.10 passes.
FRICTION_RATIO_LIMIT = 0.10

# Dedicated reason code (funnel taxonomy category 8).
FRICTION_REASON_CODE = "risk.friction"

# Absolute epsilon/tiny-price floor (order4a): prices, spreads
# and stop distances below 1e-4 are sub-point junk on this
# instrument (gold point 0.001; the executor's _PRICE_MIN).
# A 0.001 entry with a 1e-6 spread passed the ratio test at
# 0.01 — cost/risk arithmetic on numbers inside quote noise.
_EPSILON_FLOOR = 1e-4
# Exec5: post-init pass floor at the assessor's gold scale
# (1e-5 of ~3700 = 0.037); forged spread 0.001/stop 0.01 passed.
_PASS_FLOOR = 0.037
_PASS_SPREAD_FLOOR = 0.01
# Geo5 envelope: a stop distance / spread beyond half the
# entry price is corrupt geometry (spread 270 on a 2700 stop
# passed at ratio exactly 0.10 on gold).
_DIST_MAX_REL = 0.5


@dataclass(frozen=True)
class FrictionAssessment:
    """One gate reading.  ``refused`` is the verdict; the measured
    fields are what gets journaled — a refusal without its
    measurements is not auditable."""

    refused: bool
    spread_price: float | None = None
    stop_distance: float | None = None
    ratio: float | None = None
    detail: str = ""

    def __post_init__(self):
        # Forged gate result (size4c): FrictionAssessment(
        # refused=False) with no measurements, ratio=10, or
        # refused=0 read as a pass at every consumer checking
        # .refused.  A pass must carry consistent measurements
        # inside the bound; anything else is a refusal.  A
        # refusal's journaled fields are finite-or-absent.
        for name in ("spread_price", "stop_distance", "ratio"):
            v = _finite(getattr(self, name))
            object.__setattr__(self, name, v)
        if not isinstance(self.detail, str):
            object.__setattr__(self, "detail", "")
        object.__setattr__(self, "detail", self.detail[:500])
        if self.refused is True:
            return
        spread, stop, ratio = (self.spread_price,
                               self.stop_distance, self.ratio)
        # Epsilon floors too (order4a): a forged spread 1e-6 /
        # stop 1e-5 at ratio 0.10 was internally consistent and
        # passed — both legs below the 1e-4 price floor (the
        # executor's _PRICE_MIN; below one gold point) are
        # quote-precision junk, never a measured cost.
        ok = self.refused is False and spread is not None \
            and stop is not None and ratio is not None \
            and spread > _PASS_SPREAD_FLOOR \
            and stop > _PASS_FLOOR \
            and spread <= 5e6 and stop <= 5e6 \
            and 0 < ratio <= FRICTION_RATIO_LIMIT \
            and abs(ratio - spread / stop) <= 1e-6 * max(1.0, ratio)
        if not ok:
            object.__setattr__(self, "refused", True)
            if not self.detail:
                object.__setattr__(
                    self, "detail",
                    "friction gate: inconsistent/forged assessment "
                    "— fail closed, no order")

    @property
    def reason_code(self) -> str | None:
        return FRICTION_REASON_CODE if self.refused else None


def _finite(value) -> float | None:
    """float(value) when it is a real, finite number, else None.

    Bool is not a price (True == 1.0 minted a 1.0 entry) and a
    numeric string is a corrupt shape, not a producer price —
    same contract as geometry_floor._finite (risk/sizing lane
    2026-12-13: entry=True/stop=0.5/spread=0.01 passed the gate).
    Geo5: only a real number counts — Decimal and a hostile
    ``__float__`` object passed here while every sibling gate
    refused them; the hostile hook is never invoked."""
    if isinstance(value, bool) \
            or not isinstance(value, numbers.Real):
        return None
    try:
        out = float(value)
    except Exception:  # noqa: BLE001 - hostile __float__
        return None
    return out if math.isfinite(out) else None


def _safe_repr(value) -> str:
    try:
        return repr(value)[:80]
    except Exception:  # noqa: BLE001 - hostile __repr__
        return f"<{type(value).__name__}>"


def assess_entry_friction(*, entry, stop, spread_price=None,
                          spread_points=None, point=None
                          ) -> FrictionAssessment:
    """Assess one proposed entry against the friction bound.

    entry / stop: the proposed order's entry level and defended
    stop (price units).  spread_price: spread as a price distance
    (preferred — the live tick contract).  spread_points + point:
    the points-denominated alternative (bar convention), used only
    when no price spread is supplied; ``point`` is the
    instrument's point size (0.001 for XAUUSDm — supplied by the
    caller from the broker spec live, gold_spec() as fallback).

    Never raises: any input defect is a refusal with the defect
    named in ``detail`` (fail closed).
    """
    entry_f = _finite(entry)
    stop_f = _finite(stop)
    if entry_f is None or stop_f is None \
            or entry_f < _EPSILON_FLOOR \
            or stop_f < _EPSILON_FLOOR \
            or entry_f > 1e7 or stop_f > 1e7:
        # Magnitude too (size4c): entry=1e308/stop=9e307 with a
        # 1.0 spread passed at ratio ~0 — corrupt prices are not
        # a measurable entry (same 1e7 bound as the executor).
        return FrictionAssessment(
            refused=True,
            detail="friction gate: entry/stop not measurable "
                   f"(entry={_safe_repr(entry)}, "
                   f"stop={_safe_repr(stop)}) — fail "
                   "closed, no order")
    stop_distance = abs(entry_f - stop_f)
    if stop_distance <= 0:
        return FrictionAssessment(
            refused=True, stop_distance=stop_distance,
            detail="friction gate: stop distance is zero "
                   f"(entry {entry_f}, stop {stop_f}) — no risk "
                   "distance to measure friction against, no order")
    if stop_distance > entry_f * _DIST_MAX_REL:
        return FrictionAssessment(
            refused=True, stop_distance=stop_distance,
            detail="friction gate: stop distance "
                   f"{stop_distance:.2f} beyond half the entry "
                   f"price {entry_f:.2f} — corrupt geometry, "
                   "no order")
    # Supplied-but-unreadable is NOT absent (exec3): a NaN/inf/str
    # spread_price previously fell through to the points fallback
    # and passed on a stale points column.  The points path is
    # used only when no price spread was supplied at all (None).
    if spread_price is not None:
        spread = _finite(spread_price)
        spread_src = "price"
        if spread is None:
            return FrictionAssessment(
                refused=True, stop_distance=stop_distance,
                detail="friction gate: supplied spread_price not "
                       f"measurable ({_safe_repr(spread_price)}) — fail "
                       "closed, no order, no points fallback")
    else:
        pts = _finite(spread_points)
        pt = _finite(point)
        # Unit sanity (size4c): point=1e-12 turned a 240-point
        # spread into 2.4e-10; point=1e308 x points=1e-308
        # minted a plausible spread from two corrupt units.
        # Exec6c: a point size beyond 0.1% of entry is a unit
        # fiction (point=1.0 on a 100 entry minted the spread).
        if pts is not None and pt is not None \
                and 0 <= pts <= 1e7 and 1e-8 <= pt <= 1.0 \
                and pt <= max(entry_f * 0.001, _EPSILON_FLOOR):
            spread = pts * pt
            spread_src = f"points {pts:g} x point {pt:g}"
            if not math.isfinite(spread):
                # points x point overflowed (1e308 x 1e308): the
                # assessment fields are journaled — finite or
                # absent, never inf (exec3).
                return FrictionAssessment(
                    refused=True, stop_distance=stop_distance,
                    detail="friction gate: spread overflow "
                           f"(points {pts:g} x point {pt:g}) — "
                           "fail closed, no order")
        else:
            return FrictionAssessment(
                refused=True, stop_distance=stop_distance,
                detail="friction gate: spread not measurable "
                       f"(spread_price={_safe_repr(spread_price)}, "
                       f"spread_points={_safe_repr(spread_points)}, "
                       f"point={_safe_repr(point)}) — fail closed, "
                       "no order")
    if spread <= 0:
        # Zero spread is not a measured cost — it is a stale or
        # locked quote (or a points column that never filled);
        # reading it as ratio 0.0 passed every entry free
        # (risk/sizing lane 2026-12-13).
        return FrictionAssessment(
            refused=True, stop_distance=stop_distance,
            spread_price=spread,
            detail=f"friction gate: non-positive spread ({spread}) "
                   "— crossed/invalid/unmeasured quote, no order")
    if spread > entry_f * _DIST_MAX_REL:
        return FrictionAssessment(
            refused=True, stop_distance=stop_distance,
            spread_price=spread,
            detail=f"friction gate: spread {spread:.2f} beyond "
                   f"half the entry price {entry_f:.2f} — "
                   "corrupt quote, no order")
    ratio = spread / stop_distance
    if not math.isfinite(ratio) or ratio > FRICTION_RATIO_LIMIT:
        # Ratio overflow (huge spread, denormal stop distance):
        # refused, with ratio absent — journaled fields are
        # finite or None, never inf (exec3).
        return FrictionAssessment(
            refused=True, spread_price=spread,
            stop_distance=stop_distance,
            ratio=ratio if math.isfinite(ratio) else None,
            detail=f"friction gate: spread {spread:.2f} "
                   f"({spread_src}) / stop distance "
                   f"{stop_distance:.2f} = "
                   f"{ratio:.3f} > "
                   f"{FRICTION_RATIO_LIMIT:.2f} — entry refused, "
                   "setup stays alive for reevaluation")
    # Epsilon floors (size4c): ratio alone admits an epsilon
    # stop against an epsilon spread (stop 1e-7 / spread 1e-10
    # passed at ratio 0.001 — R and lots inflate off a stop
    # inside the quote precision), and a forged 0.001 spread
    # against a 0.02 stop.  1e-5 of entry is 0.037 on gold:
    # below the real ~0.20+ spread and any real stop, above
    # quote-precision junk, and it scales by instrument price.
    _floor = max(entry_f * 1e-5, _EPSILON_FLOOR)
    if stop_distance < _floor or spread < _floor \
            or stop_distance <= max(entry_f * 1e-5, _PASS_FLOOR) \
            or spread <= _PASS_SPREAD_FLOOR:
        return FrictionAssessment(
            refused=True, spread_price=spread,
            stop_distance=stop_distance, ratio=ratio,
            detail=f"friction gate: epsilon geometry (spread "
                   f"{spread:g}, stop distance "
                   f"{stop_distance:g}, floor {_floor:g} = max(1e-5 "
                   "of entry, 1e-4)) — unmeasurable cost/risk, "
                   "no order")
    return FrictionAssessment(
        refused=False, spread_price=spread,
        stop_distance=stop_distance, ratio=ratio,
        detail=f"friction ok: spread {spread:.2f} ({spread_src}) "
               f"/ stop {stop_distance:.2f} = {ratio:.3f} <= "
               f"{FRICTION_RATIO_LIMIT:.2f}")
