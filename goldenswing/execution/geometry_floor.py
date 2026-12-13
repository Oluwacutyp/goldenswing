"""Minimum trade-geometry floor (stop/target distance).

A HARD refusal at decision time: a setup whose invalidation
(stop) or target fits inside normal bar noise must never become
a TAKE.  This is a fact about the trade's geometry relative to
the market's own movement — it sits OUTSIDE any judgment or
scoring (no score, floor, regime or bias reading can override
or be overridden by it), exactly like the entry friction gate
(``friction_gate.py``), and it runs BEFORE the signal is
accepted, alerted or ordered — not only in the order path.

Why this exists (live signal 2026-12-11 15:15 UTC, inversion
M15, LONG entry 3683.44 / invalidation 3682.53 / target
3689.64): the invalidation sat 0.91 points from entry — 0.07x
the playbook ATR (~12.9) — and the target 6.20 points away,
0.48x ATR.  The whole trade, stop to target, spanned ~7
points, less than half of one normal M15 bar's range.  The
6.80R the alert showed was an artifact of dividing the target
by the tiny invalidation distance; the real broker-stop R was
1.5R.  Nothing measured the invalidation distance: the
asymmetry floor is evidence-only, and the friction gate
measures spread against the BUFFERED broker stop
(invalidation + 0.25 ATR buffer), so the buffer alone
guarantees a pass — with the measured $0.24 median spread
and ATR ~13 the minimum possible friction ratio is ~0.08, under the 0.10
limit, however thin the invalidation.  The gate is
structurally blind to thin invalidations.  This floor is
the missing measurement.

Floors (all in units of the signal's own ATR — the ATR the
playbook used to build the setup, never an absolute price
distance, so the floor scales with the market's own
volatility):

- invalidation distance >= 0.30x ATR: declared measurement
  2026-12-12 (scripts/invfloor_variants.py, real export,
  context+score population, target floor fixed 1.00): floors
  0.40/0.35/0.30 all beat 0.50 on expectancy and total R with
  both halves positive and the admitted population positive in
  both halves; loosest passing floor 0.30 wired (exp +0.234
  vs +0.219, total 837.7R vs 749.3R, admitted n=166 +0.533R).
  Below 0.30 stays refused: that bucket measured catastrophic
  (-0.872R).  Producer-side floor-aware selection
  (playbooks/common.py) keeps its 0.50 selection — loosening
  generation was not measured, only admission was.
- target distance >= 1.00x ATR: the target must be at least
  one full normal bar's range away.  A target inside one bar
  is noise — the trade must need real movement, not one bar's
  breathing.  Measured on the same export: target/ATR p10
  0.453, median 0.843, p90 1.757.  The live signal was 0.481.
  Together the two floors keep 831/2670 (31.1%) of inversion
  setups on the real export — the ones with real geometry.
- stop-to-target range: implied, not a third check.  Range =
  invalidation distance + target distance >= 0.30 + 1.00 =
  1.30x ATR by construction.  R-multiples are deliberately NOT the floor: R is
  meaningless when the stop itself is tiny (the live signal's
  6.80R was exactly that artifact).

The spread side is NOT duplicated here: the entry friction
gate (spread / broker stop <= 0.10, live spread) is called
at decision time too, next to this floor, by the runner —
one mechanism, one place.  This helper is pure geometry.

Fail closed: missing, non-finite or non-positive ATR, entry
or invalidation, a degenerate (zero / wrong-side)
invalidation or target, refuses the entry (no crash, no
order) — an unmeasurable geometry is not a free pass.  A
signal with NO declared target skips the target check (an
open-ended runner has no target to measure) but still faces
the invalidation floor.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

# Declared-measurement floor 2026-12-12 (see module docstring).
MIN_INVALIDATION_ATR = 0.30
# The target must be at least one full normal bar's range away.
MIN_TARGET_ATR = 1.00

# Dedicated reason code (funnel taxonomy category 3 — invalid
# trade geometry; see execution/funnel.py).
GEOMETRY_REASON_CODE = "risk.geometry"


@dataclass(frozen=True)
class GeometryAssessment:
    """One floor reading.  ``refused`` is the verdict; the
    measured fields are what gets journaled — a refusal
    without its measurements is not auditable."""

    refused: bool
    inv_distance: float | None = None
    tgt_distance: float | None = None
    range_distance: float | None = None
    atr: float | None = None
    inv_x: float | None = None
    tgt_x: float | None = None
    range_x: float | None = None
    detail: str = ""

    @property
    def reason_code(self) -> str | None:
        return GEOMETRY_REASON_CODE if self.refused else None


def _finite(value) -> float | None:
    """float(value) when it is a real, finite number, else None."""
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _nearest_target(targets, entry: float, direction: int):
    """(nearest target ahead, any declared) — the floor measures
    the NEAREST declared target in the trade direction, never
    targets[0]: producers do not guarantee ordering, and a far
    first target must not pass a nearest target inside noise
    (audit 2026-12-12).  None ahead + declared = every target
    is wrong-side."""
    if targets is None:
        return None, False
    try:
        seq = list(targets)
    except TypeError:
        seq = [targets]
    vals = [v for v in (_finite(t) for t in seq) if v is not None]
    if not vals:
        return None, False
    ahead = [v for v in vals if (v - entry) * direction > 0]
    if not ahead:
        return None, True
    return min(ahead, key=lambda v: (v - entry) * direction), True


def assess_geometry(*, entry, invalidation, targets=None,
                    direction, atr) -> GeometryAssessment:
    """Assess one proposed setup's geometry against the floor.

    entry / invalidation: the proposed entry level and the
    structural invalidation (price units).  targets: the
    declared target price(s) — first target used, None/empty
    means no declared target (target check skipped, not
    failed).  direction: +1 long / -1 short.  atr: the
    signal's own ATR at the bar (price units).

    Never raises: any input defect is a refusal with the defect
    named in ``detail`` (fail closed).
    """
    entry_f = _finite(entry)
    inv_f = _finite(invalidation)
    atr_f = _finite(atr)
    try:
        d = int(direction)
    except (TypeError, ValueError):
        d = 0
    if entry_f is None or inv_f is None or atr_f is None or d not in (1, -1):
        return GeometryAssessment(
            refused=True, atr=atr_f,
            detail="geometry floor: entry/invalidation/atr/direction "
                   f"not measurable (entry={entry!r}, "
                   f"invalidation={invalidation!r}, atr={atr!r}, "
                   f"direction={direction!r}) — fail closed, no order")
    if atr_f <= 0:
        return GeometryAssessment(
            refused=True, atr=atr_f,
            detail=f"geometry floor: ATR not positive ({atr_f}) — "
                   "no volatility unit to measure geometry "
                   "against, no order")
    inv_signed = (entry_f - inv_f) * d
    if inv_signed <= 0:
        return GeometryAssessment(
            refused=True, atr=atr_f, inv_distance=inv_signed,
            detail="geometry floor: invalidation is on the wrong "
                   f"side (entry {entry_f}, invalidation {inv_f}, "
                   f"direction {d:+d}) — the thesis is already "
                   "dead, no order")
    inv_x = inv_signed / atr_f
    if inv_x < MIN_INVALIDATION_ATR:
        # Measure the target leg too: the refusal record must
        # carry BOTH numbers that refused it (invalidation/ATR
        # and target/ATR vs their floors), not only the leg
        # that tripped first.
        _tgt_f, _declared = _nearest_target(targets, entry_f, d)
        _tgt_signed = ((_tgt_f - entry_f) * d
                       if _tgt_f is not None else None)
        return GeometryAssessment(
            refused=True, atr=atr_f, inv_distance=inv_signed,
            inv_x=inv_x, tgt_distance=_tgt_signed,
            tgt_x=(_tgt_signed / atr_f
                   if _tgt_signed is not None else None),
            range_distance=(inv_signed + _tgt_signed
                            if _tgt_signed is not None else None),
            range_x=(inv_x + _tgt_signed / atr_f
                     if _tgt_signed is not None else None),
            detail=f"geometry floor: invalidation distance "
                   f"{inv_signed:.2f} = {inv_x:.2f}x ATR < "
                   f"{MIN_INVALIDATION_ATR:.2f}x ATR — the stop "
                   "fits inside noise, no order")
    tgt_f, _declared = _nearest_target(targets, entry_f, d)
    if tgt_f is None and not _declared:
        return GeometryAssessment(
            refused=False, atr=atr_f, inv_distance=inv_signed,
            inv_x=inv_x, range_distance=inv_signed,
            range_x=inv_x,
            detail=f"geometry ok: invalidation {inv_signed:.2f} "
                   f"= {inv_x:.2f}x ATR >= "
                   f"{MIN_INVALIDATION_ATR:.2f}x ATR; no declared "
                   "target (target check skipped)")
    if tgt_f is None:
        return GeometryAssessment(
            refused=True, atr=atr_f, inv_distance=inv_signed,
            inv_x=inv_x,
            detail="geometry floor: target does not pay in the "
                   f"trade direction (entry {entry_f}, direction "
                   f"{d:+d}) — no order")
    tgt_signed = (tgt_f - entry_f) * d
    tgt_x = tgt_signed / atr_f
    range_x = inv_x + tgt_x
    if tgt_x < MIN_TARGET_ATR:
        return GeometryAssessment(
            refused=True, atr=atr_f, inv_distance=inv_signed,
            inv_x=inv_x, tgt_distance=tgt_signed, tgt_x=tgt_x,
            range_distance=inv_signed + tgt_signed,
            range_x=range_x,
            detail=f"geometry floor: target distance "
                   f"{tgt_signed:.2f} = {tgt_x:.2f}x ATR < "
                   f"{MIN_TARGET_ATR:.2f}x ATR — the target fits "
                   "inside noise, no order")
    return GeometryAssessment(
        refused=False, atr=atr_f, inv_distance=inv_signed,
        inv_x=inv_x, tgt_distance=tgt_signed, tgt_x=tgt_x,
        range_distance=inv_signed + tgt_signed, range_x=range_x,
        detail=f"geometry ok: invalidation {inv_signed:.2f} = "
               f"{inv_x:.2f}x ATR >= {MIN_INVALIDATION_ATR:.2f}x "
               f"ATR; target {tgt_signed:.2f} = {tgt_x:.2f}x ATR "
               f">= {MIN_TARGET_ATR:.2f}x ATR; range "
               f"{range_x:.2f}x ATR")


def _x_text(value) -> str:
    return f"{value:.2f}x ATR" if value is not None else "not measured"


def floor_verdict_line(geo: GeometryAssessment) -> str:
    """The floor verdict in plain words, verdict first.

    One line a non-technical reader can act on: what was
    decided, the two measured legs against their floors, and
    the reason code.  Numbers are the assessment's own — an
    unmeasured leg says so, never a fabricated figure.
    """
    legs = (
        f"invalidation {_x_text(geo.inv_x)} "
        f"(floor {MIN_INVALIDATION_ATR:.2f}x ATR), "
        f"target {_x_text(geo.tgt_x)} "
        f"(floor {MIN_TARGET_ATR:.2f}x ATR)")
    if geo.refused:
        return (f"Refused — geometry floor: {legs}; the "
                f"stop/target fits inside normal bar noise, "
                f"no order ({GEOMETRY_REASON_CODE}). "
                f"{geo.detail}")
    return f"Geometry floor passed: {legs}."


def floor_verdict_block(geo: GeometryAssessment) -> dict:
    """The structured floor verdict that rides every record
    kind a floor refusal can land on (signal, evaluation,
    candidate): reason code, plain-words line, and the
    numbers that refused it — invalidation/ATR and
    target/ATR against their floors."""
    return {
        "reason_code": geo.reason_code,
        "verdict": "refused" if geo.refused else "passed",
        "line": floor_verdict_line(geo),
        "detail": geo.detail,
        "atr": geo.atr,
        "invalidation_distance": geo.inv_distance,
        "target_distance": geo.tgt_distance,
        "range_distance": geo.range_distance,
        "invalidation_atr": geo.inv_x,
        "target_atr": geo.tgt_x,
        "range_atr": geo.range_x,
        "floors": {"invalidation_atr": MIN_INVALIDATION_ATR,
                   "target_atr": MIN_TARGET_ATR},
    }
