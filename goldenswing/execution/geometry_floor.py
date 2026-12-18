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

import array
import itertools
import math
import numbers
import re
from collections import deque
from dataclasses import dataclass
from fractions import Fraction

# Geo8: constants exported for readers; judgment reads the
# invariant literals, never these mutable globals — a target
# generator rebound MIN_TARGET_ATR mid-read and passed a
# target inside noise.
# Declared-measurement floor 2026-12-12 (see module docstring).
MIN_INVALIDATION_ATR = 0.30
# The target must be at least one full normal bar's range away.
MIN_TARGET_ATR = 1.00

# Dedicated reason code (funnel taxonomy category 3 — invalid
# trade geometry; see execution/funnel.py).
GEOMETRY_REASON_CODE = "risk.geometry"

# Price/ATR magnitude envelope (order4a): the executor's
# [_PRICE_MIN, 1e7] — entry 10000001 / target 1e308 passed
# the floor on ratio arithmetic alone.
_PRICE_MIN = 1e-4
# Exec5 post-init pass floor (gold scale, cf friction gate).
_PASS_MIN = 0.037
_PRICE_MAX = 1e7
# Declared-target bound: 100 rungs passed; a ladder is short.
_MAX_TARGETS = 64
# Geo5 envelope: distances beyond half the entry price, an ATR
# beyond half the entry, or a leg beyond 100x ATR are corrupt
# geometry (a 1e7 target passed at 768946x ATR; a stop at 1.0
# on gold passed at 284x ATR) — ratio floors alone mint them.
_DIST_MAX_REL = 0.5
_X_MAX = 100.0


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

    def __post_init__(self):
        # Forged gate result (order4a, friction shape):
        # GeometryAssessment(refused=False) with no/epsilon/
        # below-floor measurements read as a pass at every
        # consumer checking .refused, and refused=0/"false"
        # was not the exact bool the contract promises.  A
        # pass must carry consistent measurements at/above
        # both floors; anything else is a refusal.  A
        # refusal's journaled fields are finite-or-absent.
        # Exact type only (geo6): a subclass with a flipping
        # refused property validated as a refusal and read as
        # a pass.  Fields normalize from the stored dict.
        # Geo8: exact type via __bases__, not the module
        # global — the global may be rebound mid-judgment
        # (checkpoint construction must still validate).
        if type(self).__bases__ != (object,):
            raise TypeError(
                "GeometryAssessment is exact-type: a subclass "
                "verdict is not a floor reading")
        # dict.get/__setitem__, never stored.get (geo7): a
        # lying dict subclass installed as __dict__
        # claims a pass its stored content denies.
        stored = object.__getattribute__(self, "__dict__")
        for name in ("inv_distance", "tgt_distance",
                     "range_distance", "atr", "inv_x", "tgt_x",
                     "range_x"):
            dict.__setitem__(stored, name,
                             _finite(dict.get(stored, name)))
        detail = dict.get(stored, "detail")
        dict.__setitem__(
            stored, "detail",
            _scrub_text(str.__str__(detail))[:500]
            if isinstance(detail, str) else "")
        if dict.get(stored, "refused") is not True \
                and not _pass_consistent(stored):
            dict.__setitem__(stored, "refused", True)
            if not dict.get(stored, "detail"):
                dict.__setitem__(stored, "detail",
                                 "geometry floor: inconsistent/"
                                 "forged assessment — fail "
                                 "closed, no order")

    def __getattribute__(self, name):
        # Verdict reads as stored + consistent (geo6):
        # mutating refused to False (or one measurement into
        # inconsistency) after construction never reads as a
        # pass; measurements read as plain stored floats.
        if name in ("refused", "inv_distance", "tgt_distance",
                    "range_distance", "atr", "inv_x", "tgt_x",
                    "range_x", "detail"):
            stored = object.__getattribute__(self, "__dict__")
            if name == "refused":
                return dict.get(stored, "refused") is not False \
                    or not _pass_consistent(stored)
            if name == "detail":
                detail = dict.get(stored, "detail")
                return _scrub_text(str.__str__(detail))[:500] \
                    if isinstance(detail, str) else ""
            return _finite(dict.get(stored, name))
        return object.__getattribute__(self, name)

    @property
    def reason_code(self) -> str | None:
        return "risk.geometry" if self.refused is True else None


def _pass_consistent(stored: dict) -> bool:
    """A stored pass carries consistent measurements at/above
    both floors.  Geo6: tolerance is float noise only, and
    the DISTANCES themselves must clear the floors — a true
    invalidation leg below 0.30x ATR with a claimed inv_x
    inside the old 1e-6 window is a refusal."""
    atr = _finite(dict.get(stored, "atr"))
    inv_d = _finite(dict.get(stored, "inv_distance"))
    inv_x = _finite(dict.get(stored, "inv_x"))
    tgt_d = _finite(dict.get(stored, "tgt_distance"))
    tgt_x = _finite(dict.get(stored, "tgt_x"))
    rng_d = _finite(dict.get(stored, "range_distance"))
    rng_x = _finite(dict.get(stored, "range_x"))
    if dict.get(stored, "refused") is not False or atr is None \
            or not 0.037 < atr <= 1e7 \
            or inv_d is None or inv_x is None \
            or inv_x < 0.30 \
            or inv_d < 0.30 * atr * (1 - 1e-12) \
            or not 0.037 < inv_d <= 1e7 \
            or inv_x > 100.0 \
            or abs(inv_x - inv_d / atr) > 1e-12 * max(1.0, inv_x):
        return False
    if tgt_d is None and tgt_x is None:
        # No declared target: range is the invalidation leg.
        return rng_d is not None and rng_x is not None \
            and rng_x <= 100.0 \
            and abs(rng_d - inv_d) <= 1e-12 * max(1.0, inv_d) \
            and abs(rng_x - inv_x) <= 1e-12 * max(1.0, inv_x)
    return tgt_d is not None and tgt_x is not None \
        and tgt_x >= 1.00 \
        and tgt_d >= 1.00 * atr * (1 - 1e-12) \
        and 0.037 < tgt_d <= 1e7 \
        and tgt_x <= 100.0 \
        and abs(tgt_x - tgt_d / atr) <= 1e-12 * max(1.0, tgt_x) \
        and rng_d is not None and rng_x is not None \
        and rng_x <= 2 * 100.0 \
        and abs(rng_d - (inv_d + tgt_d)) \
        <= 1e-12 * max(1.0, rng_d) \
        and abs(rng_x - (inv_x + tgt_x)) \
        <= 1e-12 * max(1.0, rng_x)


_SECRET_RE = re.compile(
    r"(?i)(?:sk-[A-Za-z0-9_-]{8,}|bearer\s+\S+|"
    r"(?:api[_-]?key|token|secret|password|passwd)\s*[:=]\s*\S+|"
    r"\b[A-Fa-f0-9]{32,}\b|\b[A-Za-z0-9_+/=-]{40,}\b)")


def _scrub_text(text: str) -> str:
    """Secret-shaped substrings never ride a journaled
    reason/detail/label (geo9): a forged detail or extension
    source carrying a credential shape is redacted, the
    verdict itself unchanged."""
    return _SECRET_RE.sub("[redacted]", text)


def _num_text(value: float, places: int = 2,
              boundary: float | None = None,
              exact: bool = False) -> str:
    """Boundary-honest rendering (geo9): 1.4999R must not
    print as 1.50R beside a 1.50R floor, and a sub-cent
    price must not print as the floor price.  Values whose
    short form does not dress across the boundary keep it;
    dressed values print the deciding precision."""
    dressed = boundary is not None \
        and round(value, places) == round(boundary, places) \
        and abs(value - boundary) > 1e-12
    sub_cent = exact and abs(value * 100
                             - round(value * 100)) > 1e-6
    if not dressed and not sub_cent:
        return f"{value:.{places}f}"
    text = f"{value:.10f}".rstrip("0")
    if "." in text:
        whole, frac = text.split(".")
        text = whole + "." + frac.ljust(places, "0")
    return text

def _finite(value) -> float | None:
    """float(value) when it is a real, finite number, else None.

    Bool is not a price (True == 1.0 minted a 1.0 entry) and a
    numeric string is a corrupt shape, not a producer price.
    Geo6: judged on the STORED value — a float/int/Fraction/
    numpy subclass claiming a tame ATR/target while storing
    another converts through the base class; a custom
    ``numbers.Real`` registration has no stored value and is
    refused, its ``__float__`` never invoked."""
    if isinstance(value, bool) \
            or not isinstance(value, numbers.Real):
        return None
    try:
        if isinstance(value, float):
            out = float.__float__(value)
        elif isinstance(value, int):
            out = float(int.__int__(value))
        elif isinstance(value, Fraction):
            out = Fraction.__float__(value)
        else:
            out = None
            for base in type(value).__mro__[1:]:
                if base.__module__ == "numpy" \
                        and base.__name__ == "generic":
                    out = base.__dict__["__float__"](value)
                    break
            if out is None:
                return None
    except Exception:  # noqa: BLE001 - hostile conversion
        return None
    return out if math.isfinite(out) else None


def _price(value) -> float | None:
    out = _finite(value)
    return out if out is not None \
        and 1e-4 <= out <= 1e7 else None


def _safe_repr(value) -> str:
    # Exact plain types only (geo6): a subclass repr claims
    # whatever it wants journaled; name the type instead.
    if type(value) is str:
        return repr(_scrub_text(value))[:80]
    if type(value) in (int, float, bool, type(None)):
        return repr(value)[:80]
    return f"<{type(value).__name__}>"


def _direction(value) -> int:
    """Exactly +1/-1 on the stored value; True/1.9/"1"/2 and a
    lying int subclass are corrupt, never believed."""
    out = _finite(value)
    if out == 1.0:
        return 1
    if out == -1.0:
        return -1
    return 0


def _stored_iter(values):
    """Iterator over a stored container's own items, read
    through the base class — or None when ``values`` is not a
    stored container (geo7: deque/array/ndarray subclasses
    judged on stored items, never a lying ``__iter__``; a
    masked array reads through the masked base)."""
    for kind in (list, tuple, frozenset, set, deque,
                 array.array):
        if isinstance(values, kind):
            return kind.__iter__(values)
    masked = None
    for base in type(values).__mro__:
        if base.__module__.startswith("numpy.ma") \
                and base.__name__ == "MaskedArray":
            masked = base
            break
        if base.__module__ == "numpy" \
                and base.__name__ == "ndarray":
            return (masked or base).__iter__(values)
    return None


def _nearest_target(targets, entry: float, direction: int):
    """(nearest target ahead, declared state) — the floor measures
    the NEAREST declared target in the trade direction, never
    targets[0]: producers do not guarantee ordering, and a far
    first target must not pass a nearest target inside noise
    (audit 2026-12-12).  State is "none" (no declared target —
    target check skipped), "ok", "wrong_side" (a declared rung
    at/behind entry — corrupt geometry, a far rung must not
    mask it), or "corrupt" (a declared rung that is not a
    positive finite price — NaN/inf/junk must refuse, never
    read as "no target" and skip the check)."""
    if targets is None:
        return None, "none"
    # Bytes-like containers iterate byte values, not prices
    # (geo7); a string iterates characters, a dict labels.
    if isinstance(targets, (str, bytes, bytearray, dict,
                               memoryview)):
        return None, "corrupt"
    try:
        # Cap consumption: read at most cap+1 — an unbounded
        # iterable must not drain to prove it is over.  A
        # stored-container subclass is read through the base
        # iterator (geo6/7): stored targets, never a lying
        # ``__iter__`` claiming a far rung.
        it = _stored_iter(targets)
        if it is None:
            it = iter(targets)
        seq = list(itertools.islice(it, 64 + 1))
    except TypeError:
        seq = [targets]
    except Exception:  # noqa: BLE001 - hostile iterable
        return None, "corrupt"
    if len(seq) > 64:
        return None, "corrupt"
    if not seq:
        return None, "none"
    vals = [_price(t) for t in seq]
    if any(v is None for v in vals):
        return None, "corrupt"
    if any((v - entry) * direction <= 0 for v in vals):
        return None, "wrong_side"
    if any((v - entry) * direction > entry * 0.5
           for v in vals):
        return None, "envelope"
    return min(vals, key=lambda v: (v - entry) * direction), "ok"


def _machinery_snapshot():
    """Identity snapshot of the judging machinery (geo8,
    shared_mechanisms shape): a target-generator callback
    replacing a helper or the result class mid-judgment
    fails closed.  The checker closure captures the
    snapshot, so replacing this function changes nothing."""
    names = (
        "_finite", "_scrub_text", "_num_text", "_price",
        "_safe_repr", "_direction",
        "_stored_iter", "_nearest_target", "_clean",
        "_x_text", "_revalidated", "_pass_consistent",
        "_machinery_snapshot", "GeometryAssessment",
        "assess_geometry", "floor_verdict_line",
        "floor_verdict_block",
    )
    module_globals = globals()
    snapshot = tuple(module_globals.get(name) for name in names)

    def unchanged() -> bool:
        return tuple(module_globals.get(name)
                     for name in names) == snapshot

    return unchanged


def assess_geometry(*, entry, invalidation, targets=None,
                    direction, atr) -> GeometryAssessment:
    """Assess one proposed setup's geometry against the floor.

    entry / invalidation: the proposed entry level and the
    structural invalidation (price units).  targets: the
    declared target price(s) — nearest ahead measured, None/empty
    means no declared target (target check skipped, not
    failed).  direction: +1 long / -1 short.  atr: the
    signal's own ATR at the bar (price units).

    Never raises: any input defect is a refusal with the defect
    named in ``detail`` (fail closed).
    """
    unchanged = _machinery_snapshot()
    _Geo = GeometryAssessment
    entry_f = _price(entry)
    inv_f = _price(invalidation)
    atr_f = _finite(atr)
    d = _direction(direction)
    if entry_f is None or inv_f is None or atr_f is None or d == 0 \
            or atr_f > 1e7:
        return _Geo(
            refused=True, atr=atr_f,
            detail="geometry floor: entry/invalidation/atr/direction "
                   f"not measurable (entry={_safe_repr(entry)}, "
                   f"invalidation={_safe_repr(invalidation)}, "
                   f"atr={_safe_repr(atr)}, "
                   f"direction={_safe_repr(direction)}) — fail "
                   "closed, no order")
    if atr_f <= 0:
        return _Geo(
            refused=True, atr=atr_f,
            detail=f"geometry floor: ATR not positive ({atr_f}) — "
                   "no volatility unit to measure geometry "
                   "against, no order")
    if atr_f > entry_f * 0.5:
        return _Geo(
            refused=True, atr=atr_f,
            detail=f"geometry floor: ATR {atr_f:g} beyond half "
                   f"the entry price {entry_f:g} — corrupt "
                   "volatility unit, no order")
    if atr_f <= 0.037 or atr_f <= entry_f * 1e-5:
        # Epsilon ATR (order4a, friction shape): atr=1e-12
        # against a 10-point stop minted inv_x=1e13 and
        # passed — the volatility unit itself inside quote
        # precision measures nothing.  Relative floor like
        # the friction gate (1e-5 of entry = 0.037 on gold).
        return _Geo(
            refused=True, atr=atr_f,
            detail=f"geometry floor: epsilon ATR ({atr_f:g} vs "
                   f"entry {entry_f:g}) — no measurable "
                   "volatility unit, no order")
    inv_signed = (entry_f - inv_f) * d
    if not math.isfinite(inv_signed):
        return _Geo(
            refused=True, atr=atr_f,
            detail="geometry floor: invalidation distance is not "
                   "finite — unmeasurable geometry, no order")
    if inv_signed <= 0:
        return _Geo(
            refused=True, atr=atr_f, inv_distance=inv_signed,
            detail="geometry floor: invalidation is on the wrong "
                   f"side (entry {entry_f}, invalidation {inv_f}, "
                   f"direction {d:+d}) — the thesis is already "
                   "dead, no order")
    if inv_signed > entry_f * 0.5:
        return _Geo(
            refused=True, atr=atr_f, inv_distance=inv_signed,
            detail="geometry floor: invalidation distance "
                   f"{inv_signed:.2f} beyond half the entry "
                   f"price {entry_f:.2f} — corrupt geometry, "
                   "no order")
    inv_x = inv_signed / atr_f
    tgt_f, declared = _nearest_target(targets, entry_f, d)
    if not unchanged():
        return _Geo(
            refused=True, atr=atr_f,
            detail="geometry floor: judging machinery "
                   "replaced mid-read — fail closed, no order")
    tgt_signed = ((tgt_f - entry_f) * d
                  if tgt_f is not None else None)
    tgt_x = (tgt_signed / atr_f
             if tgt_signed is not None else None)
    range_distance = (inv_signed + tgt_signed
                      if tgt_signed is not None else None)
    range_x = (inv_x + tgt_x if tgt_x is not None else None)
    if not all(math.isfinite(v) for v in
               (inv_x, tgt_x, range_distance, range_x)
               if v is not None):
        return _Geo(
            refused=True, atr=atr_f,
            detail="geometry floor: measured distances are not "
                   "finite — unmeasurable geometry, no order")
    measured = {"atr": atr_f, "inv_distance": inv_signed,
                "inv_x": inv_x, "tgt_distance": tgt_signed,
                "tgt_x": tgt_x, "range_distance": range_distance,
                "range_x": range_x}
    if declared == "envelope":
        return _Geo(
            refused=True, atr=atr_f, inv_distance=inv_signed,
            inv_x=inv_x,
            detail="geometry floor: a declared target is beyond "
                   "half the entry price — corrupt target "
                   "geometry, no order")
    if inv_x > 100.0 or (tgt_x is not None and tgt_x > 100.0):
        return _Geo(
            refused=True, **measured,
            detail="geometry floor: a geometry leg beyond "
                   f"{100.0:.0f}x ATR (invalidation {_num_text(inv_x, boundary=0.30)}x, "
                   f"target {tgt_x}) — corrupt geometry, no order")
    if declared == "corrupt":
        return _Geo(
            refused=True, atr=atr_f, inv_distance=inv_signed,
            inv_x=inv_x,
            detail="geometry floor: a declared target is not a "
                   "positive finite price — corrupt target "
                   "geometry, no order")
    if inv_signed <= 0.037 or (
            tgt_signed is not None
            and 0 < tgt_signed <= 0.037):
        return _Geo(
            refused=True, **measured,
            detail="geometry floor: epsilon stop/target distance "
                   f"(invalidation {inv_signed:g}, target "
                   f"{tgt_signed}) — inside quote precision, "
                   "no order")
    if inv_x < 0.30:
        # The refusal record carries BOTH measured legs, not
        # only the leg that tripped first.
        return _Geo(
            refused=True, **measured,
            detail=f"geometry floor: invalidation distance "
                   f"{_num_text(inv_signed, exact=True)} = {_num_text(inv_x, boundary=0.30)}x ATR < "
                   f"{0.30:.2f}x ATR — the stop "
                   "fits inside noise, no order")
    if declared == "none":
        return _Geo(
            refused=False, atr=atr_f, inv_distance=inv_signed,
            inv_x=inv_x, range_distance=inv_signed,
            range_x=inv_x,
            detail=f"geometry ok: invalidation {_num_text(inv_signed, exact=True)} "
                   f"= {_num_text(inv_x, boundary=0.30)}x ATR >= "
                   f"{0.30:.2f}x ATR; no declared "
                   "target (target check skipped)")
    if declared == "wrong_side":
        return _Geo(
            refused=True, atr=atr_f, inv_distance=inv_signed,
            inv_x=inv_x,
            detail="geometry floor: target does not pay in the "
                   f"trade direction (entry {entry_f}, direction "
                   f"{d:+d}) — no order")
    if tgt_x < 1.00:
        return _Geo(
            refused=True, **measured,
            detail=f"geometry floor: target distance "
                   f"{_num_text(tgt_signed, exact=True)} = {_num_text(tgt_x, boundary=1.00)}x ATR < "
                   f"{1.00:.2f}x ATR — the target fits "
                   "inside noise, no order")
    return _Geo(
        refused=False, **measured,
        detail=f"geometry ok: invalidation {_num_text(inv_signed, exact=True)} = "
               f"{_num_text(inv_x, boundary=0.30)}x ATR >= {0.30:.2f}x "
               f"ATR; target {_num_text(tgt_signed, exact=True)} = {_num_text(tgt_x, boundary=1.00)}x ATR "
               f">= {1.00:.2f}x ATR; range "
               f"{_num_text(range_x)}x ATR")


def _clean(value):
    """Finite float or None — a foreign assessment carrying
    inf/NaN must never print or journal a fabricated figure."""
    out = _finite(value)
    return out


def _x_text(value, boundary=None) -> str:
    out = _clean(value)
    return f"{_num_text(out, boundary=boundary)}x ATR" \
        if out is not None else "not measured"


def _revalidated(geo) -> GeometryAssessment:
    """A foreign / duck-typed / mutated verdict object is not
    a floor reading: only a real GeometryAssessment whose
    measurements re-validate through the constructor may
    read as passed (geo4).  Anything else refuses."""
    if type(geo) is not GeometryAssessment:
        # Exact type (geo6): a subclass overriding attribute
        # access could claim a pass its stored fields deny.
        return GeometryAssessment(
            refused=True,
            detail="geometry floor: foreign verdict object — "
                   "fail closed, no order")
    try:
        stored = object.__getattribute__(geo, "__dict__")
        return GeometryAssessment(
            refused=dict.get(stored, "refused"),
            inv_distance=dict.get(stored, "inv_distance"),
            tgt_distance=dict.get(stored, "tgt_distance"),
            range_distance=dict.get(stored, "range_distance"),
            atr=dict.get(stored, "atr"),
            inv_x=dict.get(stored, "inv_x"), tgt_x=dict.get(stored, "tgt_x"),
            range_x=dict.get(stored, "range_x"),
            detail=dict.get(stored, "detail", ""))
    except Exception:  # noqa: BLE001 - hostile attribute
        return GeometryAssessment(
            refused=True,
            detail="geometry floor: unreadable verdict object "
                   "— fail closed, no order")


def floor_verdict_line(geo: GeometryAssessment) -> str:
    """The floor verdict in plain words, verdict first.

    One line a non-technical reader can act on: what was
    decided, the two measured legs against their floors, and
    the reason code.  Numbers are the assessment's own — an
    unmeasured leg says so, never a fabricated figure.
    """
    geo = _revalidated(geo)
    legs = (
        f"invalidation {_x_text(geo.inv_x, 0.30)} "
        f"(floor {0.30:.2f}x ATR), "
        f"target {_x_text(geo.tgt_x, 1.00)} "
        f"(floor {1.00:.2f}x ATR)")
    if geo.refused is not False:
        detail = geo.detail if isinstance(geo.detail, str) else ""
        return (f"Refused — geometry floor: {legs}; the "
                f"stop/target fits inside normal bar noise, "
                f"no order (risk.geometry). "
                f"{detail}")
    return f"Geometry floor passed: {legs}."


def floor_verdict_block(geo: GeometryAssessment) -> dict:
    """The structured floor verdict that rides every record
    kind a floor refusal can land on (signal, evaluation,
    candidate): reason code, plain-words line, and the
    numbers that refused it — invalidation/ATR and
    target/ATR against their floors."""
    geo = _revalidated(geo)
    return {
        "reason_code": geo.reason_code,
        "verdict": "refused" if geo.refused is not False
                   else "passed",
        "line": floor_verdict_line(geo),
        "detail": geo.detail if isinstance(geo.detail, str)
                   else "",
        "atr": _clean(geo.atr),
        "invalidation_distance": _clean(geo.inv_distance),
        "target_distance": _clean(geo.tgt_distance),
        "range_distance": _clean(geo.range_distance),
        "invalidation_atr": _clean(geo.inv_x),
        "target_atr": _clean(geo.tgt_x),
        "range_atr": _clean(geo.range_x),
        "floors": {"invalidation_atr": 0.30,
                   "target_atr": 1.00},
    }
