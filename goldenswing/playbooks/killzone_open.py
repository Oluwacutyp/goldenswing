"""KillzoneOpenPlaybook — session-open drive: range break + retest (ICT).

Definition (precise, causal, no repainting):

The day partitions into DST-aware sessions (reader/session_timeframes:
asia -> london -> overlap -> newyork -> off).  Every session open
trades the same structure (extension measured 2026-12-12,
gs-coverage-blind-verify: asia extras 83 +34.26R, newyork 26
+22.24R, both halves positive; off-hours stays gated, n=8 with
a negative second half):

  1. PRE-RANGE — the high/low of the session block that just ended:
     the block that just ended (off block for the Asia open, Asia
     for London, London for overlap, overlap for New York).  The
     pre-range is fixed at the session
     boundary, before any open-drive bar can touch it.
  2. BREAKOUT — in the opening session, a bar CLOSES beyond the
     pre-range edge with displacement (body >= 0.5 x ATR14).  The
     first edge broken wins; the other edge is then void (a later
     close beyond the opposite edge kills the drive).
  3. RETEST — within 6 bars after the breakout, in the same session,
     a bar pulls back to the broken edge: its low touches the edge
     (low <= edge, within a 0.5 ATR wick tolerance below it) and its
     close holds the edge (close >= edge).  The retest is the entry:
     price came back to the broken range edge and held.
  4. ENTRY — on the retest bar's close, at the broken edge.  Stop =
     the pullback extreme (lowest low since the breakout bar) -
     0.25 ATR.  Invalidation = a close below the pullback extreme
     (the retest failed).  Target = 1.5R fixed (shared exit
     discipline, playbooks/common.py).

The setup dies at the session boundary or 6 bars after the breakout
without a retest — an open drive that never retests is not chased.

Why this is not trendline_retest: trendline retest enters on a
return touch of a broken TRENDLINE (a diagonal, any session).  The
killzone open enters on a return touch of a SESSION-RANGE edge at a
session open (a horizontal).  Different levels,
different clock.

Exits: shared discipline (common.py) — stop = invalidation +/- 0.25
ATR, target 1.5R, invalidation exit at close, 48-bar max hold.

ROSTER Wave-1 Group A (audit §6): the fixed 1.5R target is A/B'd
against the Nina ladder (``simulate_ladder_exit``): TP1 at the first
opposing pool/structure at or beyond the 1.50R floor, TP2 at the next
structure, TP3 an open runner (50/25/25, the S1 shared mechanism —
``live.shared_mechanisms.declare_ladder``; this lane builds no second
ladder).  The 1.50R floor is the conservative fallback from hot
scalp, NOT a Paul/Nina number — no record settles one.  The ladder
is declared at the entry bar from swings confirmed by then; the
entry, stop, invalidation and the frozen 1.5R control target are
untouched.  The absorption read (Paul §7: volume + displacement
against the broken edge) rides the setup as scored evidence only —
never a gate.  See ``tests/test_gs_roster_killzone_judas.py`` for
the A/B and the adoption rule.

VALIDATION (scripts/validate_new_playbooks.py, OANDA XAUUSD H1
2024-10 -> 2026-10, 11987 bars): 191 trades, 69% win, total R +108.2,
PF 2.23, avg +0.57R, maxDD -13.1R, positive in BOTH halves (+56.8 /
+51.4).  PASSES the iron rule cleanly — the strongest new setup.

ROSTER Wave-1 Group A A/B (tests/test_gs_roster_killzone_judas.py,
same window, halves split at bar 5993): fixed-1.5R control 191
trades +108.2R PF 2.23 (H1 +56.8 / H2 +51.4); Nina ladder 191
trades +198.6R PF 2.63 (H1 +167.5 PF 3.60 / H2 +31.1 PF 1.54).
Full-window improves (+90.5R) but OOS (H2) REGRESSES on both
total R (-20.3R) and PF (-0.74) — the ladder's H1 blowout does not
carry to H2, so the pre-registered adoption rule (OOS must improve
on R AND PF) REJECTS the ladder.  DEFAULT_EXIT_MODE stays
"control": the fixed 1.5R exit stands; the ladder arm remains
available (exit_mode="ladder") for a future re-test.  TP1 sits at
median 2.18R (p75 3.80R, 31% >= 3R) — the 1-2-bar burst (median
hold 1 bar, 82% of MFE reached by bar 1) evaporates before the
distant pool pays, and the ladder exits 109/191 trades at
invalidation.  Holding horizon (control arm): median hold 1 bar,
p90 2, max 23; 99% of MFE reached by bar 12; 48-bar max hold KEPT
(a shorter hold is a follow-up A/B, not this lane's change).
Absorption on the window: 134 absorbed / 48 partial / 9 none
(scored evidence only; calibration out of scope).
FLOOR-AWARE SELECTION (2026-12-12, scripts/floor_repair_replay.py,
real MT5 export 2025-12-01 -> 2026-12-11, $0.24 spread, halves):
the retest rule caps the pullback extreme within 0.5 ATR of the
edge, so the produced invalidation (median 0.19x ATR) almost
never clears the geometry floor — 18/198 passed, and the
floor-passing subset earned +0.331R (n=18, PF 1.67).  Repair at
production: when the pullback invalidation is inside 0.50x ATR,
select the nearest structural level behind the edge in
[0.50, 1.50]x ATR (confirmed swing / pre-range midpoint /
opposite edge; common.floor_aware_invalidation), stop beyond
it, target 1.5R of the repaired risk; abstain when no level
qualifies.  Repaired population: 189 produced, all floor-pass,
+0.395R PF 1.84 total +74.6R, halves +0.504/+0.291 — expectancy
above the old floor-passing subset, no dilution.  Entry-at-close
was measured and rejected (-0.124R).  The floor is untouched.

Executes.
"""
from __future__ import annotations

import copy

import numpy as np

from ..contextmap import HuntingGround
from ..golden.detector import GoldenSignal
from ..backtest.harness import Outcome
from ..live.shared_mechanisms import (
    R_FLOOR, LadderDeclaration, declare_ladder)
from ..reader.session_timeframes import session_of
from .base import Candidate, EngineContext, Playbook
from .common import (FLOOR_MIN_INVALIDATION_ATR, MAX_HOLD_BARS,
                     STOP_BUFFER_ATR, TARGET_R, confirmed_swings,
                     SPREAD, floor_aware_invalidation, simulate_exit_stamped)
from ..live.atr import FrameAtr
from .signal_sanity import (
    bar_index, context_of, facts_keys_ok, facts_match_signal, fin,
    fin_pos, frame_meta_ok, geometry_facts_ok, instrument_ok,
    safe_echo, signal_sane, snapshot_signal)
from .live_band import frame_spacing_ok
from .sweep_reversal import (
    facts_bound_r12, facts_clean_r12, strict_band_ok)

import math

import pandas as _pd


_EXACT_NUMBERS = (int, float, np.float16, np.float32, np.float64,
                  np.int8, np.int16, np.int32, np.int64,
                  np.uint8, np.uint16, np.uint32, np.uint64)
_EXACT_INTS = (int, np.int8, np.int16, np.int32, np.int64,
               np.uint8, np.uint16, np.uint32, np.uint64)


def _fin(x) -> float | None:
    """Finite float; bool/string/subclass are not numbers.

    A float subclass overriding __float__/__eq__ answers
    differently per read (round10 callback mutation): only
    exact producer scalar types are numbers here."""
    if type(x) not in _EXACT_NUMBERS:
        return None
    try:
        v = float(x)
    except OverflowError:  # huge int is absent (round12)
        return None
    return v if math.isfinite(v) else None


def _dir_exact(d) -> bool:
    return type(d) in _EXACT_INTS and int(d) in (1, -1)


def _bar_sound(o, h, l, c, t, slack_frac: float = 0.0) -> bool:
    if type(t) not in _EXACT_INTS or int(t) < 0:
        return False
    try:
        vals = [_fin(o[t]), _fin(h[t]), _fin(l[t]), _fin(c[t])]
    except (TypeError, ValueError, IndexError, OverflowError,
            KeyError):
        return False
    if any(v is None or v <= 0 or v > 1e7 for v in vals):
        return False
    # A possible bar: open/close inside [low, high] (round10:
    # an impossible close outside the range minted a setup
    # from a bar that never traded there).
    slack = vals[3] * slack_frac
    return vals[2] - slack <= min(vals[0], vals[3]) \
        and max(vals[0], vals[3]) <= vals[1] + slack


def _clock_ok(df) -> bool:
    # Duplicated stamps are one bar replayed, never two bars
    # (geo5c): breakout + retest on the same timestamp minted a
    # setup from a single bar.  Shared by killzone_open + judas.
    idx = getattr(df, "index", None)
    return isinstance(idx, _pd.DatetimeIndex) and not idx.hasnans \
        and idx.is_monotonic_increasing and not idx.has_duplicates


#: A bar gap beyond this is a new epoch (weekend/holiday): the
#: pre-range / armed setup from before it is stale, never armed
#: or retested across it.  Normal H1 gaps (daily break) are ~2h.
MAX_BAR_GAP_SECONDS = 26 * 3600


def _stamp_epoch(ts) -> float | None:
    """Epoch seconds of an exact stamp, else None (absent bar)."""
    from datetime import datetime as _dt
    if not isinstance(ts, _dt):
        return None
    try:
        stamp = _pd.Timestamp(ts)
        if _pd.isna(stamp):
            return None
        if stamp.tzinfo is None:
            stamp = stamp.tz_localize("UTC")
        return float(stamp.timestamp())
    except Exception:  # noqa: BLE001 — degenerate clock absent
        return None


def _int_or(x, default):
    if isinstance(x, bool):
        return default
    try:
        return int(x)
    except (TypeError, ValueError, OverflowError):
        return default


#: Validated instruments (XAUUSD H1, like the other sleeves).
VALIDATED_INSTRUMENTS = ("XAUUSD", "GC=F")
#: Base score is a documented placeholder, NOT a measured score — the
#: sleeve is validated by R totals, not by scoring (fvg_limit rule).
SLEEVE_BASE_SCORE = 60.0
#: Breakout bar: body >= this x ATR14 (displacement, not a wick).
BREAKOUT_BODY_ATR = 0.5
#: Retest window after the breakout bar (bars).
RETEST_BARS = 6
#: Retest wick tolerance below the broken edge (x ATR).
RETEST_TOLERANCE_ATR = 0.5
#: Sessions that arm an open-drive setup.  Extended 2026-12-12
#: (owner order; coverage-blind A/B: asia +34.26R n=83, newyork
#: +22.24R n=26 extras, both halves positive).  Off stays gated.
OPEN_SESSIONS = ("asia", "london", "overlap", "newyork")
#: Default exit arm for candidates(): "control" (fixed 1.5R, the
#: validated exit) or "ladder" (Nina ladder).  Set by the Wave-1
#: Group A A/B in tests/test_gs_roster_killzone_judas.py — the
#: ladder is adopted only on OOS improvement (see the test's
#: pre-registered rule); until then the control stays the default.
DEFAULT_EXIT_MODE = "control"
#: Absorption read: volume lookback (bars before the retest bar)
#: for the median-volume ratio.
ABSORPTION_VOLUME_LOOKBACK = 20
#: Absorption read: the close must sit this far (x ATR) off the
#: touched extreme to count as displacement against the level —
#: the repo's own STOP_BUFFER_ATR (0.25), not an invented number.
ABSORPTION_REJECTION_ATR = STOP_BUFFER_ATR


def structural_levels_ahead(high, low, entry: float, direction: int,
                            up_to: int, lookback: int = 200
                            ) -> list[float]:
    """Confirmed swing levels ahead of ``entry``, nearest first.

    Causal: only swings confirmed by bar ``up_to`` (the caller
    passes ``entry_bar - 3`` — a swing at ``i`` is confirmed once
    ``i + 3`` bars have closed).  Longs read swing highs above the
    entry (opposing pools / resistance); shorts read swing lows
    below it.  Pure function of closed bars — no repainting.
    """
    entry_f = _fin(entry)
    if not _dir_exact(direction) or entry_f is None \
            or entry_f <= 0 or type(up_to) not in _EXACT_INTS \
            or type(lookback) not in _EXACT_INTS \
            or not 1 <= int(lookback) <= 100000:
        return []
    try:
        highs, lows = confirmed_swings(
            high, low, int(up_to), n=3, lookback=int(lookback))
    except Exception:  # noqa: BLE001 - forged arrays absent
        return []
    # Levels on this instrument's scale only, deduped: a
    # foreign-scale swing (silver level on a gold entry) is
    # not an opposing pool, and a duplicated level is one.
    raw = highs if direction == 1 else lows
    levels = sorted({
        _fin(p) for (_i, p) in raw
        if _fin(p) is not None
        and entry_f * 0.5 <= _fin(p) <= entry_f * 2.0
        and (_fin(p) - entry_f) * direction > 0},
        reverse=direction < 0)
    return levels


def declare_nina_ladder(*, entry: float, stop: float, direction: int,
                        levels_ahead=()) -> LadderDeclaration:
    """Floor-aware Nina ladder declaration, on the S1 shared
    mechanism (``live.shared_mechanisms.declare_ladder``).

    TP1 is the first opposing pool/structure at or beyond the
    1.50R floor; TP2 is the next structure beyond TP1 (1.0R step),
    else the next R rung; TP3 is the open runner.  With no pool
    clearing the floor, TP1 is the floor rung itself (entry +/-
    1.50R) — never a sub-floor pool, never the raw S1 1.0R R-rung
    fallback.  Fractions are the desk's standing 50/25/25.

    The 1.50R floor is the conservative fallback from hot scalp,
    NOT a Paul/Nina number — no record settles one
    (``shared_mechanisms.R_FLOOR_NOTE``).
    """
    entry_f, stop_f = _fin(entry), _fin(stop)
    if not _dir_exact(direction) or entry_f is None \
            or stop_f is None or entry_f <= 0 or stop_f <= 0:
        return LadderDeclaration(None, None, None, [])
    entry, stop = entry_f, stop_f
    risk = (entry - stop) * direction
    if risk < entry * 1e-5 or risk > entry * 0.05:
        return LadderDeclaration(None, None, None, [])
    if type(levels_ahead) not in (list, tuple) \
            or len(levels_ahead) > 1000:
        # A generator/evil roster is consumed once and can
        # mutate between reads; levels are plain data.
        return LadderDeclaration(None, None, None, [])
    structural = []
    for lv in levels_ahead:
        value = _fin(lv)
        if value is None or value > entry * 2.0 \
                or value < entry * 0.5:
            # One forged/foreign level poisons the declaration:
            # silently skipping it re-plans the ladder around
            # a level nobody measured (round10).
            return LadderDeclaration(None, None, None, [])
        if (value - entry) * direction >= R_FLOOR * risk \
                and value not in structural:
            structural.append(value)
    if structural:
        lad = declare_ladder(entry=entry, stop=stop,
                             direction=direction,
                             structural_levels=structural)
        if lad.tp1 is not None:
            return lad
        # A level exactly at the floor can miss the shared
        # declaration's >= test by float dust; fall through to
        # the floor rung rather than declaring no ladder.
    # No declared target: the shared plain R-rung ladder is
    # floored at TP1 +1.50R (passing the floor price as a
    # declared target re-tests it against the same floor and
    # float dust refuses the rung it just computed).
    return declare_ladder(entry=entry, stop=stop, direction=direction)


def simulate_ladder_exit(direction: int, entry: float, stop: float,
                         invalidation: float, ladder,
                         o, h, l, c, start_idx: int,
                         max_hold: int = MAX_HOLD_BARS
                         ) -> tuple | None:
    """Walk-forward Nina-ladder exit machine (ladder semantics).

    Same discipline as ``common.simulate_exit`` (invalidation first
    — a close through the structural level exits the remainder at
    that close — then stop; stop wins a same-bar stop+target), with
    the fixed target replaced by the declared ladder: TP1 banks
    50% at its level, TP2 banks 25%, the runner (25%) is OPEN — it
    exits only on an invalidation close, the stop, or the max hold.
    The runner has no price target; the ladder's runner price is a
    planning rung, never an exit.

    Returns ``(r_multiple, exit_idx, reason, r_gross, risk,
    spread)`` — producer stamp, r_multiple ==
    r_gross - spread/risk — or None when the trade
    is unresolved after ``max_hold`` bars with NOTHING banked —
    dropped, never booked, exactly as ``simulate_exit`` drops an
    unresolved fixed-target trade.  When legs HAVE banked and the
    runner is still open at the max-hold bar, the runner exits at
    that bar's close (reason "max_hold") — banked R is real and is
    never discarded.  The drop rule is what keeps the A/B
    apples-to-apples: the same entry set, the same drop rule for
    unbanked trades, only the exit differs.  One asymmetry remains
    and is honest, not an artifact: a trade that banks the control's
    1.5R but never reaches TP1 / invalidation / stop within the
    hold resolves in the control arm and drops in the ladder arm —
    the ladder held past 1.5R for a further pool and never got
    there, so the 1.5R is given up.  The A/B measures exactly that
    trade-off.
    """
    if not _dir_exact(direction) or _fin(entry) is None \
            or _fin(stop) is None or _fin(invalidation) is None \
            or entry <= 0 or stop <= 0 or invalidation <= 0 \
            or isinstance(start_idx, bool) \
            or not isinstance(start_idx, (int, np.integer)) \
            or isinstance(max_hold, bool) \
            or not isinstance(max_hold, (int, np.integer)) \
            or not 1 <= max_hold <= 100000 \
            or not 0 <= start_idx <= 10000000:
        return None
    entry, stop, invalidation = _fin(entry), _fin(stop), \
        _fin(invalidation)
    risk = (entry - stop) * direction
    if risk < entry * 1e-5 or risk > entry * 0.05 \
            or (entry - invalidation) * direction <= 0:
        return None
    # Legs strict (geo4): a declared tp1/tp2 leg that is corrupt,
    # duplicated, behind/at entry, or out of order refuses the
    # whole exit — silently skipping it re-plans the trade, and
    # a behind leg used to "bank" on the first bar.  The leg's
    # stored r_multiple is NEVER trusted (a stale/forged 100R
    # banked 100R); R is recomputed from the fill price below.
    legs = []
    seen_roles: set[str] = set()
    raw_legs = getattr(ladder, "legs", None) if ladder is not None \
        else None
    if not isinstance(raw_legs, (list, tuple)):
        return None
    if len(raw_legs) > 3:
        return None
    for leg in raw_legs:
        if type(leg) is not dict or not facts_keys_ok(
                leg, ("role", "price", "fraction")) \
                or not facts_clean_r12(leg):
            return None
        role = leg.get("role")
        if role == "runner":
            if "runner" in seen_roles:
                return None  # duplicated runner is two exits
            seen_roles.add("runner")
            continue  # open runner: planning rung, never an exit
        if role not in ("tp1", "tp2") or role in seen_roles:
            return None
        seen_roles.add(role)
        price, frac = _fin(leg.get("price")), _fin(leg.get("fraction"))
        if price is None or price <= 0 or frac is None \
                or not 0 < frac <= 1 \
                or (price - entry) * direction < entry * 1e-5:
            return None
        legs.append({"role": role, "price": price, "fraction": frac})
    legs.sort(key=lambda leg: (leg["price"] - entry) * direction)
    if not legs or "tp1" not in seen_roles \
            or [leg["role"] for leg in legs] != sorted(
                r for r in seen_roles if r != "runner") \
            or sum(leg["fraction"] for leg in legs) > 0.75 + 1e-9 \
            or any(not entry * 0.5 <= leg["price"] <= entry * 2.0
                   for leg in legs):
        return None
    if len(legs) == 2 and (legs[1]["price"] - legs[0]["price"]) \
            * direction <= 0:
        return None
    banked_r = 0.0
    banked_frac = 0.0
    banked: set[str] = set()
    n = len(c)
    last_bar = start_idx + max_hold
    spread = float(SPREAD)
    cost_r = spread / risk
    for k in range(start_idx + 1, min(last_bar + 1, n)):
        if not _bar_sound(o, h, l, c, k, slack_frac=0.05):
            return None  # corrupt bar in the walk: outcome void,
            # never skipped so a later bar can bank through it
        # intrabar stop first (gap fills at open); invalidation
        # close is bar-end knowledge, checked after legs below.
        if direction == 1 and l[k] <= stop:
            rem = 1.0 - banked_frac
            fill = min(float(o[k]), stop)
            _gross = banked_r + rem * (fill - entry) / risk
            return (_gross - cost_r, k, "stop", _gross,
                    float(risk), spread)
        if direction == -1 and h[k] >= stop:
            rem = 1.0 - banked_frac
            fill = max(float(o[k]), stop)
            _gross = banked_r + rem * (entry - fill) / risk
            return (_gross - cost_r, k, "stop", _gross,
                    float(risk), spread)
        for leg in legs:
            role = leg["role"]
            if role in banked:
                continue
            hit = (direction == 1 and h[k] >= leg["price"]) \
                or (direction == -1 and l[k] <= leg["price"])
            if hit:
                banked.add(role)
                frac = leg["fraction"]
                banked_frac += frac
                # R recomputed from the fill (gap through the leg
                # fills at the open), never the stored r_multiple.
                fill = (max(float(o[k]), leg["price"])
                        if direction == 1
                        else min(float(o[k]), leg["price"]))
                banked_r += frac * direction * (fill - entry) / risk
        if (direction == 1 and c[k] < invalidation) or \
                (direction == -1 and c[k] > invalidation):
            rem = 1.0 - banked_frac
            _gross = (banked_r + rem * (c[k] - entry)
                      * direction / risk)
            return (_gross - cost_r, k, "invalidation",
                    _gross, float(risk), spread)
        if k == last_bar and banked_frac > 0:
            # Max hold with legs banked: the open runner exits at
            # this bar's close (invalidation/stop/legs above already
            # had precedence on this bar).
            rem = 1.0 - banked_frac
            _gross = (banked_r + rem * (c[k] - entry)
                      * direction / risk)
            return (_gross - cost_r, k, "max_hold",
                    _gross, float(risk), spread)
    return None


def absorption_read(o, h, l, c, v, t: int, level: float,
                    direction: int, atr_value: float) -> dict:
    """Paul §7 absorption read at a level, on one bar (the retest
    bar): who is fading the level, and did the level hold?

    - volume_ratio: this bar's volume / median volume of the prior
      20 bars (>= 1.0 = above-median volume AT the level — sellers
      hitting into buyers, or the mirror).
    - rejection_atr: how far the close sits off the touched extreme
      (long: close - low; short: high - close), in ATR — the
      displacement back against the level.
    - body_atr: the bar's body in the fade direction, in ATR.
    - score: 0-2 (one point for above-median volume, one for a
      rejection >= 0.25 ATR); "absorbed" at 2, "partial" at 1,
      "none" at 0.  Without volume the read is "unavailable"
      (score None) — the read is volume + displacement, and a
      displacement-only number is not the same read.

    SCORED EVIDENCE ONLY — never a gate, never a veto, never a
    score change.  The setup fires (or not) on its own chain;
    this read rides the thesis and the context so the next
    calibration can weigh it.
    """
    unavailable = {"volume_ratio": None, "rejection_atr": 0.0,
                   "body_atr": 0.0, "score": None,
                   "read": "unavailable"}
    try:
        n_bars = len(c)
    except Exception:  # noqa: BLE001 - junk arrays absent
        return unavailable
    if not _dir_exact(direction) or type(t) not in _EXACT_INTS \
            or t < 0 or t >= n_bars or not _bar_sound(o, h, l, c, t):
        return unavailable
    direction = int(direction)
    level_f, a = _fin(level), _fin(atr_value)
    close_f = _fin(c[t])
    if level_f is None or close_f is None \
            or not close_f * 0.5 <= level_f <= close_f * 2.0 \
            or a is None or a < close_f * 1e-5 \
            or a > close_f * 0.05:
        # A foreign level / forged ATR scale is no absorption
        # read at this level (round10).
        return unavailable
    if a > 0:
        if direction == 1:
            rejection = (float(c[t]) - float(l[t])) / a
        else:
            rejection = (float(h[t]) - float(c[t])) / a
        body = (float(c[t]) - float(o[t])) * direction / a
    else:
        rejection = 0.0
        body = 0.0
    volume_ratio = None
    if v is not None and t < len(v):
        vols = [x for x in (_fin(x) for x in
                v[max(0, t - ABSORPTION_VOLUME_LOOKBACK):t])
                if x is not None and x >= 0]
        vt = _fin(v[t])
        if len(vols) >= 5 and vt is not None and vt >= 0:
            med = float(np.median(vols))
            if med > 0:
                volume_ratio = vt / med
    if not (math.isfinite(rejection) and math.isfinite(body)
            and abs(rejection) <= 100.0 and abs(body) <= 100.0) \
            or (volume_ratio is not None
                and not 0.0 <= volume_ratio <= 10000.0):
        return unavailable
    if volume_ratio is None:
        return {"volume_ratio": None, "rejection_atr": rejection,
                "body_atr": body, "score": None,
                "read": "unavailable"}
    score = 0
    if volume_ratio >= 1.0:
        score += 1
    if rejection >= ABSORPTION_REJECTION_ATR:
        score += 1
    read = ("absorbed" if score == 2 else
            "partial" if score == 1 else "none")
    return {"volume_ratio": volume_ratio, "rejection_atr": rejection,
            "body_atr": body, "score": score, "read": read}



def nested_facts_ok(c, d, entry, stop, target=None) -> bool:
    """Ladder/absorption/floor-repair nested facts describe
    this trade (round12): a forged ladder at price 1.0 or an
    absorption read of 1e9 ATR beside honest geometry is a
    second, contradictory setup in the journal."""
    if type(c) is not dict or d not in (1, -1) \
            or entry is None or stop is None:
        return False
    risk = (entry - stop) * d
    if not entry * 1e-5 <= risk <= entry * 0.05:
        return False
    ladder = c.get("ladder")
    if ladder is not None:
        if type(ladder) is not dict or not set(ladder) <= {
                "tp1", "tp2", "runner", "legs", "fractions"}:
            return False
        legs = ladder.get("legs")
        if type(legs) not in (list, tuple) or len(legs) > 3 \
                or ladder.get("fractions") not in (
                    [0.5, 0.25, 0.25], (0.5, 0.25, 0.25)):
            return False
        seen = {}
        for leg in legs:
            if type(leg) is not dict or not set(leg) <= {
                    "role", "price", "fraction", "r_multiple",
                    "source"}:
                return False
            role = leg.get("role")
            price, frac = _fin(leg.get("price")), _fin(
                leg.get("fraction"))
            mult = _fin(leg.get("r_multiple"))
            if role not in ("tp1", "tp2", "runner") \
                    or role in seen or price is None \
                    or frac is None or mult is None \
                    or not 0 < frac <= 1 \
                    or (price - entry) * d < entry * 1e-5 \
                    or not entry * 0.5 <= price <= entry * 2.0 \
                    or abs(mult - (price - entry) * d / risk) \
                    > 0.01:
                return False
            seen[role] = price
        for role in ("tp1", "tp2", "runner"):
            value = ladder.get(role)
            if value is None:
                if role in seen:
                    return False
            elif _fin(value) is None or seen.get(role) != _fin(
                    value):
                return False
        ordered = [seen[r] for r in ("tp1", "tp2", "runner")
                   if r in seen]
        if ordered != sorted(ordered, reverse=d < 0):
            return False
    absorption = c.get("absorption")
    if absorption is not None:
        if type(absorption) is not dict \
                or not set(absorption) <= {
                    "volume_ratio", "rejection_atr", "body_atr",
                    "score", "read"}:
            return False
        vol = absorption.get("volume_ratio")
        rej = _fin(absorption.get("rejection_atr"))
        body = _fin(absorption.get("body_atr"))
        score = absorption.get("score")
        read = absorption.get("read")
        if (vol is not None and (_fin(vol) is None
                or not 0.0 <= _fin(vol) <= 10000.0)) \
                or rej is None or body is None \
                or abs(rej) > 100.0 or abs(body) > 100.0 \
                or score not in (None, 0, 1, 2) \
                or type(score) is float \
                or read != {None: "unavailable", 0: "none",
                            1: "partial", 2: "absorbed"}.get(
                                score):
            return False
    repair = c.get("floor_repair")
    if repair is not None:
        if type(repair) is not dict or not set(repair) <= {
                "invalidation_orig", "invalidation_orig_atr",
                "invalidation_structural",
                "invalidation_structural_atr", "source"} \
                or repair.get("source") != "structural_level":
            return False
        orig = _fin(repair.get("invalidation_orig"))
        structural = _fin(repair.get("invalidation_structural"))
        if orig is None or structural is None \
                or not entry * 0.9 <= orig <= entry * 1.1 \
                or not entry * 0.9 <= structural <= entry * 1.1 \
                or structural != _fin(c.get("invalidation")):
            return False
        for key in ("invalidation_orig_atr",
                    "invalidation_structural_atr"):
            value = _fin(repair.get(key))
            if value is None or not -10.0 <= value <= 10.0:
                return False
    return True


def _restored_armed(arm, block_session) -> dict | None:
    """A restored armed setup, coherent or absent (geo5c).

    The breakout edge must BE the pre-range edge for its
    direction (a restored edge at 50 under a 100-110 pre-range
    minted a far entry outside the zone), indices exact and
    ordered, pullback on the loss side of the edge, session the
    live block session.  Extra keys are stripped."""
    if type(arm) is not dict or not set(arm) <= {
            "session", "pre_low", "pre_high", "armed_idx",
            "breakout", "pullback"} or not facts_keys_ok(
            arm, ("session", "pre_low", "pre_high", "armed_idx",
                  "breakout", "pullback")) \
            or not facts_clean_r12(arm):
        return None
    if arm.get("session") not in OPEN_SESSIONS \
            or arm.get("session") != block_session:
        return None
    pre_high, pre_low = _fin(arm.get("pre_high")), _fin(arm.get("pre_low"))
    armed_idx = arm.get("armed_idx")
    if pre_high is None or pre_low is None \
            or not pre_high - pre_low > pre_high * 1e-9 \
            or pre_high - pre_low > pre_high * 0.10 \
            or not pre_low > 0 \
            or type(armed_idx) not in _EXACT_INTS \
            or not 0 <= int(armed_idx) <= 10 ** 6:
        return None
    out = {"session": arm["session"], "pre_low": pre_low,
           "pre_high": pre_high, "armed_idx": int(armed_idx),
           "breakout": None, "pullback": None}
    br = arm.get("breakout")
    if br is None:
        return out if arm.get("pullback") is None else None
    if type(br) is not dict or not set(br) <= {
            "direction", "edge", "idx"} or not facts_keys_ok(
            br, ("direction", "edge", "idx")):
        return None
    d, edge, idx = br.get("direction"), _fin(br.get("edge")), br.get("idx")
    if not _dir_exact(d) or edge is None \
            or type(idx) not in _EXACT_INTS \
            or not armed_idx <= int(idx) <= armed_idx + 24:
        return None
    d = int(d)
    if edge != (pre_high if d == 1 else pre_low):
        return None
    pb = arm.get("pullback")
    if pb is not None:
        pb = _fin(pb)
        # Pullback inside the pre-range (round11): through the
        # opposite edge the drive already failed — a restored
        # pullback there mints invalidation beyond the range
        # the setup claims to retest.  Breakout likewise
        # inside its opening session (24 H1 bars is generous),
        # never 1000 bars after arming.
        if pb is None or pb <= 0 or (edge - pb) * d < 0 \
                or not pre_low <= pb <= pre_high:
            return None
    out["breakout"] = {"direction": d, "edge": edge, "idx": int(idx)}
    out["pullback"] = pb
    return out


class _Engine:
    """Streaming killzone-open detector: session blocks + armed setups."""

    def __init__(self) -> None:
        self._frame_atr = FrameAtr()  # one Wilder ATR series per frame
        self.block_session: str | None = None
        self.block_high: float = float("-inf")
        self.block_low: float = float("inf")
        self.armed: dict | None = None
        self._last_epoch: float | None = None

    def process(self, o, h, l, c, t: int, collect: bool,
                ts=None, v=None) -> list[dict]:
        out: list[dict] = []
        if ts is None:
            return out
        epoch = _stamp_epoch(ts[t])
        if epoch is None:
            return out  # junk stamp: absent bar, no session fact
        if self._last_epoch is not None and (
                epoch <= self._last_epoch
                or epoch - self._last_epoch > MAX_BAR_GAP_SECONDS):
            # Duplicated/reversed stamp or weekend/holiday gap:
            # stale block + armed setup die; this bar starts a
            # fresh block, never arms from the stale pre-range.
            self.block_session = None
            self.block_high = float("-inf")
            self.block_low = float("inf")
            self.armed = None
        self._last_epoch = epoch
        sess = session_of(ts[t])[0]
        sound = _bar_sound(o, h, l, c, t)
        # --- session-block bookkeeping (runs on EVERY bar, ATR or
        # not).  A corrupt bar still marks the session boundary
        # (a time fact) but contributes no extreme: unknown is not
        # a range edge, and an inf high must not poison the block.
        if sess != self.block_session:
            if sess in OPEN_SESSIONS and self.block_session is not None \
                    and math.isfinite(self.block_high) \
                    and math.isfinite(self.block_low) \
                    and self.block_high > self.block_low > 0:
                self.armed = {
                    "session": sess,
                    "pre_low": self.block_low, "pre_high": self.block_high,
                    "breakout": None, "pullback": None,
                    "armed_idx": t}
            else:
                self.armed = None
            self.block_session = sess
            self.block_high = float(h[t]) if sound else float("-inf")
            self.block_low = float(l[t]) if sound else float("inf")
        elif sound:
            self.block_high = max(self.block_high, float(h[t]))
            self.block_low = min(self.block_low, float(l[t]))
        if not sound:
            return out
        a = self._frame_atr.at(h, l, c, t)
        if not math.isfinite(a) or a <= 0 or self.armed is None:
            return out
        if sess != self.armed["session"]:
            return out  # setup belongs to its opening session only
        arm = self.armed
        body = abs(float(c[t] - o[t]))
        if arm["breakout"] is None:
            # First edge broken wins (needs displacement).
            if body >= BREAKOUT_BODY_ATR * a:
                if float(c[t]) > arm["pre_high"]:
                    arm["breakout"] = {"direction": 1,
                                       "edge": arm["pre_high"],
                                       "idx": t}
                    arm["pullback"] = None
                elif float(c[t]) < arm["pre_low"]:
                    arm["breakout"] = {"direction": -1,
                                       "edge": arm["pre_low"],
                                       "idx": t}
                    arm["pullback"] = None
            return out
        br = arm["breakout"]
        d = br["direction"]
        # Drive failed: close beyond the OPPOSITE pre-range edge.
        if (d == 1 and float(c[t]) < arm["pre_low"]) or \
                (d == -1 and float(c[t]) > arm["pre_high"]):
            self.armed = None
            return out
        # Retest window: 6 bars after the breakout bar, same session.
        if t - br["idx"] > RETEST_BARS:
            self.armed = None
            return out
        # Track the pullback extreme (bars AFTER the breakout bar).
        if d == 1:
            arm["pullback"] = float(l[t]) if arm["pullback"] is None \
                else min(arm["pullback"], float(l[t]))
        else:
            arm["pullback"] = float(h[t]) if arm["pullback"] is None \
                else max(arm["pullback"], float(h[t]))
        if t <= br["idx"]:
            return out  # retest must come strictly after the breakout
        tol = RETEST_TOLERANCE_ATR * a
        if d == 1 and float(l[t]) <= br["edge"] \
                and float(l[t]) >= br["edge"] - tol \
                and float(c[t]) >= br["edge"]:
            setup = self._setup(arm, a, t, o, h, l, c, v)
            self.armed = None
            if collect and setup is not None:
                out.append(setup)
        elif d == -1 and float(h[t]) >= br["edge"] \
                and float(h[t]) <= br["edge"] + tol \
                and float(c[t]) <= br["edge"]:
            setup = self._setup(arm, a, t, o, h, l, c, v)
            self.armed = None
            if collect and setup is not None:
                out.append(setup)
        return out

    @staticmethod
    def _setup(arm: dict, a: float, t: int, o, h, l, c,
               v=None) -> dict | None:
        br = arm["breakout"]
        d = br["direction"]
        entry = br["edge"]
        invalidation_orig = arm["pullback"]
        invalidation = invalidation_orig
        # Floor-aware selection (2026-12-12, measured — see
        # module docstring): the retest rule caps the pullback
        # extreme within 0.5 ATR of the edge, so the produced
        # invalidation almost never clears the geometry floor
        # (18/198 passed).  When it does not, select the
        # nearest structural level behind the edge that does
        # (confirmed swing, pre-range midpoint, opposite edge);
        # abstain when none qualifies.  The floor itself is
        # untouched.
        floor_repair = None
        if (entry - invalidation) * d \
                < FLOOR_MIN_INVALIDATION_ATR * a:
            midpoint = (arm["pre_low"] + arm["pre_high"]) / 2.0
            opposite = arm["pre_low"] if d == 1 else arm["pre_high"]
            structural = floor_aware_invalidation(
                h, l, entry, d, a, t,
                extra_levels=(midpoint, opposite))
            if structural is None:
                return None
            floor_repair = {
                "invalidation_orig": float(invalidation_orig),
                "invalidation_orig_atr": round(
                    (entry - invalidation_orig) * d / a, 3),
                "invalidation_structural": float(structural),
                "invalidation_structural_atr": round(
                    (entry - structural) * d / a, 3),
                "source": "structural_level"}
            invalidation = structural
        stop = invalidation - d * STOP_BUFFER_ATR * a
        risk = (entry - stop) * d
        if d not in (1, -1) or not all(
                math.isfinite(x) for x in
                (entry, stop, invalidation, risk, a)) or risk <= 0:
            return None
        # Nina ladder, declared at the entry bar from swings
        # confirmed by then (first opposing pool/structure >= the
        # 1.50R floor, next structure, open runner).  The entry,
        # stop, invalidation and the frozen 1.5R control target
        # are untouched by the declaration.
        levels = structural_levels_ahead(h, l, entry, d, t - 3)
        ladder = declare_nina_ladder(entry=entry, stop=stop,
                                     direction=d, levels_ahead=levels)
        # Absorption read at the broken edge (Paul §7): volume +
        # displacement against the level on the retest bar — scored
        # evidence only, never a gate.
        absorption = absorption_read(o, h, l, c, v, t, entry, d, a)
        return {
            "direction": d, "entry": float(entry), "stop": float(stop),
            "invalidation": float(invalidation),
            "target": float(entry + TARGET_R * risk * d),
            "session": arm["session"],
            "pre_low": arm["pre_low"], "pre_high": arm["pre_high"],
            "breakout_idx": br["idx"], "retest_idx": t, "atr": a,
            "ladder": ladder.journal(),
            "absorption": absorption,
            "floor_repair": floor_repair,
        }

    def to_dict(self) -> dict:
        return {"block_session": self.block_session,
                "block_high": self.block_high,
                "block_low": self.block_low,
                # Copy, never by reference (round6): mutating
                # the exported state rewrote the live arm.
                "armed": copy.deepcopy(self.armed),
                "last_epoch": self._last_epoch}

    @classmethod
    def from_dict(cls, state: dict | None) -> "_Engine":
        eng = cls()
        if type(state) is not dict or not facts_keys_ok(
                state, ("block_session", "block_high", "block_low",
                        "armed", "last_epoch")) \
                or not facts_clean_r12(state):
            return eng
        sess = state.get("block_session")
        eng.block_session = sess if sess in (
            "asia", "london", "overlap", "newyork", "off") else None
        bh, bl = _fin(state.get("block_high")), _fin(state.get("block_low"))
        if bh is not None and bl is not None and bh > bl > 0 \
                and bh <= 1e7 and bh - bl <= bh * 0.10:
            eng.block_high, eng.block_low = bh, bl
        elif bh is not None and bl is None and 0 < bh <= 1e7 \
                and state.get("block_low") in (
                    None, float("inf")):
            eng.block_high = bh
        elif bl is not None and bh is None and 0 < bl <= 1e7 \
                and state.get("block_high") in (
                    None, float("-inf")):
            eng.block_low = bl
        # Inverted/zero-width block extremes are absent, never a
        # pre-range waiting to arm.
        le = _fin(state.get("last_epoch"))
        eng._last_epoch = le if le is not None \
            and 946684800.0 <= le <= 4102444800.0 else None
        arm = state.get("armed")
        eng.armed = _restored_armed(arm, eng.block_session)
        if eng.armed is not None:
            # Block extremes at the armed pre-range's scale
            # (round11): a foreign-scale block beside an honest
            # arm arms the NEXT session from a different
            # instrument's range.  Incoherent pair is absent.
            lo = eng.armed["pre_low"] * 0.9
            hi = eng.armed["pre_high"] * 1.1
            for extreme in (eng.block_high, eng.block_low):
                if extreme not in (float("inf"), float("-inf")) \
                        and not lo <= extreme <= hi:
                    eng.armed = None
                    eng.block_high = float("-inf")
                    eng.block_low = float("inf")
                    break
        return eng


def _to_signal(setup: dict, timestamp, exit_mode: str = "control"
               ) -> GoldenSignal:
    d = setup["direction"]
    if exit_mode == "ladder" and setup.get("ladder"):
        lad = setup["ladder"]
        targets = [t for t in (lad.get("tp1"), lad.get("tp2"))
                   if t is not None]
    else:
        targets = [setup["target"]]
    sig = GoldenSignal(
        index=setup["retest_idx"], timestamp=timestamp, direction=d,
        score=SLEEVE_BASE_SCORE, kind="killzone_open",
        factors=["killzone_open"],
        entry_zone=(setup["entry"], setup["entry"]),
        entry_ref=setup["entry"], invalidation=setup["invalidation"],
        targets=targets, atr=setup["atr"])
    sig.live_context = dict(setup)
    return sig


def _arrays(df):
    # A forged frame (string prices, impossible bars, respelled
    # twin columns) is absent, never coerced into bars
    # (round10).  The composed seams already sanitise; this
    # keeps the module's own scan honest standalone.
    try:
        from .base import sound_ohlc_frame
        if not sound_ohlc_frame(df):
            raise ValueError("unsound frame")
        cols = [df[k].to_numpy(dtype=float)
                for k in ("open", "high", "low", "close")]
        if len({len(a) for a in cols}) != 1:
            raise ValueError("ragged frame")
        return tuple(a.copy() for a in cols)
    except Exception:  # noqa: BLE001 — degenerate frame is absent
        empty = np.zeros(0)
        return empty, empty, empty, empty


def _volumes(df):
    """Volume column as a float array, or None when the frame has
    none (the absorption read then reports "unavailable")."""
    try:
        if df is None or "volume" not in df.columns:
            return None
        return df["volume"].to_numpy(dtype=float)
    except Exception:  # noqa: BLE001 — unreadable volume is absent
        return None


class KillzoneOpenPlaybook(Playbook):
    name = "killzone_open"
    description = (
        "London / NY open drive: pre-session range break with "
        "displacement, then retest of the broken edge — enter on the "
        "retest close"
    )
    live = True  # validated: PF 2.23, +108.2R, both halves positive
    live_threshold = 0.0  # every open-drive retest is graded
    context_description = (
        "XAUUSD H1, London-open and NY-open (first overlap bar) sessions "
        "only. Entry at the broken pre-range edge; stop beyond the "
        "pullback extreme +/- 0.25 ATR, or beyond the nearest "
        "structural level when the pullback sits inside the "
        "geometry floor (floor-aware selection, 2026-12-12); "
        "target 1.5R (control arm) or "
        "the Nina ladder TP1/TP2/open runner (ladder arm — see "
        "DEFAULT_EXIT_MODE); invalidation is a close through the "
        "pullback extreme; 48-bar max hold."
    )
    # The gate's single-session field cannot express two sessions:
    # "any" passes the gate, and check_live_signal enforces
    # london/overlap from the signal's own session fact.
    session_scope = "any"
    hunting_ground = HuntingGround()

    def __init__(self) -> None:
        self._engine = _Engine()
        self._processed = -1

    # ------------------------------------------------------- batch path
    def candidates(self, ctx: EngineContext,
                   exit_mode: str | None = None) -> list[Candidate]:
        """Batch scan.  ``exit_mode`` selects the exit arm:
        "control" (fixed 1.5R — the validated exit) or "ladder"
        (Nina ladder, TP1/TP2/runner).  The default is
        ``DEFAULT_EXIT_MODE``; the A/B in
        tests/test_gs_roster_killzone_judas.py compares the arms on
        the same window and the default follows its rule.  The entry
        set is identical in both arms — only the exit differs."""
        mode = DEFAULT_EXIT_MODE if exit_mode is None else exit_mode
        if type(mode) is not str or mode not in ("control", "ladder"):
            # Caller text is never echoed raw (round14):
            # a credential-shaped mode leaked whole.
            raise ValueError(
                f"killzone_open: exit_mode must be 'control' or "
                f"'ladder', got {safe_echo(mode)}")
        # Generation binds the validated universe and
        # frame meta (round14), frame read once.
        ok, reason = instrument_ok(
            ctx, VALIDATED_INSTRUMENTS, "XAUUSD H1")
        if not ok:
            self.last_error = reason
            return []
        df = getattr(ctx, "df", None)
        if not _clock_ok(df) or not frame_meta_ok(df, "H1") \
                or (len(df) >= 2
                    and not frame_spacing_ok(df, 60)):
            return []
        o, h, l, c = _arrays(df)
        v = _volumes(df)
        eng = _Engine()
        out: list[Candidate] = []
        for t in range(len(o)):
            for setup in eng.process(o, h, l, c, t, collect=True,
                                     ts=df.index, v=v):
                sig = _to_signal(setup, df.index[t],
                                 exit_mode=mode)
                if mode == "ladder":
                    lad = LadderDeclaration(
                        tp1=setup["ladder"].get("tp1"),
                        tp2=setup["ladder"].get("tp2"),
                        runner=setup["ladder"].get("runner"),
                        legs=setup["ladder"].get("legs") or [])
                    sim = simulate_ladder_exit(
                        setup["direction"], setup["entry"],
                        setup["stop"], setup["invalidation"], lad,
                        o, h, l, c, t)
                else:
                    sim = simulate_exit_stamped(
                        setup["direction"], setup["entry"],
                        setup["stop"], setup["invalidation"],
                        setup["target"], o, h, l, c, t)
                if sim is None:
                    continue
                r, exit_idx, reason, r_gross, risk, spread = sim
                outcome = Outcome(
                    signal=sig, entry_index=t, exit_index=exit_idx,
                    exit_reason=reason, r_net=r,
                    hold_bars=exit_idx - t,
                    r_gross=r_gross, r_risk_usd=risk,
                    precharged_spread_usd=spread)
                side = "long" if setup["direction"] == 1 else "short"
                lad = setup["ladder"]
                ab = setup["absorption"]
                vol_txt = ("n/a" if ab["volume_ratio"] is None else
                           f"{ab['volume_ratio']:.2f}x median")
                if lad.get("tp1") is not None \
                        and len(lad.get("legs") or []) >= 2:
                    ladder_txt = (
                        f"ladder TP1 {lad['tp1']:.1f} "
                        f"({lad['legs'][0]['r_multiple']:.2f}R, "
                        f"{lad['legs'][0]['source']}) / TP2 "
                        f"{lad['tp2']:.1f} "
                        f"({lad['legs'][1]['r_multiple']:.2f}R, "
                        f"{lad['legs'][1]['source']}) / runner open; ")
                else:
                    ladder_txt = "ladder undeclared; "
                thesis = (
                    f"killzone_open {side} ({setup['session']} open, "
                    f"retest bar {t}): pre-range "
                    f"{setup['pre_low']:.1f}-{setup['pre_high']:.1f}, "
                    f"breakout bar {setup['breakout_idx']}, retest entry "
                    f"{setup['entry']:.1f}, stop {setup['stop']:.1f}, "
                    f"target {setup['target']:.1f} ({TARGET_R}R); "
                    + ladder_txt +
                    f"absorption at the edge: {ab['read']} "
                    f"(vol {vol_txt}, "
                    f"rejection {ab['rejection_atr']:.2f} ATR, "
                    f"score {ab['score']}); exit arm: {mode}")
                out.append(Candidate(
                    playbook=self.name, outcome=outcome,
                    base_score=SLEEVE_BASE_SCORE, thesis=thesis,
                    context=dict(setup)))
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
        snap = snapshot_signal(signal)
        if snap is None or snap["kind"] != "killzone_open" \
                or fin(snap["score"]) != SLEEVE_BASE_SCORE:
            return False, "signal is not a killzone_open setup"
        c = context_of(signal, context)
        if not facts_clean_r12(c) \
                or not facts_bound_r12(c, snap):
            return False, "setup facts carry a secret label"
        need = ("session", "breakout_idx", "retest_idx", "direction",
                "pre_low", "pre_high", "entry", "stop",
                "invalidation", "target", "atr")
        missing = [k for k in need if k not in c]
        if missing:
            return False, f"missing setup facts: {missing}"
        if c["session"] not in OPEN_SESSIONS:
            return False, (
                f"killzone_open fires on london/overlap opens only, "
                f"got {safe_echo(c['session'])}")
        ok, reason = facts_match_signal(signal, c)
        if not ok:
            return False, reason
        breakout = bar_index(c["breakout_idx"])
        retest = bar_index(c["retest_idx"])
        pre_low, pre_high = fin_pos(c["pre_low"]), fin_pos(c["pre_high"])
        if None in (breakout, retest, pre_low, pre_high) \
                or not pre_high > pre_low \
                or pre_high - pre_low > pre_high * 0.10:
            return False, "degenerate setup facts"
        if retest <= breakout:
            return False, "retest must come strictly after breakout"
        if retest - breakout > RETEST_BARS:
            return False, "retest outside the 6-bar validity window"
        if retest != bar_index(snap["index"]):
            return False, "retest bar != signal bar"
        # Entry IS the broken pre-range edge (geo5c, owner live:
        # SHORT entry 3719.9 vs zone 3667.9-3671.5 was a resting
        # limit dressed as taken).  A far entry rests as a named
        # limit; it never verifies as a market entry at the edge.
        d = 1 if snap["direction"] == 1 else -1
        edge = pre_high if d == 1 else pre_low
        for label, value in (("entry fact", c.get("entry")),
                             ("signal entry", snap["entry_ref"])):
            v = fin_pos(value) if value is not None else None
            if value is not None and (
                    v is None or abs(v - edge) > max(1e-9, edge * 1e-9)):
                return False, (
                    f"{label} {value!r} is not the broken "
                    f"pre-range edge {edge} (far entry rests as a "
                    f"limit, never a taken market entry)")
        zone = snap["entry_zone"]
        if zone is not None and (
                not isinstance(zone, (list, tuple)) or len(zone) != 2
                or fin_pos(zone[0]) is None
                or fin_pos(zone[1]) is None
                or not zone[0] <= edge <= zone[1]):
            return False, (
                "entry zone is inverted/degenerate or does "
                "not contain the broken pre-range edge")
        # The signal bar's own session is the fact session: a
        # london-open fact on an off-session bar verifies nothing.
        epoch = _stamp_epoch(snap["timestamp"])
        if epoch is None:
            return False, "signal timestamp unreadable (session unknown)"
        if session_of(snap["timestamp"])[0] != c["session"]:
            return False, "signal bar session != setup session fact"
        # Owner band after the session fact: a session-mismatch
        # refusal must name the session, not the bar stamp.
        ok, reason = strict_band_ok(signal, ctx)
        if not ok:
            return False, reason
        ok, reason = geometry_facts_ok(c, d)
        if not ok:
            return False, reason
        entry_f = fin_pos(c["entry"])
        stop_f = fin_pos(c["stop"])
        inv_f = fin_pos(c["invalidation"])
        target_f = fin_pos(c["target"])
        atr_f = fin_pos(c["atr"])
        if None in (entry_f, stop_f, inv_f, target_f, atr_f) \
                or abs(inv_f - fin_pos(snap["invalidation"])) \
                > inv_f * 1e-9 \
                or abs(atr_f - fin_pos(snap["atr"])) > atr_f * 1e-9 \
                or (inv_f - stop_f) * d < 0 \
                or abs((target_f - entry_f) * d
                       - TARGET_R * (entry_f - stop_f) * d) \
                > entry_f * 1e-6:
            return False, "setup facts do not describe this trade"
        if not nested_facts_ok(c, d, entry_f, stop_f, target_f):
            return False, "nested setup facts incoherent"
        df = getattr(ctx, "df", None)
        if df is not None and len(df) >= 2 \
                and not frame_spacing_ok(df, 60):
            return False, "signal frame is not the H1 clock"
        try:
            cols = list(df.columns)
            bars = {k: [fin_pos(df[k].iloc[i])
                        for i in (breakout, retest)]
                    for k in ("high", "low", "close")}
            sessions = [session_of(df.index[i])[0]
                        for i in (breakout, retest)]
        except Exception:  # noqa: BLE001 - unreadable bars
            return False, "setup bars unreadable"
        if any(cols.count(k) != 1
               for k in ("high", "low", "close")) \
                or any(v is None for vs in bars.values()
                       for v in vs) \
                or sessions != [c["session"], c["session"]] \
                or (bars["close"][0] - edge) * d <= 0 \
                or (bars["close"][1] - edge) * d < 0 \
                or (d == 1 and bars["low"][1] > edge) \
                or (d == -1 and bars["high"][1] < edge):
            return False, "setup bars do not show breakout/retest"
        return True, ""

    # ------------------------------------------------------- live path
    def live_signal(self, states: list, t: int, df=None) -> list:
        if df is None or isinstance(t, bool) \
                or not isinstance(t, (int, np.integer)) or t < 0 \
                or not _clock_ok(df) \
                or not frame_meta_ok(df, "H1") \
                or (len(df) >= 2
                    and not frame_spacing_ok(df, 60)):
            return []
        o, h, l, c = _arrays(df)
        v = _volumes(df)
        if t >= len(o):
            return []
        if t <= self._processed:
            return []
        out: list = []
        for t2 in range(self._processed + 1, t + 1):
            for setup in self._engine.process(
                    o, h, l, c, t2, collect=(t2 == t), ts=df.index,
                    v=v):
                out.append(_to_signal(setup, df.index[t2],
                                      exit_mode=DEFAULT_EXIT_MODE))
        self._processed = t
        return out

    def export_state(self) -> dict:
        return {"processed": self._processed,
                "engine": self._engine.to_dict()}

    def import_state(self, state: dict) -> None:
        state = state if isinstance(state, dict) else {}
        # Exact cursor or reset (round8 slice C): int("99")/
        # int(99.9) fabricated a skip the machine never made.
        _proc = state.get("processed", -1)
        self._processed = _proc if type(_proc) is int \
            and -1 <= _proc <= 10 ** 7 else -1
        self._engine = _Engine.from_dict(state.get("engine"))
        arm = self._engine.armed
        if arm is not None and (
                arm["armed_idx"] > self._processed
                or (arm["breakout"] is not None
                    and arm["breakout"]["idx"]
                    > self._processed)):
            # Restored arm ahead of the processed cursor is a
            # setup from bars this machine never processed.
            self._engine.armed = None
