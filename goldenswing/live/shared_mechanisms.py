"""Shared strategy mechanisms (Slice S1 of the GoldenSwing REAL
strategy program).

Every family slice needs the same four mechanisms; this module builds
them once, as pure functions, so the families wire into one shape
instead of inventing conflicting copies:

1. R floor — 1.50R net on the ACTUAL fill (the hot_scalp planner's
   shape, generalized).  A setup whose first target pays less does
   not trade at that target: it plans to a further target that
   clears the floor, or it does not trade.
2. TP ladder / runner — one declaration on the signal (TP1/TP2
   prices + fractions + a runner leg), one execution of it (bank
   the fractions at their levels, the runner lives while its
   thesis holds).  The declaration generalizes the narrative
   ladder shape (``live/entry.py``: TP1 +1R, TP2 +2R or the
   opposite structural level, TP3 +3R or the opposite level).
3. Hold-through-pullback policy — the progress/drift stall exits
   YIELD (defer, do not trim/exit) for one window when the
   thesis is intact AND the zone/structure is intact AND price
   has not closed through invalidation.  Never overrides a real
   invalidation, the panic rule, or the broker stop.
4. Re-entry unlock for non-zone setups — a structural anchor the
   setup DOES carry (session range, QM level, coil, value area,
   trendline/structure, or the setup's own invalidation zone)
   in place of ``zone_d``.  Same hunt detection, same
   anchor-intact check, same 2-attempt cap, same journal record
   type as the zone path.
5. Single-geometry rule — the verdict and the order are measured
   on the same executed geometry (actual fill + the playbook's
   levels).  The trigger geometry rides as evidence; the
   executed geometry is marked as the decision geometry.

Pure: no broker I/O, no state, no invented numbers.  1.50R is the
conservative fallback (the hot-scalp standard, owner order
2026-12-07, ticket 646323819) — NOT Paul's/Nina's number; no
record settles one.  Fractions 50/25/25 are the desk's standing
split (``TickConfig.partial_tiers``: 50% at 1R, 25% at 2R, 25%
at 3R).  The 1.0R ladder step is hot_scalp's
``min_ladder_step_r``: consecutive planned targets must sit at
least one risk multiple apart, or they are the same level
re-priced.
"""
from __future__ import annotations

import itertools
import math
import numbers
from dataclasses import dataclass, field

#: The R floor, in net risk multiples on the actual fill.
#: Conservative fallback — the hot-scalp planner standard
#: (``live/hot_scalp.py`` ``min_planned_net_rr``).  Paul's /
#: Nina's records name no R:R number, so the conservative
#: value is taken; never tune it to one trade.
R_FLOOR = 1.50

R_FLOOR_NOTE = (
    "1.50R is the conservative fallback (the hot-scalp planner "
    "standard, owner order 2026-12-07, ticket 646323819) — NOT "
    "Paul's/Nina's number: no record settles one.")

#: Ladder fractions (TP1 / TP2 / runner) — the desk's standing
#: 50/25/25 split (``TickConfig.partial_tiers``).
LADDER_FRACTIONS = (0.50, 0.25, 0.25)

#: Consecutive ladder rungs must sit at least this many risk
#: multiples apart (hot_scalp ``min_ladder_step_r``).
LADDER_MIN_STEP_R = 1.0

#: Extension rescues only a MARGINAL floor miss: the first
#: target must already pay within 0.25R of the floor (owner
#: live 2026-12-14: 1.47R vs 1.50R).  A setup whose own
#: target pays 0.94R (ticket 646323819) is not a near-miss —
#: its thesis target does not pay, and planning it to an
#: unrelated level would trade a different setup.
EXTENSION_MIN_FIRST_R = R_FLOOR - 0.25

#: Price magnitude envelope (geo4): ratio arithmetic alone
#: passed entry/target 1e308; a price outside the executor
#: envelope is corrupt evidence, not a measurement.
_PRICE_MIN = 1e-4
_PRICE_MAX = 1e7
#: Declared-target / extension bound: a ladder is short, and
#: an unbounded iterable must not drain (cap + 1 read).
_MAX_LEVELS = 64
#: Epsilon risk: a stop within this fraction of entry is
#: inside quote precision (geometry_floor's ATR rule shape).
_RISK_REL_MIN = 1e-5
#: An R multiple beyond this is corrupt, not a floor.
_R_MAX = 100.0


def _num(value) -> float | None:
    """Finite real number or None.  Bool is not a price, a
    numeric string is a corrupt shape, and a hostile
    ``__float__`` is never invoked — only a real number
    (int/float/numpy scalar) is a producer number."""
    if isinstance(value, bool) \
            or not isinstance(value, numbers.Real):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) else None


def _price(value) -> float | None:
    out = _num(value)
    return out if out is not None \
        and _PRICE_MIN <= out <= _PRICE_MAX else None


def _direction(value) -> int:
    """Exactly +1/-1; True/1.9/"1" are corrupt, never truncated."""
    if isinstance(value, bool) \
            or not isinstance(value, numbers.Real):
        return 0
    return int(value) if value in (1, -1) else 0


def _bounded_seq(values, cap=_MAX_LEVELS):
    """At most ``cap + 1`` items of an iterable, or None when
    the container is corrupt / hostile / over the cap.  A
    scalar is one item; None is [].  Never drains unbounded."""
    if values is None:
        return []
    if isinstance(values, (str, bytes, dict)):
        return None
    try:
        seq = list(itertools.islice(iter(values), cap + 1))
    except TypeError:
        return [values]
    except Exception:  # noqa: BLE001 - hostile iterable
        return None
    return seq if len(seq) <= cap else None


def _price_list(values) -> list[float] | None:
    """Declared prices as a list, or None when the container or
    any element is corrupt.  A string iterates characters and a
    dict iterates labels — neither is a target list.  A scalar
    price is one declared target.  None/empty is []."""
    seq = _bounded_seq(values)
    if seq is None:
        return None
    out = [_price(v) for v in seq]
    return None if any(v is None for v in out) else out


# ------------------------------------------------------- 1. R floor
def _net_r(*, attainable: float, stop: float, target: float,
           direction: int, spread: float) -> float:
    """Net R of one target, on the hot_scalp planner's math
    (``live/hot_scalp.py`` ``_plan_targets``): risk from the
    attainable entry to the structural stop; the exit
    half-spread comes off the leg's reward."""
    risk = (attainable - stop) * direction
    if not math.isfinite(risk) or risk <= 0:
        return 0.0
    gross = (target - attainable) * direction
    net = (gross - float(spread) / 2.0) / risk
    return net if math.isfinite(net) else 0.0


def _extension_levels(values) -> list[tuple[float, str]]:
    """Real levels beyond the declared targets, with provenance.

    Each entry is ``(price, source)`` or a dict carrying
    ``level``/``target``/``price`` + ``source``.  Corrupt
    entries are dropped, never coerced: a string price, a bool,
    NaN — none is a real level, and an invented extension
    would trade geometry nobody measured.  A level without a
    named source is dropped too: provenance is the point."""
    seq = _bounded_seq(values)
    if seq is None:
        return []
    out: list[tuple[float, str]] = []
    for item in seq:
        if isinstance(item, dict):
            price = _price(item.get("level", item.get(
                "target", item.get("price"))))
            source = item.get("source")
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            price, source = _price(item[0]), item[1]
        else:
            continue
        # Provenance is a named real source family, not any
        # string: the runner stamps census pattern/PD/block
        # levels, structural zones, the opposing zone.
        if price is None or not isinstance(source, str) \
                or len(source) > 128 or not source.strip() \
                .lower().startswith(
                    ("census", "structural zone",
                     "opposing structural zone")):
            continue
        out.append((price, source.strip()))
    return out


def assess_r_floor(*, entry_fill: float, stop: float, direction: int,
                   targets, spread: float = 0.0,
                   floor: float = R_FLOOR,
                   extension_levels=()) -> dict:
    """The shared R-floor gate, on the ACTUAL fill.

    ``entry_fill`` is the fill reference price (the tick mid
    for a market order, the pending level for a limit/stop —
    the price the trade actually happens at, never the zone
    midpoint or the next bar's open).  ``stop`` is the
    playbook's structural stop (its invalidation — the
    hot_scalp planner measures risk from the structural stop,
    and the ticket-646323819 proof (0.94R on stop 3786.0) is
    priced that way).  ``spread`` is the live spread in price
    units (0.0 when unmeasured — the attainable entry then
    equals the fill reference).

    Returns ``{"decision", "first_target", "first_net_r",
    "planned_target", "planned_net_r", "reason"}`` where
    ``decision`` is one of:

    - ``"trade"`` — the first target ahead clears the floor;
    - ``"plan_further"`` — the first target is below the floor
      but a further target clears it (``planned_target`` is the
      first clearing target — the trade plans to it, not to the
      sub-floor first target);
    - ``"refuse"`` — no target ahead clears the floor;
    ``extension_levels`` are real measured levels beyond the
    declared targets (structure / census pattern targets /
    zone levels, each with its source named — owner live
    2026-12-14: first target 3664.44 paid 1.47R and refused
    while the same card's census head_shoulders target
    3659.45 sat unused).  When no declared target clears,
    the nearest extension level beyond the first target that
    clears the floor becomes the planned target
    (``plan_further`` with ``extension_source`` named) —
    the floor itself never moves, and no level is invented;
    - ``"unassessed"`` — no target lies ahead at all, so the
      floor cannot be measured (the caller journals it and
      proceeds — the family slices close this by declaring
      targets; the gate refuses only what it can measure).
    """
    fill = _price(entry_fill)
    stop_f = _price(stop)
    spread_f = 0.0 if spread is None else _num(spread)
    floor_f = _num(floor)
    d = _direction(direction)
    refuse = {"decision": "refuse", "first_target": None,
              "first_net_r": 0.0, "planned_target": None,
              "planned_net_r": 0.0}
    if fill is None or stop_f is None or d == 0:
        return {**refuse,
                "reason": "r_floor: entry/stop/direction unreadable "
                          "— cannot measure the floor"}
    if spread_f is None or spread_f < 0 \
            or spread_f > _PRICE_MAX or spread_f > fill:
        return {**refuse,
                "reason": "r_floor: spread is not a finite "
                          "non-negative price distance — cannot "
                          "measure the floor"}
    if floor_f is None or floor_f <= 0 or floor_f > _R_MAX:
        return {**refuse,
                "reason": "r_floor: floor is not a finite positive "
                          "R multiple — a corrupt floor never "
                          "disables the gate"}
    # The attainable entry: the executable side of the quote
    # (ask for a long, bid for a short) — the spread/slippage
    # between the mid reference and the fill is paid there.
    attainable = fill + d * spread_f / 2.0
    risk = (attainable - stop_f) * d
    if not math.isfinite(attainable) or attainable <= 0 \
            or attainable > _PRICE_MAX \
            or not math.isfinite(risk) or risk <= 0 \
            or risk <= fill * _RISK_REL_MIN:
        return {**refuse,
                "reason": "r_floor: no measurable risk distance "
                          "— the fill sits on the stop (or "
                          "inside quote precision)"}
    declared = _price_list(targets)
    if declared is None:
        return {**refuse,
                "reason": "r_floor: a declared target is not a "
                          "positive finite price — corrupt target "
                          "geometry, no trade"}
    if any((t - attainable) * d <= 0 for t in declared):
        return {**refuse,
                "reason": "r_floor: a declared target does not pay "
                          "in the trade direction — corrupt target "
                          "geometry, no trade"}
    ahead = list(declared)
    ahead.sort(key=lambda t: (t - attainable) * d)
    if not ahead:
        return {"decision": "unassessed", "first_target": None,
                "first_net_r": 0.0, "planned_target": None,
                "planned_net_r": 0.0,
                "reason": "r_floor: no target ahead of the fill — "
                          "the floor cannot be measured (no declared "
                          "target); proceeding on the setup's own "
                          "geometry, journaled"}
    first = ahead[0]
    first_r = _net_r(attainable=attainable, stop=stop_f,
                     target=first, direction=d, spread=spread_f)
    if first_r >= floor_f:
        return {"decision": "trade", "first_target": first,
                "first_net_r": first_r, "planned_target": first,
                "planned_net_r": first_r,
                "reason": f"r_floor: first target {first:.2f} pays "
                          f"{first_r:.2f}R net >= {floor_f:.2f}R "
                          f"({R_FLOOR_NOTE})"}
    for t in ahead[1:]:
        net_r = _net_r(attainable=attainable, stop=stop_f,
                       target=t, direction=d, spread=spread_f)
        if net_r >= floor_f:
            return {"decision": "plan_further",
                    "first_target": first, "first_net_r": first_r,
                    "planned_target": t, "planned_net_r": net_r,
                    "reason": f"r_floor: first target {first:.2f} "
                              f"pays {first_r:.2f}R net < "
                              f"{floor_f:.2f}R — planning to "
                              f"the further target {t:.2f} "
                              f"({net_r:.2f}R net) instead"}
    # No declared target clears: extend to the nearest REAL
    # level beyond the first target that does (owner live
    # 2026-12-14).  The sub-floor first target is dropped as
    # the planned rung exactly as in plan_further above, so
    # ladder spacing is measured from the planned target.
    extensions = sorted(
        ((p, s) for p, s in _extension_levels(extension_levels)
         if (p - first) * d > 0),
        key=lambda ps: (ps[0] - attainable) * d) \
        if first_r >= floor_f - 0.25 else []
    for price, source in extensions:
        net_r = _net_r(attainable=attainable, stop=stop_f,
                       target=price, direction=d, spread=spread_f)
        if net_r >= floor_f:
            return {"decision": "plan_further",
                    "first_target": first, "first_net_r": first_r,
                    "planned_target": price,
                    "planned_net_r": net_r,
                    "extension_source": source,
                    "reason": f"r_floor: first target {first:.2f} "
                              f"pays {first_r:.2f}R net < "
                              f"{floor_f:.2f}R — extending to "
                              f"the real level {price:.2f} "
                              f"({source}, {net_r:.2f}R net) "
                              f"instead of refusing"}
    return {"decision": "refuse", "first_target": first,
            "first_net_r": first_r, "planned_target": None,
            "planned_net_r": 0.0,
            "reason": f"r_floor: first target {first:.2f} pays "
                      f"{first_r:.2f}R net < {floor_f:.2f}R "
                      f"and no further target or real extension "
                      f"level clears the floor — "
                      f"no trade at this target ({R_FLOOR_NOTE})"}


# ------------------------------------------------- 2. TP ladder
@dataclass
class LadderDeclaration:
    """One declared TP ladder: TP1/TP2 prices + fractions + a
    runner leg.  The declaration rides the signal/candidate;
    the management path executes it (``ladder_progress``)."""

    tp1: float | None
    tp2: float | None
    runner: float | None
    legs: list = field(default_factory=list)

    def journal(self) -> dict:
        """JSON-safe record for the management block / journal.

        A forged declaration must not journal NaN/inf, a string
        price, a bool, or a 10**400 multiple verbatim: only
        whitelisted leg fields with strict types survive, and
        a non-iterable legs container is no legs."""
        legs = []
        raw = _bounded_seq(self.legs)
        for leg in raw or []:
            if not isinstance(leg, dict):
                continue
            role = leg.get("role")
            price = _price(leg.get("price"))
            frac = _num(leg.get("fraction"))
            mult = _num(leg.get("r_multiple"))
            source = leg.get("source")
            legs.append({
                "role": role if role in ("tp1", "tp2", "runner")
                        else None,
                "price": price,
                "fraction": frac if frac is not None
                            and 0 < frac <= 1 else None,
                "r_multiple": mult if mult is not None
                              and 0 < mult <= _R_MAX else None,
                "source": source if isinstance(source, str)
                          and len(source) <= 128 else None,
            })
        return {"tp1": _price(self.tp1), "tp2": _price(self.tp2),
                "runner": _price(self.runner),
                "legs": legs,
                "fractions": list(LADDER_FRACTIONS)}


def declare_ladder(*, entry: float, stop: float, direction: int,
                   targets=(), structural_levels=(),
                   spread: float = 0.0) -> LadderDeclaration:
    """Declare the TP1/TP2 + runner ladder for one setup.

    The narrative ladder shape (``live/entry.py``), generalized:
    TP1 is the first structural target ahead clearing the
    1.50R floor (its own level — never moved by this slice); TP2 is the next
    structural level ahead beyond TP1, else the next R rung;
    the runner is the next level beyond TP2, else the next R
    rung.  With no structural targets at all the ladder is the
    plain R-rung ladder floored at TP1 +1.50R (TP2 +2.50R,
    runner +3.50R); declared targets that never clear the
    floor, or sit at/behind entry, declare no ladder.  The
    floor is NET of ``spread`` when the caller knows it (the
    harness passes its round-trip cost): TP1 must sit at
    least ``1.50R + spread`` from entry, and the no-target
    R rung is that net floor rung — never a gross-1.50R rung
    that nets below the floor once cost is paid (the FVG
    floor-ladder rule, generalized).  Proposal-time callers
    with no measured spread pass the default 0.0; the order
    path re-declares on executed geometry.  A corrupt spread
    declares no ladder.  Rungs sit at least ``LADDER_MIN_STEP_R`` (1.0R, hot_scalp's
    ladder step) apart — a rung closer than one R to the
    previous planned target is the same level re-priced, not a
    new structural target.  Fractions are the desk's standing
    50/25/25 (TP1 banks half, TP2 a quarter, the runner rides
    the last quarter while its thesis holds).
    """
    entry_f = _price(entry)
    stop_f = _price(stop)
    spread_f = _num(spread)
    d = _direction(direction)
    if entry_f is None or stop_f is None or d == 0 \
            or spread_f is None or spread_f < 0 \
            or spread_f > _PRICE_MAX:
        return LadderDeclaration(None, None, None, [])
    risk = (entry_f - stop_f) * d
    if risk <= 0 or not math.isfinite(risk) \
            or risk <= entry_f * _RISK_REL_MIN:
        return LadderDeclaration(None, None, None, [])
    ahead: list[float] = []
    declared_any = False
    for src in (targets, structural_levels):
        prices = _price_list(src)
        if prices is None:
            return LadderDeclaration(None, None, None, [])
        if prices:
            declared_any = True
        # A declared rung at/behind entry is corrupt geometry:
        # a far rung must not mask it (geo4).
        if any((t - entry_f) * d <= 0 for t in prices):
            return LadderDeclaration(None, None, None, [])
        ahead.extend(prices)
    ahead = sorted(set(ahead), key=lambda t: (t - entry_f) * d)
    step = LADDER_MIN_STEP_R * risk

    def _next_beyond(price: float, min_gap: float
                     ) -> tuple[float | None, str]:
        for t in ahead:
            if (t - price) * d >= min_gap:
                return t, "structural_target"
        return None, ""

    # TP1 must clear the 1.50R floor: a sub-floor nearest
    # target plans further to the first clearing level; when
    # declared targets exist but none clears, no rung is
    # invented.  With no declared target at all the plain
    # R-rung ladder stands, floored at 1.50R.
    tp1, tp1_src = _next_beyond(
        entry_f, R_FLOOR * risk + spread_f)
    if tp1 is None:
        if declared_any:
            return LadderDeclaration(None, None, None, [])
        tp1 = entry_f + d * (R_FLOOR * risk + spread_f)
        tp1_src = "r_rung"
    tp1_r = (tp1 - entry_f) * d / risk
    tp2, tp2_src = _next_beyond(tp1, step)
    if tp2 is None:
        tp2 = entry_f + d * (tp1_r + LADDER_MIN_STEP_R) * risk
        tp2_src = "r_rung"
    tp2_r = (tp2 - entry_f) * d / risk
    runner_p, runner_src = _next_beyond(tp2, step)
    if runner_p is None:
        runner_p = entry_f + d * (tp2_r + LADDER_MIN_STEP_R) * risk
        runner_src = "r_rung"
    runner_r = (runner_p - entry_f) * d / risk
    if not all(_price(v) is not None
               for v in (tp1, tp2, runner_p)) \
            or not all(math.isfinite(v) and 0 < v <= _R_MAX
                       for v in (tp1_r, tp2_r, runner_r)):
        return LadderDeclaration(None, None, None, [])
    legs = [
        {"role": "tp1", "price": float(tp1),
         "fraction": LADDER_FRACTIONS[0], "r_multiple": tp1_r,
         "source": tp1_src},
        {"role": "tp2", "price": float(tp2),
         "fraction": LADDER_FRACTIONS[1], "r_multiple": tp2_r,
         "source": tp2_src},
        {"role": "runner", "price": float(runner_p),
         "fraction": LADDER_FRACTIONS[2], "r_multiple": runner_r,
         "source": runner_src},
    ]
    return LadderDeclaration(tp1=float(tp1), tp2=float(tp2),
                             runner=float(runner_p), legs=legs)


def _ladder_legs(ladder) -> list:
    if ladder is None:
        return []
    if isinstance(ladder, LadderDeclaration):
        raw = ladder.legs
    elif isinstance(ladder, dict):
        raw = ladder.get("legs")
    else:
        return []
    if isinstance(raw, (str, bytes, dict)):
        return []
    seq = _bounded_seq(raw)
    return seq if seq is not None else []


def ladder_progress(*, ladder, direction: int, price: float,
                    banked=(), thesis_holds: bool) -> dict:
    """Execute one declared ladder at one price: which legs
    bank now, and whether the runner lives.

    A leg banks when price has reached its level (a banked leg
    never banks twice — ``banked`` carries the roles already
    taken).  The runner lives while its thesis holds — a dead
    thesis ends the runner (exit review), never a silent hold.
    Pure: the caller banks the fractions and moves the broker
    TP; nothing here touches a broker.
    """
    # Direction 0 banked every leg ((price-leg)*0 >= 0); an inf
    # price banked every leg; "false" kept the runner alive.
    # Corrupt reads bank nothing and the runner does not live
    # on a non-True thesis.
    if isinstance(banked, str):
        done = {banked} if banked else set()
    elif isinstance(banked, (list, tuple, set, frozenset)):
        done = {r for r in banked if isinstance(r, str) and r}
    else:
        done = set()
    lives = thesis_holds is True
    d = _direction(direction)
    price_f = _price(price)
    if d == 0 or price_f is None:
        return {"bank": [], "banked_roles": sorted(done),
                "runner_lives": lives,
                "reason": "ladder: price/direction unreadable"}
    bank: list = []
    # Forged legs bank nothing beyond the position: only the
    # declared roles, in role order, at strictly advancing
    # prices, and the banked fractions (already-banked legs
    # included) never sum past 1.0.
    legs_by_role = {}
    for leg in _ladder_legs(ladder):
        if isinstance(leg, dict) \
                and leg.get("role") in ("tp1", "tp2", "runner") \
                and leg["role"] not in legs_by_role:
            legs_by_role[leg["role"]] = leg
    spent = 0.0
    for role in ("tp1", "tp2"):
        leg = legs_by_role.get(role)
        if leg is not None and role in done:
            frac = _num(leg.get("fraction"))
            if frac is not None and 0 < frac <= 1:
                spent += frac
    last_price = None
    for role in ("tp1", "tp2"):
        leg = legs_by_role.get(role)
        if leg is None:
            continue
        leg_price = _price(leg.get("price"))
        frac = _num(leg.get("fraction"))
        if leg_price is None or frac is None \
                or not 0 < frac <= 1:
            continue
        if last_price is not None \
                and (leg_price - last_price) * d <= 0:
            continue  # same/backwards level: not a new rung
        last_price = leg_price
        if role in done:
            continue
        if spent + frac > 1.0 + 1e-9:
            continue  # would bank more than the position
        if (price_f - leg_price) * d >= 0:
            bank.append((role, leg_price, frac))
            done.add(role)
            spent += frac
    if bank:
        reason = ("ladder: banked " + ", ".join(
            f"{r} {p:.2f} ({f:.0%})" for r, p, f in bank)
            + ("; runner lives (thesis holds)"
               if lives else "; runner ends (thesis dead)"))
    else:
        reason = ("ladder: no leg reached at "
                  f"{price_f:.2f}" + ("; runner lives (thesis holds)"
                                     if lives else
                                     "; runner ends (thesis dead)"))
    return {"bank": bank, "banked_roles": sorted(done),
            "runner_lives": lives, "reason": reason}


# -------------------------------------------- 3. hold policy
def hold_policy_decision(*, thesis_intact: bool,
                         structure_intact: bool,
                         closed_through_invalidation: bool,
                         within_validity: bool = True) -> dict:
    """The hold-through-pullback policy, as one decision.

    HOLD (the progress/drift stall exits yield for this
    window) iff the thesis is intact AND the zone/structure
    is intact AND price has NOT closed through invalidation
    AND the position is within its validity window.  The
    policy is a YIELD, never an override: a real invalidation,
    the panic rule, and the broker stop are untouched by it —
    a close through invalidation never holds.  The caller
    names the exact checks in its journal reason; no
    confidence field is invented (none honest exists at order
    time — C stays x1.0).
    """
    thesis = bool(thesis_intact)
    structure = bool(structure_intact)
    closed_through = bool(closed_through_invalidation)
    valid = bool(within_validity)
    hold = thesis and structure and not closed_through and valid
    if hold:
        reason = ("hold policy: thesis intact + zone/structure "
                  "intact + no close through invalidation — "
                  "hold through the pullback, stall exits yield "
                  "this window")
    elif closed_through:
        reason = ("hold policy: no hold — price closed through "
                  "invalidation (the idea is dead, not late)")
    elif not thesis:
        reason = "hold policy: no hold — thesis not intact"
    elif not structure:
        reason = ("hold policy: no hold — structure broken "
                  "(through-CHoCH against the position)")
    else:
        reason = "hold policy: no hold — past the validity window"
    return {"hold": hold, "reason": reason}


# ------------------------------------- 4. re-entry anchor
def _anchor_from_band(*, top, bottom, tf: str, kind: str):
    try:
        top_f = float(top)
        bottom_f = float(bottom)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(top_f) and math.isfinite(bottom_f)):
        return None
    if top_f <= bottom_f:
        return None
    return {"top": top_f, "bottom": bottom_f, "tf": str(tf or "H1"),
            "kind": str(kind)}


def resolve_reentry_anchor(*, playbook, signal=None, ctx=None,
                           direction: int = 1) -> dict | None:
    """The structural anchor a non-zone setup DOES carry, in
    place of ``zone_d`` for re-entry (and for the shared hold).

    Precedence — first resolvable anchor wins, each from a
    field the setup already carries (nothing invented):

    1. an explicit ``reentry_anchor`` stamped on the signal /
       decision context (family slices stamp it);
    2. the session range (``live_context["day"]["range"]`` —
       the IB high/low the session playbooks carry);
    3. the vol coil (``live_context["coil"]`` high/low);
    4. the value area (``live_context["value"]`` VAH/VAL);
    5. the QM level (``live_context`` ``qm_level`` /
       ``neckline`` — the structure the QM stands on);
    6. the signal's own entry zone (a real band, never a
       degenerate point);
    7. the setup's own invalidation zone — the band between
       the entry and its invalidation (a close through the
       invalidation kills the idea, exactly the PullbackWatch
       rule).

    Returns ``{"top", "bottom", "tf", "kind"}`` or None when
    the setup carries no anchor at all (fail closed: no
    re-entry on unproven ground).
    """
    ctx_d = dict(ctx or {})
    lc = dict(getattr(signal, "live_context", None) or {}
              or ctx_d.get("live_context") or {})
    # 1. Explicit anchor, stamped by the route.
    # Slice S4 (audit §3(f)/§4(f)): the stamp's third
    # home is the signal's live_context itself — family
    # slices stamp ``reentry_anchor`` on the signal
    # context (which becomes live_context), and the
    # resolver read only the ctx dict and the signal
    # attribute, so a stamped anchor fell through to the
    # entry zone (precedence 6) instead of winning as
    # precedence 1 means it to.  The explicit stamp wins
    # wherever it lives; the VOL stamp is the resolved
    # coil anchor itself, so VOL's outcome is unchanged.
    for src in (ctx_d.get("reentry_anchor"),
                getattr(signal, "reentry_anchor", None),
                lc.get("reentry_anchor")):
        if isinstance(src, dict) and src.get("top") is not None \
                and src.get("bottom") is not None:
            anchor = _anchor_from_band(
                top=src.get("top"), bottom=src.get("bottom"),
                tf=src.get("tf") or ctx_d.get("clock_tf") or "H1",
                kind=src.get("kind") or "explicit")
            if anchor is not None:
                return anchor
    tf = str(lc.get("formation_tf")
             or lc.get("management_context_timeframe")
             or ctx_d.get("clock_tf") or "H1")
    # 2. Session range (IB high/low).
    day = lc.get("day") or {}
    rng = day.get("range") if isinstance(day, dict) else None
    if isinstance(rng, dict) and rng.get("high") is not None \
            and rng.get("low") is not None:
        anchor = _anchor_from_band(top=rng.get("high"),
                                   bottom=rng.get("low"), tf=tf,
                                   kind="session_range")
        if anchor is not None:
            return anchor
    # 3. Vol coil.
    coil = lc.get("coil")
    if isinstance(coil, dict) and coil.get("high") is not None \
            and coil.get("low") is not None:
        anchor = _anchor_from_band(top=coil.get("high"),
                                   bottom=coil.get("low"), tf=tf,
                                   kind="vol_coil")
        if anchor is not None:
            return anchor
    # 4. Value area (VAH/VAL).
    value = lc.get("value")
    if isinstance(value, dict) and value.get("vah") is not None \
            and value.get("val") is not None:
        anchor = _anchor_from_band(top=value.get("vah"),
                                   bottom=value.get("val"), tf=tf,
                                   kind="value_area")
        if anchor is not None:
            return anchor
    # 5. QM level / neckline.
    if lc.get("qm_level") is not None \
            and lc.get("neckline") is not None:
        try:
            anchor = _anchor_from_band(
                top=max(float(lc["qm_level"]),
                        float(lc["neckline"])),
                bottom=min(float(lc["qm_level"]),
                           float(lc["neckline"])),
                tf=tf, kind="qm_level")
        except (TypeError, ValueError):
            anchor = None
        if anchor is not None:
            return anchor
    # 6. The signal's own entry zone (a real band).
    zone = getattr(signal, "entry_zone", None)
    if zone is not None:
        try:
            lo, hi = float(zone[0]), float(zone[1])
        except (TypeError, ValueError, IndexError):
            lo = hi = None
        if lo is not None and hi is not None and hi > lo:
            anchor = _anchor_from_band(top=hi, bottom=lo, tf=tf,
                                       kind="entry_zone")
            if anchor is not None:
                return anchor
    # 7. The setup's own invalidation zone (entry <-> stop).
    entry_ref = getattr(signal, "entry_ref", None)
    if entry_ref is None:
        entry_ref = ctx_d.get("entry_ref")
    invalidation = getattr(signal, "invalidation", None)
    if invalidation is None:
        invalidation = ctx_d.get("invalidation")
    if entry_ref is not None and invalidation is not None:
        try:
            anchor = _anchor_from_band(
                top=max(float(entry_ref), float(invalidation)),
                bottom=min(float(entry_ref), float(invalidation)),
                tf=str(ctx_d.get("clock_tf") or tf),
                kind="invalidation_zone")
        except (TypeError, ValueError):
            anchor = None
        if anchor is not None:
            return anchor
    return None


# --------------------------------------- 5. single geometry
def resolve_decision_geometry(*, trigger_geometry,
                              executed_geometry) -> dict:
    """One geometry source for the decision AND the execution.

    The verdict is scored on trigger-computed geometry (zone-edge
    stop, 2R target); the order executes the playbook's own
    geometry (actual fill + the playbook's levels).  The
    DECISION geometry is the executed one — the floor (§1) and
    the ladder (§2) are computed on it — and the trigger
    geometry rides as evidence, never as the decision number.
    Both are carried on the journal record with the executed
    one marked as the decision geometry.
    """
    return {"decision_geometry": "executed",
            "decision": (dict(executed_geometry)
                         if isinstance(executed_geometry, dict)
                         else {}),
            "evidence": (dict(trigger_geometry)
                         if isinstance(trigger_geometry, dict)
                         else {})}
