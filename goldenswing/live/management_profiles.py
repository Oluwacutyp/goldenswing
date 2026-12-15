"""Per-scenario management profiles + pure management verdicts
(P3, spec v3 S9/S10/F13 + A8 zone TP ladder).

F13 was contested in the mining and resolved by arithmetic:
breakeven at a +1R PRICE TOUCH deletes expectancy (the worked
example: ~77% of +0.35R gone when 30% of winners get BE-tagged
on shallow first pushes).  The desk default is therefore BE
EARNED — by a funding/structure event or by TP1 banking — with
the price touch kept only as a LATE BACKSTOP and as the whole
rule for the late/high-vol profile (whose entries are already
late; for them the touch IS the discipline, per S9's profile
table).  Profiles here are data; the runner enacts them.
"""
from __future__ import annotations

import math
import numbers
from dataclasses import dataclass


#: MarketSituation Pass 6 (SPEC §7.1): the declared reduce /
#: preserve rules every horizon plan carries.  The reduce rule
#: is the desk's standing S10 behaviour stated as the plan's
#: own term (the profile partial ladder is what a stall trim
#: banks through); the preserve rule is the standing
#: structure-intact discipline (the through-CHoCH test is
#: live/management.py's check_invalidation).
def _fin(value) -> float | None:
    """Finite float or None — bool/str/bytes/NaN/inf are absent,
    never coerced (book4b audit)."""
    if isinstance(value, bool) \
            or not isinstance(value, numbers.Real):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) else None


def _pos(value) -> float | None:
    out = _fin(value)
    return out if out is not None and out > 0 else None


def _integral(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    out = _fin(value)
    if out is None or out != int(out) or abs(out) > 2**53:
        return None
    return int(out)


def _direction(value) -> int | None:
    if isinstance(value, bool) \
            or not isinstance(value, numbers.Real):
        return None
    return int(value) if value in (1, -1) else None


REDUCE_RULE = ("profile partial ladder fires on stall evidence "
               "as well as on R targets")
PRESERVE_RULE = ("runner preserved while structure intact on "
                 "management_tf (no through-CHoCH) and targets "
                 "remain")


@dataclass(frozen=True)
class ManagementProfile:
    name: str
    be_mode: str              # "earned" | "touch"
    be_backstop_r: float      # earned: price-touch backstop (R)
    progress_h1_bars: int     # H1 bars by which progress is due
    progress_floor_r: float   # best-R expected by then
    drift_margin: float       # score pts below entry floor = decay
    trail_method: str         # "structure" | "atr"
    partial_style: str        # "ladder" | "value" | "zone"
    # MarketSituation Pass 6 (SPEC §7.1): the four horizon
    # fields, all expressed in the position's MANAGEMENT clock
    # (the XD-4 conversion table below is the units authority).
    # validity_window_bars: max hold in management-TF bars —
    # the desk's standing staleness rule made a plan term (the
    # runner already exits a position after a SECOND full
    # progress window without progress; the validity window is
    # that horizon: two progress windows).  stall_definition
    # formalises the progress pair in management-clock bars
    # (by_bar trigger bars on the profile's clock; the H1 form
    # stays in progress_h1_bars / progress_floor_r and the two
    # agree by the XD-4 conversion).  exit_clock: the TF whose
    # closes evaluate structural exits for this profile.
    validity_window_bars: int = 0
    stall_definition: dict = None
    reduce_rule: str = REDUCE_RULE
    preserve_rule: str = PRESERVE_RULE
    exit_clock: str = ""

    def journal(self) -> dict:
        stall = self.stall_definition \
            if isinstance(self.stall_definition, dict) else None
        by_bar = _integral(stall.get("by_bar")) if stall else None
        below = _fin(stall.get("below_r")) if stall else None
        backstop = _fin(self.be_backstop_r)
        floor = _fin(self.progress_floor_r)
        window = _integral(self.validity_window_bars)
        progress_bars = _integral(self.progress_h1_bars)
        return {"profile": self.name if isinstance(self.name, str)
                else "",
                "be": self.be_mode if isinstance(self.be_mode, str)
                else "",
                "backstop_r": backstop if backstop is not None
                and backstop >= 0 else 0.0,
                "progress": [progress_bars
                             if progress_bars is not None
                             and progress_bars >= 1 else 1,
                             floor if floor is not None else 0.0],
                "trail": self.trail_method
                if isinstance(self.trail_method, str) else "",
                "partial_style": self.partial_style
                if isinstance(self.partial_style, str) else "",
                "validity_window_bars": window
                if window is not None and window >= 0 else 0,
                "stall": ({"by_bar": by_bar, "below_r": below}
                          if by_bar is not None and by_bar >= 1
                          and below is not None else None),
                "exit_clock": self.exit_clock
                if isinstance(self.exit_clock, str) else ""}


#: Trigger bars per H1 bar, by clock.  Slow clocks are FRACTIONS:
#: one H4 bar spans 4 H1 bars (1/4 H4 bars per H1 bar) and one
#: D1 bar spans 24 (1/24).  The pre-XD-4 table mapped H4 and D1
#: to 1 — as if a daily bar were an hourly bar — so a D1
#: swing's progress window (e.g. 8 trigger bars) converted to
#: 8 H1 bars (8 hours) instead of 8 days.  XD-4 repair: the
#: conversion is wall-time faithful for every clock.
_BARS_PER_H1 = {"M1": 60, "M5": 12, "M15": 4, "H1": 1, "H4": 1 / 4,
                "D1": 1 / 24, "H2": 1 / 2}

#: Minutes per bar, by clock (XD-4 elapsed conversion).
TF_MINUTES = {"M1": 1, "M5": 5, "M15": 15, "H1": 60, "H4": 240,
              "D1": 1440, "H2": 120}


def mgmt_clock_due(*, clock_tf: str, last_mgmt_bar: int | None,
                   current_mgmt_bar: int) -> bool:
    """XD-4: is a management-clock check due for this position?

    Due iff a new bar on the position's OWN clock has closed
    since its last management pass.  ``last_mgmt_bar is None``
    (pre-XD-4 contexts, adopted positions) is due — fail-open,
    today's behaviour.  The caller passes bar indices on the
    position's clock (see the runner's ``_mgmt_bar_now``); an
    unknown clock is the caller's H1 fallback, never a skip.
    """
    if last_mgmt_bar is None:
        return True
    last, current = _integral(last_mgmt_bar), \
        _integral(current_mgmt_bar)
    # Junk bar indices are not a new close: no management pass
    # is fabricated off a corrupt clock read.
    return last is not None and current is not None \
        and current > last


def elapsed_h1_bars(*, clock_tf: str, entry_mgmt_bar: int,
                    current_mgmt_bar: int) -> int:
    """XD-4: elapsed wall time in H1 bars, from management-clock
    bar indices.  Floor division: a partial H1 bar does not
    count yet (an M5 scalp 6 M5 bars in has 0 H1 bars elapsed;
    a D1 swing 1 D1 bar in has 24).  For H1 positions this
    reproduces the old ``cur_bar - entry_bar`` exactly.
    """
    entry, current = _integral(entry_mgmt_bar), \
        _integral(current_mgmt_bar)
    if entry is None or current is None:
        return 0
    bars = max(0, current - entry)
    minutes = TF_MINUTES.get(clock_tf, 60) \
        if isinstance(clock_tf, str) else 60
    return (bars * minutes) // 60


def profile_for(*, style: str = "intraday",
                philosophy: str = "trend",
                late_confirm: bool = False,
                high_vol: bool = False,
                clock_tf: str = "H1") -> ManagementProfile:
    """The S9 profile table as data.  ``progress`` expectations
    are stated per style in TRIGGER bars in the mining; they are
    converted to H1 bars here (the runner's management clock)."""
    per_h1 = _BARS_PER_H1.get(clock_tf, 1) \
        if isinstance(clock_tf, str) else 1

    def h1(trigger_bars: int) -> int:
        return max(1, round(trigger_bars / per_h1))

    def build(name: str, *, be_mode: str, be_backstop_r: float,
              trigger_bars: int, floor_r: float,
              trail_method: str,
              partial_style: str) -> ManagementProfile:
        # Pass 6: the horizon fields derive from the branch's
        # OWN progress pair — the stall definition is that pair
        # stated in management-clock bars, and the validity
        # window is two full progress windows (the runner's
        # standing second-window staleness exit, named as the
        # plan's max hold).  No new numbers.
        return ManagementProfile(
            name, be_mode=be_mode, be_backstop_r=be_backstop_r,
            progress_h1_bars=h1(trigger_bars),
            progress_floor_r=floor_r,
            drift_margin=10.0, trail_method=trail_method,
            partial_style=partial_style,
            validity_window_bars=2 * int(trigger_bars),
            stall_definition={"by_bar": int(trigger_bars),
                              "below_r": float(floor_r)},
            exit_clock=clock_tf if isinstance(clock_tf, str)
            else "H1")

    if late_confirm is True or high_vol is True:
        return build("late_high_vol", be_mode="touch",
                     be_backstop_r=0.0, trigger_bars=4,
                     floor_r=0.3, trail_method="atr",
                     partial_style="ladder")
    if style == "scalp":
        return build("scalp", be_mode="earned", be_backstop_r=1.5,
                     trigger_bars=12, floor_r=0.3,
                     trail_method="atr", partial_style="ladder")
    if style == "v_reversal":
        return build("v_reversal", be_mode="earned",
                     be_backstop_r=1.25, trigger_bars=6,
                     floor_r=0.4, trail_method="structure",
                     partial_style="zone")
    if philosophy == "range":
        return build("range", be_mode="earned", be_backstop_r=1.5,
                     trigger_bars=6, floor_r=0.5,
                     trail_method="atr", partial_style="value")
    return build("trend", be_mode="earned", be_backstop_r=2.0,
                 trigger_bars=8, floor_r=0.5,
                 trail_method="structure", partial_style="ladder")


# ------------------------------------------------------------ verdicts

def progress_due(profile: ManagementProfile, *,
                 elapsed_h1_bars: int, best_r: float) -> bool:
    """S10 progress stop: the position has had its style's clock
    and has not made the expected progress — it is tying up the
    one position slot and the risk pool on a thesis the tape is
    not paying for."""
    elapsed, best = _integral(elapsed_h1_bars), _fin(best_r)
    window = _integral(getattr(profile, "progress_h1_bars", None))
    floor = _fin(getattr(profile, "progress_floor_r", None))
    return None not in (elapsed, best, window, floor) \
        and window >= 1 and elapsed >= window and best < floor


def drift_triggered(profile: ManagementProfile, *,
                    entry_floor: float, current_total: float,
                    through_invalidation: bool) -> bool:
    """S10 premise/drift exit: the thesis that was scored at
    entry has decayed below its own floor minus the drift
    margin, while price has NOT taken the invalidation (if it
    had, the stop owns the exit — drift is for the slow death,
    not the fast one)."""
    if through_invalidation is True:
        return False
    if through_invalidation is not False:
        return False  # unreadable invalidation state: no exit
    floor, total = _fin(entry_floor), _fin(current_total)
    margin = _fin(getattr(profile, "drift_margin", None))
    # inf floor / -inf total used to trigger a drift exit.
    return None not in (floor, total, margin) and margin >= 0 \
        and total < floor - margin


def tp_ladder(*, entry: float, stop: float, direction: int,
              zones_ahead: list) -> dict:
    """A8 zone-anchored TP ladder.

    ``zones_ahead`` = zone dicts (proximal / level / top / bottom)
    strictly ahead of entry in the trade direction, nearest
    first.  Desk rule (mining A8): bank AT intermediate magnets
    (just before the proximal edge), and the final target sits
    ~1R BEFORE the opposing zone — never assume the full
    traverse.  With no zones ahead the ladder is the plain
    R-rung ladder floored at TP1 +1.50R.  Zones supplied but
    corrupt / behind / sub-floor declare NO ladder — a plain
    1R/2R/3R ladder is never fabricated over them (geo4).
    TP1 must clear 1.50R and rungs sit >= 1R apart.  Returns
    the adjust_tps-shaped dict the runner already consumes
    (tp prices + banking fractions + a human log).
    """
    out = {"tp1": None, "tp2": None, "tp3": None,
           "tp1_pct": 0.0, "tp2_pct": 0.0, "tp3_pct": 0.0,
           "exit_all_at_tp2": False, "allow_runner": True,
           "trail_cap_price": None, "trail_lock_r": None,
           "log": []}

    def _price(v):
        out_v = _fin(v)
        return out_v if out_v is not None \
            and 1e-4 <= out_v <= 1e7 else None

    entry_f = _price(entry)
    stop_f = _price(stop)
    d = _direction(direction)
    if entry_f is None or stop_f is None or d is None:
        out["log"].append("tp ladder: entry/stop/direction "
                          "unreadable — no rungs")
        return out
    entry, stop, direction = entry_f, stop_f, d
    # abs() accepted a wrong-side stop as risk distance.
    risk = (entry - stop) * direction
    if not math.isfinite(risk) or risk <= 0 \
            or risk <= entry * 1e-5:
        out["log"].append("tp ladder: no measurable risk "
                          "distance — no rungs")
        return out
    if not isinstance(zones_ahead, (list, tuple)):
        out["log"].append("tp ladder: zones unreadable — "
                          "no rungs")
        return out
    zones: list[float] = []
    for z in zones_ahead[:64]:
        if not isinstance(z, dict):
            continue
        if "proximal" in z and z.get("proximal") is not None:
            prox = _price(z.get("proximal"))
        elif "level" in z and z.get("level") is not None:
            prox = _price(z.get("level"))
        elif z.get("top") is not None \
                and z.get("bottom") is not None:
            top, bottom = _price(z.get("top")), _price(
                z.get("bottom"))
            if top is None or bottom is None or top <= bottom:
                continue
            # Proximal edge of a band ahead: the near edge.
            prox = bottom if direction > 0 else top
        else:
            continue
        if prox is None:
            continue  # corrupt zone: dropped, never coerced
        if (prox - entry) * direction <= 0:
            continue  # not actually ahead
        zones.append(prox)
    zones = sorted(set(zones),
                   key=lambda p: (p - entry) * direction)
    rungs: list[float] = []
    labels: list[str] = []
    for i, prox in enumerate(zones):
        if len(rungs) >= 3:
            break
        dist_r = (prox - entry) * direction / risk
        if i == len(zones) - 1 and dist_r > 1.5:
            # Final opposing zone: sit ~1R before it.
            price = prox - direction * 1.0 * risk
            label = f"opposing zone {prox:.1f} - 1R early"
        else:
            price = prox - direction * 0.25 * risk
            label = f"magnet {prox:.1f} - 0.25R"
        # TP1 floor: the first rung must clear 1.50R; a
        # sub-floor magnet is skipped for a further zone,
        # never banked as TP1.
        if not rungs and (price - entry) * direction \
                < 1.5 * risk:
            continue
        # Separation (declared-ladder rule): rungs >=1R apart —
        # clustered zones are one level, banking fractions there
        # is the same exit three times (audit 2026-12-12).
        if rungs and (price - rungs[-1]) * direction < 1.0 * risk:
            continue
        if _price(price) is None:
            continue
        rungs.append(price)
        labels.append(label)
    if not rungs:
        if zones_ahead:
            out["log"].append(
                "tp ladder: supplied zones declare no rung "
                "clearing the 1.50R TP1 floor — no rungs, "
                "none fabricated")
            return out
        rungs = [entry + direction * risk * m
                 for m in (1.5, 2.5, 3.5)]
        if not all(_price(r) is not None for r in rungs):
            out["log"].append("tp ladder: R rungs not finite "
                              "positive prices — no rungs")
            return out
        labels = ["1.5R rung", "2.5R rung", "3.5R rung"]
    pcts = {3: (0.5, 0.25, 0.25), 2: (0.5, 0.5, 0.0),
            1: (1.0, 0.0, 0.0)}[len(rungs)]
    for i, price in enumerate(rungs[:3]):
        out[f"tp{i + 1}"] = float(price)
        out[f"tp{i + 1}_pct"] = pcts[i]
        out["log"].append(f"TP{i + 1} {price:.2f} ({labels[i]})")
    if len(rungs) == 1:
        out["exit_all_at_tp2"] = False
        out["allow_runner"] = False
    return out


# --------------------------------------- Pass 6: horizon plans
# MarketSituation Pass 6 (SPEC §7): the declared management
# PLAN.  A scenario declares its plan at proposal time, keyed
# to its horizon class through its resolved policy; the plan
# is part of the scenario version and freezes into the
# position's management context at fill.  Every number in a
# plan comes from an established rule set — the profile above,
# the standing TickConfig tiers, the sleeve's own target
# hierarchy — never from this module inventing one.

#: The thesis-exit arming a non-bracket plan declares: when
#: the scenario's parent S2 thesis is invalidated by the
#: keeper (its named conditions met), the position's thesis
#: is done and the manager exits on that evidence.
THESIS_EXIT_PARENT_INVALIDATION = "parent_thesis_invalidation"


def build_management_plan(*, policy_id: str, policy_version: int,
                          horizon: str, management_tf: str,
                          policy_params: dict,
                          profile: ManagementProfile | None,
                          invalidation_price: float | None,
                          invalidation_terms=(),
                          targets=(), partial_tiers=(),
                          tier_min_volume: float = 0.03,
                          sleeve_targets=()) -> dict:
    """Assemble one scenario's declared management plan.

    ``policy_params`` is the registry's parameter bundle for
    the resolved policy (profile style, profit-lock mode,
    partial source, thesis-exit arming); ``profile`` is the
    policy's canonical ManagementProfile on the management
    clock (None for the fixed bracket, which declares no
    profile — the placement bracket is its whole plan).
    Pure and JSON-safe: the plan rides the scenario, the
    lifecycle store and the journal unchanged.  Degenerate
    inputs (book4b audit: NaN targets/invalidation/tiers were
    stamped into the frozen plan, junk raised) read as absent
    — a declared plan never carries a non-finite price."""
    def clean_prices(raw) -> list:
        if not isinstance(raw, (list, tuple)):
            return []
        return [t for t in (_pos(x) for x in raw) if t is not None]

    def clean_tiers(raw) -> list:
        tiers = []
        if not isinstance(raw, (list, tuple)):
            return tiers
        for item in raw:
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                continue
            trig, frac = _fin(item[0]), _fin(item[1])
            if trig is None or trig < 0 or frac is None \
                    or not 0 < frac <= 1:
                continue
            tiers.append([trig, frac])
        return sorted(tiers)

    params = policy_params if isinstance(policy_params, dict) else {}
    if not isinstance(profile, ManagementProfile):
        profile = None
    version = _integral(policy_version)
    tier_min = _fin(tier_min_volume)
    tier_min = tier_min if tier_min is not None \
        and tier_min >= 0 else 0.03
    terms = [t for t in invalidation_terms if isinstance(t, str)] \
        if isinstance(invalidation_terms, (list, tuple)) else []
    target_list = clean_prices(targets)
    base = {
        "policy_id": policy_id if isinstance(policy_id, str) else "",
        "policy_version": version if version is not None else 0,
        "horizon": horizon if isinstance(horizon, str) else "",
        "management_tf": management_tf
        if isinstance(management_tf, str) else "",
        "invalidation": {
            "price": _pos(invalidation_price),
            "terms": terms,
            "thesis_exit": None},
    }
    if base["policy_id"] == "fixed_bracket_v1" or profile is None:
        # Step 13 / D7: the placement bracket ONLY — no time
        # stop, no trail, no profit-lock, no thesis exit.  The
        # plan states the bracket so the freeze carries the
        # whole truth about how this position is managed.
        base["profile"] = None
        base["time_stop"] = None
        base["partial_schedule"] = {
            "source": "placement_bracket", "tiers": [],
            "tier_min_volume": tier_min,
            "style": None, "targets": target_list}
        base["trail"] = {"method": "none"}
        base["profit_lock"] = {"mode": "none"}
        return base
    style = params.get("partial_style_override") \
        or profile.partial_style
    source = params.get("partial_source") or "tick_tiers"
    source = source if isinstance(source, str) else "tick_tiers"
    sched_targets = target_list
    if source == "sleeve_target_hierarchy":
        sleeve = clean_prices(sleeve_targets)
        if sleeve:
            sched_targets = sleeve
    journal = profile.journal()
    base["profile"] = journal
    base["time_stop"] = {
        "validity_window_bars": journal["validity_window_bars"],
        "clock": base["management_tf"],
        "progress": journal["stall"],
        "basis": "two full progress windows without progress "
                 "= stale (the desk's standing S10 exit, named "
                 "as the plan's max hold)"}
    thesis_exit = params.get("thesis_exit")
    base["invalidation"]["thesis_exit"] = thesis_exit \
        if isinstance(thesis_exit, str) else None
    base["partial_schedule"] = {
        "source": source,
        "tiers": clean_tiers(partial_tiers),
        "tier_min_volume": tier_min,
        "style": style if isinstance(style, str) else None,
        "targets": sched_targets}
    base["trail"] = {"method": journal["trail"]}
    mode = params.get("profit_lock_mode") or "standard"
    base["profit_lock"] = {
        "mode": mode if isinstance(mode, str) else "standard"}
    return base


def structural_verdicts(profile: ManagementProfile, *,
                        direction: int, elapsed_mgmt_bars: int,
                        best_r: float, tf_state: dict | None = None,
                        targets_open: bool = True) -> dict:
    """The structural management verdicts for one position on
    one management-TF close (SPEC §7.2): stall (the plan's
    reduce evidence), validity expiry (the plan's close
    review), structure break (exit review — a CHoCH/MSCH
    against the position on its OWN management TF, from the
    situation's TFState), and the preserve rule (structure
    intact on the management TF and targets remain).  Pure:
    the runner enacts and journals; nothing here touches a
    broker.  The stall test is the profile's progress rule
    stated in management-clock bars — it agrees with
    progress_due's H1 form by the XD-4 conversion.

    Degenerate reads fail closed (book4b audit): junk profile /
    direction / elapsed / best_r / tf_state fabricate no stall,
    no break and no preserve — an unreadable verdict is not
    evidence to reduce, close, or keep riding."""
    empty = {"stall": False, "validity_expired": False,
             "structure_break": False, "preserve": False,
             "facts": []}
    if not isinstance(profile, ManagementProfile):
        return empty
    d = _direction(direction)
    elapsed = _integral(elapsed_mgmt_bars)
    best = _fin(best_r)
    if d is None or elapsed is None or elapsed < 0 or best is None:
        return empty
    stall_def = profile.stall_definition \
        if isinstance(profile.stall_definition, dict) else {}
    by_bar = _integral(stall_def.get("by_bar"))
    below_r = _fin(stall_def.get("below_r"))
    if by_bar is None or by_bar < 1 or below_r is None:
        by_bar = _integral(profile.progress_h1_bars)
        below_r = _fin(profile.progress_floor_r)
    stall = by_bar is not None and by_bar >= 1 \
        and below_r is not None \
        and elapsed >= by_bar and best < below_r
    # Owner 2026-12-12: reaching the validity window is
    # evidence, never an exit by itself.  The close review
    # fires only when the horizon evidence agrees with
    # progress/structure evidence (stall or structure break,
    # computed below) — a position still working past its
    # declared horizon is re-judged, not timed out.
    window = _integral(profile.validity_window_bars)
    horizon_reached = window is not None and window > 0 \
        and elapsed >= window
    event = tf_state.get("last_structure_event") \
        if isinstance(tf_state, dict) else None
    event = event if isinstance(event, dict) else {}
    kind = event.get("kind") if isinstance(event.get("kind"), str) \
        else ""
    ev_dir = _direction(event.get("direction"))
    structure_break = kind in ("choch", "msch") \
        and ev_dir is not None and ev_dir == -d
    preserve = (not structure_break) and targets_open is True
    validity = bool(horizon_reached
                    and (stall or structure_break))
    facts: list[str] = []
    if stall:
        facts.append(
            f"stall: {elapsed} management bars "
            f">= by_bar {by_bar} with best_r "
            f"{best:.2f} < {below_r}R "
            "— reduce evidence (plan reduce rule)")
    if horizon_reached:
        facts.append(
            f"declared horizon reached: {elapsed} "
            f"management bars >= validity window "
            f"{window} — evidence "
            + ("with stall/structure evidence: close review"
               if validity else
               "alone: position re-judged, not timed out"))
    if structure_break:
        clock = profile.exit_clock \
            if isinstance(profile.exit_clock, str) \
            and profile.exit_clock else "its management TF"
        facts.append(
            f"structure break: {kind} against the position on "
            f"{clock} "
            f"(event ts {event.get('ts')}) — exit review")
    if preserve:
        facts.append(
            "preserve: structure intact on the management TF "
            "and targets remain — runner preserved")
    return {"stall": bool(stall),
            "validity_expired": bool(validity),
            "structure_break": bool(structure_break),
            "preserve": bool(preserve),
            "facts": facts}


def management_census(records) -> dict:
    """Per-horizon census over management records (SPEC §10
    Pass 6 evidence): verdict counts and rates, validity
    windows in MINUTES (the minutes-vs-days separation the
    demo proof names), and exit reasons — grouped by the
    horizon stamped on each record.  A horizon policy whose
    census signature (validity window, stall rate, structure
    rate) is identical to standard_v1's is reported in
    ``indistinguishable_from_standard`` — such a policy does
    not promote on this evidence.  Pure over record dicts."""
    by_horizon: dict[str, dict] = {}
    windows: dict[str, list[float]] = {}

    def cell(horizon: str) -> dict:
        return by_horizon.setdefault(horizon, {
            "verdicts": 0, "stall": 0, "validity_expired": 0,
            "structure_break": 0, "thesis_exits": 0,
            "exit_reasons": {}, "validity_window_minutes": None})

    # A generator is real input: reading it as () reported a
    # zero census for a window full of verdicts.  Text/dicts
    # are not record sequences.
    if isinstance(records, (str, bytes, dict)):
        records = ()
    elif isinstance(records, (list, tuple, set, frozenset)):
        records = list(records)
    elif hasattr(records, "__next__") \
            and hasattr(records, "__iter__"):
        drained = []
        for rec in records:
            drained.append(rec)
            if len(drained) > 1_000_000:
                break
        records = drained
    else:
        records = ()
    for rec in records:
        if not isinstance(rec, dict):
            continue
        rtype = rec.get("type")
        if rtype == "management_verdict":
            horizon = rec.get("horizon")
            if horizon not in ("scalp", "intraday", "swing"):
                horizon = "unstamped"
            c = cell(horizon)
            c["verdicts"] += 1
            for key in ("stall", "validity_expired",
                        "structure_break"):
                if rec.get(key) is True:
                    c[key] += 1
            tf = rec.get("management_tf")
            bars = _integral(rec.get("validity_window_bars"))
            if isinstance(tf, str) and tf in TF_MINUTES \
                    and bars is not None \
                    and 0 < bars <= 100_000:
                windows.setdefault(horizon, []).append(
                    float(bars) * TF_MINUTES[tf])
        elif rtype == "signal" \
                and rec.get("decision") == "management":
            ctx = rec.get("context")
            ctx = ctx if isinstance(ctx, dict) else {}
            horizon = ctx.get("management_horizon")
            if horizon not in ("scalp", "intraday", "swing"):
                horizon = "unstamped"
            c = cell(horizon)
            reason = rec.get("reason")
            if not isinstance(reason, str):
                reason = ""
            c["exit_reasons"][reason] = \
                c["exit_reasons"].get(reason, 0) + 1
            if reason == "thesis_exit":
                c["thesis_exits"] += 1
    for horizon, values in windows.items():
        if values:
            ordered = sorted(values)
            by_horizon[horizon]["validity_window_minutes"] = \
                ordered[len(ordered) // 2]

    def signature(horizon: str):
        c = by_horizon.get(horizon)
        if not c or not c["verdicts"]:
            return None
        n = c["verdicts"]
        return (c["validity_window_minutes"],
                round(c["stall"] / n, 4),
                round(c["structure_break"] / n, 4))

    std = signature("intraday")
    indistinguishable: list[str] = []
    if std is not None:
        for horizon in ("scalp", "swing"):
            sig = signature(horizon)
            if sig is not None and sig == std:
                indistinguishable.append(horizon)
    return {"by_horizon": by_horizon,
            "indistinguishable_from_standard": indistinguishable}
