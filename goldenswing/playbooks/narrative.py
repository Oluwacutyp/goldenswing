"""Narrative playbook: the full institutional chain as one playbook.

    HTF Zone -> Liquidity Sweep -> Displacement -> CHoCH/BOS + FVG
    -> Entry (FVG / OB / breaker / mitigation block)

This is the chain executor.  It never fires on a single pattern:
``requires_narrative_chain = True`` is enforced by the confluence
gate (gate 0e) against the verdict's ``narrative`` state — a
signal whose chain is below ENTRY is blocked as
``narrative chain incomplete``.  The runner's own narrative
machine (``live/narrative.py``, advanced on every TF-close
refresh with the FULL stack) is the same machine; this playbook
is its trigger-path / backtest surface.

``live_signal`` reads multi-TF frames threaded by the runner via
:meth:`NarrativePlaybook.set_stack_frames` (the set_h4_frame idiom)
or attached as ``df.attrs["frames"]`` (the intelligence slice
shape).  A bare single frame — or any stack without an HTF leg
(H4/D1/W1/MN1) — is DEGRADED and the playbook REFUSES to fire
(roster §16c): a chain without its HTF leg is not the chain.  The
old docstring's "can still arm on its swings" degradation is
removed: it never fires, it is refused.

THREADING FIX (funnel lane, 2026-12-12): until this fix NO runner
path threaded frames into this playbook — the scheduled roster
scan, the trigger path and warmup all handed it a bare H1 frame,
so every production evaluation hit the degraded refusal and the
chain machine never ran live at all (only the intelligence slice
attached ``attrs["frames"]``).  The runner now threads the stack
frames at all three seams, exactly like ``set_h4_frame``.

ROSTER Wave-3 Group G verdict (audit §16, measured 2026-12-10):
the chain was wired through its own STATE 5 ladder and run over
the full recorded validation window (vendored OANDA XAUUSD H1
2024-10-01 -> 2026-10-11, 11,987 bars; H4/D1 resampled from the
feed, no M15/M5 available): it reached ENTRY ZERO times — 0 trades
on both arms, +0.0R, PF undefined on both halves — so it cannot
clear the PF 1.10 bar on either half, and the ladder was NOT
adopted (no evidence either way; ``LADDER_ADOPTED`` stays False).
The machine arms (757 APPROACH bars) and sweeps (6,605 SWEEP bars)
but NEVER validates displacement — states 3/4/5 were never visited
in 11,947 scanned bars.  The wiring (ladder, degraded refusal,
chain-strength score) stays in place and ``candidates()`` still
runs.  What would restore it is a chain that actually completes on
real frames — that is a machine fix (STATE 3 displacement on the
entry frame), not an exit change — and any restore must re-measure
on this same window first.  The playbook is LIVE (no-shadow owner
order 2026-12-10: no playbook is turned off for failing a bar;
a failing playbook is fixed, not ruled off).
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from ..backtest.harness import ExitConfig, Outcome, simulate_signal_v2
from ..contextmap import HuntingGround
from ..golden.detector import GoldenSignal
from ..live.narrative import ENTRY, NarrativeState, advance, chain_check
from .base import Candidate, EngineContext, Playbook
from .live_band import frame_spacing_ok
from .signal_sanity import (
    context_of,
    fin,
    fin_pos,
    instrument_ok,
    signal_sane,
    snapshot_signal,
)
from .sweep_reversal import (
    facts_bound_r12,
    facts_clean_r12,
    nested_levels_ok_r12,
    secret_text_r12,
    stamp_window_ok_r12,
    strict_band_ok,
)

MIN_CHAIN_SCORE = 60.0

#: ROSTER §16d — score calibration state: False.  ``chain_score``
#: below is STRUCTURAL (confluence links + zone freshness +
#: displacement size), never fitted to any window; it must NOT rank
#: against the anchor's measured 60 until an OOS calibration study
#: flips this flag.  Flip only with a calibration study behind it.
SCORE_CALIBRATED = False

#: ROSTER §16a/§16b — ladder adoption flag: False until the A/B in
#: ``prove/narrative/`` shows the STATE 5 ladder beating the v2
#: control out-of-sample on BOTH total R and PF (H2).  The A/B ran
#: 2026-12-10 and the chain fired zero times, so there was nothing
#: to adopt on — it stays False.  The v2 control is never edited in
#: place; while False, ``candidates()`` and the live path keep the
#: v2 exit exactly as shipped.
LADDER_ADOPTED = False

#: ROSTER §16 / brief §13: the chain reached ENTRY zero times on
#: the full recorded validation window (see the verdict in the
#: module docstring), so it clears PF 1.10 on neither half.
#: ``LADDER_ADOPTED`` stays False (no ladder without a measured
#: edge); ``SCORE_CALIBRATED`` stays False (no score-vs-R rows exist
#: to calibrate on).  The playbook stays LIVE (no-shadow owner
#: order 2026-12-10) while the STATE 3 machine fix runs.

#: Default exit arm while the ladder is unadopted.
DEFAULT_EXIT_MODE = "control"

#: The STATE 5 plan's own floor (``live/entry.py``): a plan is
#: never built below ``rr_tp2 >= 2.0``.  The ladder re-measures it
#: on the ACTUAL fill — a fill that collapses it below 2.0 refuses
#: the trade.  It is the plan's recorded number, not a Nina number
#: and not the hot-scalp 1.50R floor.
RR_TP2_FLOOR = 2.0

#: HTF legs: the chain's zone leg lives on these frames.  A stack
#: with none of them attached is single-frame degraded mode.
HTF_FRAMES = ("H4", "D1", "W1", "MN1")

#: STATE 5 ladder fractions — the narrative machine's own
#: MANAGEMENT shape (``live/narrative.py``: partials 50%/25%/25%
#: at +1R/+2R/+3R), applied to the plan's own TP1/TP2/TP3 prices.
#: No TP is invented; a plan missing a leg is refused, never
#: completed from an R rung.
LADDER_FRACTIONS = (0.50, 0.25, 0.25)


# ---------------------------------------------------------------- strict types
# Coercion is not validation: a string/float/bool that merely
# converts to a direction, price, score or frame never fires
# the chain, scores points, or counts as an HTF leg.

def _exact_int(v) -> bool:
    return type(v) is int


def _num(v) -> float | None:
    # Exact producer scalars only (round10): a Real subclass
    # answering differently per read is not a price.
    if type(v) not in (int, float, np.float16, np.float32,
                       np.float64, np.int8, np.int16, np.int32,
                       np.int64, np.uint8, np.uint16, np.uint32,
                       np.uint64):
        return None
    try:
        f = float(v)
    except OverflowError:  # huge int is absent, never a crash
        return None
    return f if math.isfinite(f) else None


def _is_num(v) -> bool:
    return _num(v) is not None


def _valid_frame(frame, *, ohlc: bool = True) -> bool:
    """Honest bar frame: DataFrame, monotonic datetime index
    with no NaT, numeric (never bool/str) finite OHLC."""
    if type(frame) is not pd.DataFrame or len(frame) == 0:
        return False
    if not isinstance(frame.index, pd.DatetimeIndex) \
            or not frame.index.is_monotonic_increasing \
            or frame.index.has_duplicates \
            or frame.index.hasnans:
        return False
    from .signal_sanity import normalize_key
    seen = set()
    for col in frame.columns:
        norm = normalize_key(col)
        if norm in ("open", "high", "low", "close", "time",
                    "volume"):
            if norm in seen or col != norm:
                return False
            seen.add(norm)
    if "time" in frame.columns:
        try:
            times = pd.to_datetime(frame["time"], utc=True)
        except Exception:  # noqa: BLE001 - junk clock
            return False
        if times.isna().any() or times.duplicated().any() \
                or not times.is_monotonic_increasing:
            return False
    cols = ("open", "high", "low", "close") if ohlc else ("close",)
    if any(list(frame.columns).count(c) != 1 for c in cols):
        return False
    for col in cols:
        if col not in frame.columns \
                or frame[col].dtype.kind not in "fiu":
            return False
        try:
            if not bool(np.all(np.isfinite(
                    frame[col].to_numpy(dtype=float)))):
                return False
        except (TypeError, ValueError, OverflowError):
            return False
    if ohlc:
        o = frame["open"].to_numpy(dtype=float)
        h = frame["high"].to_numpy(dtype=float)
        lo = frame["low"].to_numpy(dtype=float)
        c = frame["close"].to_numpy(dtype=float)
        if bool(np.any(lo <= 0) or np.any(h > 1e7)
                or np.any(h < lo)
                or np.any(o < lo) or np.any(o > h)
                or np.any(c < lo) or np.any(c > h)):
            return False
    return True


_KNOWN_TFS = {"M1", "M5", "M15", "M30", "H1", "H4", "D1",
              "W1", "MN1", "DXY", "SILVER"}
_TF_MINUTES = {"M1": 1, "M5": 5, "M15": 15, "M30": 30,
               "H1": 60, "H4": 240, "D1": 1440, "W1": 10080}


def _clean_frames(frames) -> dict:
    if type(frames) is not dict:
        return {}
    out = {}
    for tf, frame in frames.items():
        # Exact clock names only (round10): a respelled twin
        # beside H4 is a second, contradictory HTF leg.
        if tf not in _KNOWN_TFS:
            continue
        if _valid_frame(frame, ohlc=tf not in ("DXY", "SILVER")):
            # Own the frame (round13): caller mutation
            # mid-scan rewrote the HTF leg already validated.
            out[tf] = frame.copy(deep=True)
    return out


def _attached_frames(df) -> dict:
    """Frames the caller actually attached (no H1 injection).
    Junk shapes are excluded, never counted as a leg."""
    if not isinstance(df, pd.DataFrame):
        return {}
    try:
        attached = getattr(df, "attrs", None)
        frames = attached.get("frames") \
            if isinstance(attached, dict) else None
    except (AttributeError, TypeError, ValueError):
        return {}
    clean = _clean_frames(frames)
    # Attached-stack trust ends at distinct frames
    # (round13): M15 bars labelled H4 in df.attrs counted
    # as the HTF leg and overrode a threaded honest H4.
    # The df itself aliased under several labels is the
    # pinned producer contract (roster shape) and stands —
    # by content, not identity: EngineContext deep-copies
    # ctx.df (attrs still name the original) and
    # live_signal slices df.iloc[:t+1], so the alias is
    # the frame whose index/OHLC contain df as a prefix.
    # Every other distinct frame must prove its clock.
    def _alias(frame) -> bool:
        if frame is df:
            return True
        try:
            if len(frame) < len(df) or not frame.index[
                    :len(df)].equals(df.index):
                return False
            return all(
                bool(np.array_equal(
                    frame[c].to_numpy(dtype=float)[:len(df)],
                    df[c].to_numpy(dtype=float)))
                for c in ("open", "high", "low", "close"))
        except Exception:  # noqa: BLE001 - not the alias
            return False

    out = {}
    for tf, frame in clean.items():
        minutes = _TF_MINUTES.get(tf)
        if not _alias(frame) and minutes is not None \
                and len(frame) >= 2 \
                and not frame_spacing_ok(frame, minutes):
            continue
        out[tf] = frame
    return out


def _is_degraded(df=None, frames=None) -> bool:
    """True when no HTF leg (H4/D1/W1/MN1) is attached.

    A bare single frame, a stack of only LTF frames, or a junk
    shape wearing an HTF key cannot carry the chain's HTF zone
    leg — the chain is refused, never armed on one frame's
    swings and never on a coerced "frame"."""
    attached = _clean_frames(frames) if frames is not None \
        else _attached_frames(df)
    return not any(tf in attached for tf in HTF_FRAMES)


def chain_score(state: NarrativeState) -> float:
    """Score from chain strength (roster §16d) — never hardcoded.

    Components, all read off the chain state itself:
    - confluence links (0-4, 10 points each): HTF zone armed,
      sweep confirmed, displacement valid, LTF confirmation
      reached — the four links of the chain;
    - zone freshness (0-20): the STATE 1 freshness verdict's
      ``effective_score`` (0-100) scaled to 20;
    - displacement size (0-20): ``move_atr`` scaled to 20 at
      3.0 ATR (the STATE 3 minimum is 1.5 ATR).

    The weights are STRUCTURAL (a full chain must clear the
    60.0 chain gate: 4 links + a fresh zone + a >=1.5 ATR leg
    scores >= 62), NOT fitted and NOT calibrated OOS — see
    ``SCORE_CALIBRATED``.  No weight was tuned to any trade or
    window.

    Strict: ``valid`` counts only when it IS True; junk
    sub-dicts earn no link; bool/str/non-finite numerics earn
    no points.  Junk state scores 0, never crashes.
    """
    if not isinstance(state, NarrativeState):
        return 0.0
    links = 0
    zone = state.zone if type(state.zone) is dict else {}
    _level = _num(zone.get("level"))
    if zone and facts_clean_r12(zone) and _level is not None \
            and 0 < _level <= 1e7 \
            and nested_levels_ok_r12(zone, _level):
        links += 1
    sweep = state.sweep if type(state.sweep) is dict else {}
    _sd = state.direction if type(state.direction) is int \
        and state.direction in (1, -1) else 0
    _wick, _edge = _num(sweep.get("wick")), _num(sweep.get("edge"))
    if sweep and facts_clean_r12(sweep) and _sd != 0 and (
            sweep.get("direction") is None
            or sweep.get("direction") == _sd) and (
            (type(sweep.get("direction")) is int
             and sweep.get("direction") == _sd)
            or (_wick is not None and _edge is not None
                and _wick > 0 and _edge > 0
                and (_edge - _wick) * _sd > 0)):
        links += 1
    disp = state.displacement \
        if type(state.displacement) is dict else {}
    move = _num(disp.get("move_atr"))
    if move is None or not 0.0 <= move <= 10.0 \
            or not facts_clean_r12(disp):
        move = 0.0
    elif disp.get("valid") is True:
        # The LINK counts only on exact True; the measured
        # displacement size earns its points either way
        # (valid=1/"true" is not a confirmed link, but the
        # move itself was still measured).
        links += 1
    confirm = state.confirm \
        if type(state.confirm) is dict else {}
    if facts_clean_r12(confirm) and confirm.get("decision") in (
            "confirm", "wait_retracement", "complex_pullback"):
        links += 1
    freshness = state.freshness \
        if type(state.freshness) is dict else {}
    fresh = _num(freshness.get("effective_score"))
    if fresh is None or not 0.0 <= fresh <= 100.0 \
            or not facts_clean_r12(freshness):
        fresh = 0.0
    score = (10.0 * links + 20.0 * (fresh / 100.0)
             + 20.0 * min(move / 3.0, 1.0))
    return max(0.0, min(100.0, score))


def _simulate_state5_ladder(df, sig: GoldenSignal,
                            exits: ExitConfig | None = None
                            ) -> Outcome | None:
    """The STATE 5 plan's own TP1/TP2/TP3 ladder (roster §16a).

    Same fill as v2 (next bar's open), same 72-bar horizon, same
    cost, same stop-first ordering.  What changes is only the
    exit shape — and the stop: the plan's stop IS the placed
    stop (``live/entry.py`` builds it as min/max invalidation
    -/+ 0.25 ATR already), so v2's extra ATR buffer is NOT
    stacked on top of it.  The plan's own TP1/TP2/TP3 prices are
    banked 50/25/25 (the machine's own MANAGEMENT shape); the
    remainder after TP3 is zero, so the trade ends at TP3, on
    the stop, or on the time stop — no trailing level is
    invented in batch (trailing is the runner's tick job).

    Refusals (``None`` — visible so a re-validation can count
    them): fewer than 3 plan legs; a leg not ahead of the fill;
    legs out of order; or the ``rr_tp2 >= 2.0`` floor, measured
    on the ACTUAL fill, not the plan entry.  A refused candidate
    never gets a hand-filled TP.
    """
    if exits is None:
        exits = ExitConfig()
    horizon = getattr(exits, "horizon", None)
    cost = _num(getattr(exits, "cost", None))
    if not _exact_int(horizon) or not 1 <= horizon <= 100000 \
            or cost is None or not 0 <= cost <= 100.0:
        return None
    if sig is None or not _valid_frame(df):
        return None
    t = getattr(sig, "index", None)
    d = getattr(sig, "direction", None)
    if not _exact_int(t) or t < 0 \
            or not _exact_int(d) or d not in (1, -1):
        return None
    n = len(df)
    if t + 1 >= n:
        return None
    for col in ("open", "high", "low", "close"):
        if list(df.columns).count(col) != 1 \
                or df[col].dtype.kind not in "fiu":
            return None
    open_ = df["open"].to_numpy(dtype=float)
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    close = df["close"].to_numpy(dtype=float)
    last = min(t + horizon, n - 1)
    window = slice(t + 1, last + 1)
    if not all(bool(np.all(np.isfinite(arr[window])))
               for arr in (open_, high, low, close)):
        return None
    if bool(np.any(low[window] <= 0)
            or np.any(high[window] < low[window])
            or np.any(open_[window] < low[window])
            or np.any(open_[window] > high[window])
            or np.any(close[window] < low[window])
            or np.any(close[window] > high[window])):
        return None

    entry = _num(open_[t + 1])
    stop = _num(getattr(sig, "invalidation", None))
    if entry is None or stop is None:
        return None
    inv = stop
    risk = (entry - stop) * d
    if not math.isfinite(risk) or risk < entry * 1e-5 \
            or risk > entry * 0.05:
        return None
    if bool(np.any(open_[window] < entry * 0.5)
            or np.any(open_[window] > entry * 2.0)
            or np.any(high[window] > entry * 2.0)
            or np.any(low[window] < entry * 0.5)
            or np.any(close[window] < entry * 0.5)
            or np.any(close[window] > entry * 2.0)):
        # Whole-bar scale (round13): a foreign gap open
        # filled the stop/TP leg at 40/40000 beside gold.
        return None
    raw_targets = getattr(sig, "targets", None)
    if not isinstance(raw_targets, (list, tuple)):
        return None
    targets = [_num(x) for x in raw_targets]
    if len(targets) != 3 or any(x is None for x in targets):
        return None
    tp1, tp2, tp3 = targets[0], targets[1], targets[2]
    if not all((tp - entry) * d >= entry * 1e-5
               for tp in (tp1, tp2, tp3)):
        return None
    if not ((tp2 - tp1) * d > 0 and (tp3 - tp2) * d > 0):
        return None
    if (tp2 - entry) * d / risk < RR_TP2_FLOOR:
        return None

    r_banked = 0.0
    rest_frac = 1.0
    tp1_done = tp2_done = tp3_done = False
    wicked = False
    exit_price, exit_idx, reason = float(close[last]), last, \
        "timeout"
    legs = ((tp1, LADDER_FRACTIONS[0], "tp1"),
            (tp2, LADDER_FRACTIONS[1], "tp2"),
            (tp3, LADDER_FRACTIONS[2], "tp3"))
    done = {"tp1": False, "tp2": False, "tp3": False}
    for k in range(t + 1, last + 1):
        if (d == 1 and low[k] < inv) or (d == -1 and high[k] > inv):
            wicked = True
        # 1. stops first (conservative, as v2).
        stop_hit = low[k] <= stop if d == 1 else high[k] >= stop
        if stop_hit:
            if d == 1:
                exit_price = min(float(open_[k]), stop)
            else:
                exit_price = max(float(open_[k]), stop)
            exit_idx = k
            reason = "stop"
            break
        # 2. bank each plan leg at its own price.
        for tp, frac, name in legs:
            if done[name]:
                continue
            crossed = high[k] >= tp if d == 1 else low[k] <= tp
            if crossed:
                fill = tp
                if (d == 1 and open_[k] > tp) or \
                        (d == -1 and open_[k] < tp):
                    fill = float(open_[k])  # gapped through
                r_banked += frac * d * (fill - entry) / risk
                rest_frac -= frac
                done[name] = True
        tp1_done, tp2_done, tp3_done = (done["tp1"],
                                        done["tp2"],
                                        done["tp3"])
        if tp3_done:
            exit_price, exit_idx, reason = float(close[k]), k, "tp3"
            break
    else:
        if last < t + horizon:
            return None  # truncated horizon: unmeasured, never
            # booked as a timeout at the last available bar
        exit_price, exit_idx, reason = float(close[last]), last, \
            "timeout"

    r_gross = r_banked + rest_frac * d * (exit_price - entry) / risk
    r_net = r_gross - cost / risk
    if not math.isfinite(r_net) or not _is_num(exit_price):
        return None
    return Outcome(signal=sig, entry_index=t + 1,
                   exit_index=exit_idx, exit_reason=reason,
                   r_net=float(r_net), hold_bars=exit_idx - t,
                   partial_taken=tp1_done or tp2_done,
                   wicked_inv=wicked, ladder=True,
                   tp1_taken=tp1_done, tp2_taken=tp2_done,
                   tp1_price=tp1, tp2_price=tp2,
                   r_gross=float(r_gross), r_risk_usd=float(risk),
                   precharged_spread_usd=float(cost))


def _entry_frame(frames: dict):
    """First honest entry frame, M15 -> M5 -> H1.

    (The old ``frames.get("M15") or ...`` chain evaluated a
    DataFrame's truth value, which raises — the playbook could
    never select an entry frame when one was attached.)"""
    clean = _clean_frames(frames)
    for tf in ("M15", "M5", "H1"):
        if tf in clean:
            return clean[tf]
    return None


def _clock_clean(frames: dict) -> dict:
    """Mislabelled clocks absent (round12): M15 bars wearing
    an H4 label are not an HTF leg.  MN1/DXY/SILVER have no
    fixed minute spacing and stay label-trusted."""
    out = {}
    for tf, frame in frames.items():
        minutes = _TF_MINUTES.get(tf)
        if minutes is not None and len(frame) >= 2 \
                and not frame_spacing_ok(frame, minutes):
            continue
        out[tf] = frame
    return out


def _frames_from(df, states=None, threaded: dict | None = None) -> dict:
    frames = _clock_clean(_clean_frames(threaded))
    if isinstance(df, pd.DataFrame):
        # Producer-attached stack (df.attrs): the roster
        # pins one series attached as H1+H4+M15 (the df
        # itself aliased); distinct attached frames are
        # clock-checked in _attached_frames (round13), so a
        # mislabelled distinct leg neither counts as HTF
        # nor overrides the threaded honest leg.
        frames.update(_attached_frames(df))
        if "H1" not in frames and _valid_frame(df) \
                and (len(df) < 2 or frame_spacing_ok(df, 60)):
            frames["H1"] = df
    # Foreign-scale legs (round12): a silver-scale H4 beside
    # a gold H1 is a different instrument's zone leg.
    ref = frames.get("H1")
    if ref is not None and len(ref):
        med = float(np.median(ref["close"].to_numpy(float)))
        if med > 0:
            frames = {
                tf: frame for tf, frame in frames.items()
                if tf in ("DXY", "SILVER") or not len(frame)
                or med * 0.5 <= float(np.median(
                    frame["close"].to_numpy(float))) <= med * 2.0}
    return frames


def _causal_frames(frames_full: dict, ts) -> dict:
    """Each frame truncated to bars at or before ``ts`` (views).

    The chain is driven bar-by-bar over the window; a frame must
    never see a bar after the bar being evaluated.  Junk ts,
    an unsorted/NaT index, or a tz mismatch EXCLUDES the frame
    — it never widens to the full frame (the old except-branch
    returned every bar, future included)."""
    if not isinstance(ts, pd.Timestamp) or pd.isna(ts):
        return {}
    out = {}
    for tf, frame in _clean_frames(frames_full).items():
        idx = frame.index
        if (idx.tz is None) != (ts.tzinfo is None):
            continue
        try:
            k = idx.searchsorted(ts, side="right")
        except (TypeError, ValueError):
            continue
        if k:
            out[tf] = frame.iloc[:k]
    return out


def _entry_geometry(state) -> tuple | None:
    """(price, stop, targets) for an ENTRY state, or None.

    Strict: exact ENTRY state and +/-1 direction, honest
    finite price/stop/targets (bool/str/inf refused, char-split
    targets refused), stop and targets on the trade's side,
    targets ordered, zone/sweep/displacement/confirm real
    dicts.  A None target leg is a MISSING leg (the
    opposing-zone adjustment can null TP3): dropped here, so
    the ladder (which needs all three) refuses while the v2
    control still sees the live legs."""
    if not isinstance(state, NarrativeState):
        return None
    if not _exact_int(state.state) or state.state != ENTRY:
        return None
    if not _exact_int(state.direction) \
            or state.direction not in (1, -1):
        return None
    if type(state.entry) is not dict or not state.entry \
            or not facts_clean_r12(state.entry):
        return None
    for sub in (state.zone, state.sweep, state.displacement,
                state.confirm):
        if type(sub) is not dict or not sub \
                or not facts_clean_r12(sub):
            return None
    zone_level = _num(state.zone.get("level"))
    if zone_level is None or zone_level <= 0:
        return None
    plan = state.entry.get("plan")
    if plan is not None and (not isinstance(plan, dict)
                             or (plan and plan.get("valid")
                                 is not True)):
        return None
    price = _num(state.entry.get("price"))
    stop = _num(state.entry.get("stop"))
    if price is None or stop is None or price <= 0 or stop <= 0 \
            or not price * 0.5 <= zone_level <= price * 2.0:
        return None
    risk = (price - stop) * state.direction
    if not price * 1e-5 <= risk <= price * 0.05:
        return None
    raw = state.entry.get("targets")
    if type(raw) not in (list, tuple) or len(raw) > 32:
        return None
    targets = []
    for leg in raw:
        if leg is None:
            continue
        value = _num(leg)
        if value is None:
            return None
        targets.append(value)
    if not targets:
        return None
    if any((t - price) * state.direction < price * 1e-5
           or abs(t - price) > price for t in targets):
        return None
    if not nested_levels_ok_r12(state.zone, price) \
            or not nested_levels_ok_r12(state.sweep, price):
        return None
    if any((targets[i + 1] - targets[i]) * state.direction <= 0
           for i in range(len(targets) - 1)):
        return None
    return price, stop, targets


def _signal_from_state(state: NarrativeState, entry_frame,
                       index: int | None = None,
                       timestamp=None) -> GoldenSignal | None:
    geometry = _entry_geometry(state)
    if geometry is None or not _valid_frame(entry_frame):
        return None
    if timestamp is None and index is not None and (
            not _exact_int(index) or index < 0
            or index >= len(entry_frame)):
        return None
    if timestamp is not None and (
            not _exact_int(index) or index < 0):
        return None
    entry_price, stop, targets = geometry
    atr = _num(state.entry.get("atr"))
    # Index/timestamp name the JUDGED frame's bar (battery78):
    # live_signal t is an H1 bar while the entry frame is
    # M15 — stamping entry_frame.index[t] minted a signal
    # dated days before its bar and the emission filter
    # dropped it.  The scale close is the entry frame's
    # last causal bar.
    bar = len(entry_frame) - 1 if index is None \
        or timestamp is not None else index
    close_bar = _num(entry_frame["close"].iloc[bar])
    score = chain_score(state)
    if atr is None or atr < entry_price * 1e-5 \
            or atr > entry_price * 0.05 \
            or close_bar is None \
            or abs(entry_price - close_bar) > close_bar * 0.05 \
            or score < MIN_CHAIN_SCORE:
        return None
    describe = state.describe()
    if type(describe) is not str or secret_text_r12(describe):
        return None
    sig = GoldenSignal(
        index=len(entry_frame) - 1 if index is None else index,
        timestamp=timestamp if timestamp is not None
        else entry_frame.index[bar],
        direction=state.direction,
        score=score,
        kind="narrative",
        factors=["htf_zone", "liquidity_sweep", "displacement",
                 "choch_bos_fvg", "narrative_chain_complete"],
        entry_zone=(entry_price, entry_price),
        entry_ref=entry_price,
        invalidation=stop,
        targets=targets,
        atr=atr)
    import copy as _copy
    sig.live_context = {
        "narrative_state": state.state,
        "narrative": describe,
        "zone": _copy.deepcopy(state.zone),
        "sweep": _copy.deepcopy(state.sweep),
        "displacement": _copy.deepcopy(state.displacement),
        "confirm": _copy.deepcopy(state.confirm),
    }
    if not facts_clean_r12(sig.live_context):
        return None
    return sig


class NarrativePlaybook(Playbook):
    name = "narrative"
    description = ("Full institutional chain: HTF zone -> liquidity "
                   "sweep -> displacement -> CHoCH/BOS + FVG -> "
                   "entry at FVG/OB/breaker/mitigation block.")
    live = True  # LIVE (no-shadow owner order 2026-12-10): the
    # chain reached ENTRY zero times on the validation window —
    # the STATE 3 machine fix is the open work.
    regime_scope = "both"
    requires_narrative_chain = True
    live_threshold = MIN_CHAIN_SCORE
    context_description = (
        "Fires only with a COMPLETE narrative chain (ENTRY state): "
        "HTF MAJOR zone approached, liquidity swept, displacement "
        "with FVG, LTF CHoCH/BOS + FVG confirmed. Never on a "
        "single pattern alone.")
    session_scope = "any"
    hunting_ground = HuntingGround()


    def check_live_signal(self, signal, ctx: EngineContext,
                          context: dict | None = None
                          ) -> tuple[bool, str]:
        # No fact gate of its own: the signal must still be a
        # tradable shape (exact direction/bar, invalidation on
        # the loss side, targets ahead) — a scanner regression
        # minting wrong-side geometry dies here, not at the desk.
        ok, reason = instrument_ok(
            ctx, ("XAUUSD", "GC=F"), "XAUUSD")
        if not ok:
            return False, reason
        ok, reason = signal_sane(signal, ctx)
        if not ok:
            return ok, reason
        ok, reason = strict_band_ok(signal, ctx)
        if not ok:
            return ok, reason
        snap = snapshot_signal(signal)
        if snap is None or snap["kind"] != "narrative" \
                or fin(snap["score"]) is None \
                or not MIN_CHAIN_SCORE <= fin(snap["score"]) <= 80.0:
            return False, "signal is not a complete-chain setup"
        c = context_of(signal, context)
        entry = fin_pos(snap["entry_ref"])
        zone = c.get("zone") if type(c) is dict else None
        sweep = c.get("sweep") if type(c) is dict else None
        disp = c.get("displacement") if type(c) is dict else None
        confirm = c.get("confirm") if type(c) is dict else None
        level = _num(zone.get("level")) \
            if type(zone) is dict else None
        # Chain facts bound to this trade (round11): exact
        # ENTRY state, narrative text naming this direction,
        # zone/sweep at the entry's own scale, sweep direction
        # and wick side agreeing with the trade, and a real
        # (non-zero) displacement.
        d = snap["direction"] if type(snap["direction"]) is int \
            and snap["direction"] in (1, -1) else 0
        text = c.get("narrative") if type(c) is dict else None
        words = {w.strip(":,.;()[]").upper()
                 for w in text.split()} \
            if type(text) is str else set()
        wick = _num(sweep.get("wick")) \
            if type(sweep) is dict else None
        edge = _num(sweep.get("edge")) \
            if type(sweep) is dict else None
        sweep_dir = sweep.get("direction") \
            if type(sweep) is dict else None
        sweep_ok = type(sweep) is dict and bool(sweep) and (
            sweep_dir is None
            or (type(sweep_dir) is int and sweep_dir == d)) and (
            (wick is None and edge is None
             and sweep_dir is not None)
            or (wick is not None and edge is not None
                and entry is not None
                and entry * 0.9 <= wick <= entry * 1.1
                and entry * 0.9 <= edge <= entry * 1.1
                and (edge - wick) * d > 0))
        stamps_ok = all(
            stamp_window_ok_r12(
                sub.get(key), snap["timestamp"],
                max_age_days=370)
            for sub in (zone, sweep)
            if type(sub) is dict
            for key in sub
            if key in ("ts", "timestamp", "time", "date")
            or key.endswith(("_ts", "_timestamp")))
        if not facts_clean_r12(c) \
                or not facts_bound_r12(c, snap) \
                or not stamps_ok \
                or not nested_levels_ok_r12(zone, entry) \
                or not nested_levels_ok_r12(sweep, entry) \
                or d == 0 \
                or type(c.get("narrative_state")) is not int \
                or c.get("narrative_state") != ENTRY \
                or type(text) is not str or secret_text_r12(text) \
                or "ENTRY" not in words \
                or ("SHORT" if d == 1 else "LONG") in words \
                or level is None or entry is None \
                or not entry * 0.9 <= level <= entry * 1.1 \
                or not sweep_ok \
                or type(disp) is not dict \
                or disp.get("valid") is not True \
                or _num(disp.get("move_atr")) is None \
                or not 0.0 < _num(disp.get("move_atr")) <= 10.0 \
                or type(confirm) is not dict \
                or confirm.get("decision") not in (
                    "confirm", "wait_retracement",
                    "complex_pullback"):
            return False, "narrative chain facts incomplete"
        return True, ""

    def __init__(self) -> None:
        # Multi-TF stack threaded by the runner (set_stack_frames);
        # None = nothing threaded, degraded refusal stands.
        self._stack_frames: dict | None = None

    def set_stack_frames(self, frames) -> None:
        """Thread the runner's timeframe stack (the set_h4_frame
        idiom).  Cheap (stores the dict reference); the chain
        machine reads the frames it needs per evaluation.  Called
        by the runner on every scan/trigger evaluation — the stack
        frames grow as bars close, so the reference is re-threaded
        rather than held stale."""
        clean = _clean_frames(frames)
        self._stack_frames = clean if clean else None

    def _threaded(self) -> dict | None:
        return self._stack_frames

    def _chain_state(self, frames: dict,
                     state: NarrativeState | None = None
                     ) -> NarrativeState:
        if state is None:
            return advance(NarrativeState(), frames)
        return advance(state, frames)

    def _scan_episodes(self, df) -> list[tuple[int, GoldenSignal,
                                               NarrativeState]]:
        """ENTRY episodes over the window, in bar order.

        The chain is stateful: one machine is advanced bar-by-bar
        over causally-sliced frames (the runner's own rhythm), and
        each ENTRY episode is recorded once, at its first bar.
        This is the batch path — it is how the chain is measured
        over a validation window.  (The old single-shot
        ``candidates()`` evaluated the chain only at the frame's
        last bar, so its signal always sat on the last bar with no
        forward bars to simulate — it could never return a
        candidate, which is why narrative had no validation
        numbers at all.)
        """
        frames_full = _frames_from(df, threaded=self._threaded())
        h1 = frames_full.get("H1")
        if h1 is None:
            return []
        state: NarrativeState | None = None
        prev_entry = False
        episodes: list[tuple[int, GoldenSignal, NarrativeState]] = []
        for i in range(40, len(h1)):
            frames_i = _causal_frames(frames_full, h1.index[i])
            state = self._chain_state(frames_i, state)
            if not isinstance(state, NarrativeState):
                return episodes
            if _exact_int(state.state) and state.state == ENTRY \
                    and not prev_entry:
                entry_frame = _entry_frame(frames_i)
                if entry_frame is None:
                    entry_frame = h1.iloc[:i + 1]
                sig = _signal_from_state(
                    state, entry_frame, index=i,
                    timestamp=h1.index[i])
                if sig is not None:
                    episodes.append((i, sig, state))
            prev_entry = _exact_int(state.state) \
                and state.state == ENTRY
        return episodes

    def live_signal(self, states: list, t: int, df=None) -> list:
        # Closed bar t only: the chain reads frames truncated to
        # df.index[t] — never the full frame's future bars, and
        # never a last-bar signal stamped for an earlier t.
        if not isinstance(df, pd.DataFrame) or len(df) == 0:
            return []
        if isinstance(t, bool) or not isinstance(t, int) \
                or t < 0 or t >= len(df):
            return []
        ts = df.index[t]
        if not isinstance(ts, pd.Timestamp) or pd.isna(ts):
            return []
        frames = _causal_frames(
            _frames_from(df.iloc[:t + 1],
                         threaded=self._threaded()), ts)
        if _is_degraded(frames=frames):
            return []
        state = self._chain_state(frames)
        if not isinstance(state, NarrativeState) \
                or not _exact_int(state.state) \
                or state.state != ENTRY:
            return []
        entry_frame = _entry_frame(frames)
        if entry_frame is None:
            return []
        sig = _signal_from_state(state, entry_frame, index=t,
                                 timestamp=ts)
        if sig is None:
            return []
        return [sig]

    def candidates(self, ctx: EngineContext,
                   exit_mode: str | None = None) -> list[Candidate]:
        """One candidate per ENTRY episode, only on a COMPLETE chain.

        ``exit_mode``: ``"control"`` (``simulate_signal_v2`` — the
        shipped exit, and the default while ``LADDER_ADOPTED`` is
        False) or ``"ladder"`` (the STATE 5 plan's own TP1/TP2/TP3
        via :func:`_simulate_state5_ladder`).  One candidate per
        ENTRY episode over the window (see :meth:`_scan_episodes`).
        A ladder candidate whose plan is missing a leg, or whose
        fill collapses ``rr_tp2`` below 2.0, is REFUSED (no
        candidate, no hand-filled TP).  Degraded mode (no HTF leg
        attached) refuses on either arm.
        """
        if exit_mode is None:
            exit_mode = DEFAULT_EXIT_MODE
        if type(exit_mode) is not str \
                or exit_mode not in ("control", "ladder"):
            raise ValueError(f"unknown exit_mode {exit_mode!r}")
        df = getattr(ctx, "df", None)
        if not isinstance(df, pd.DataFrame) or len(df) < 40 \
                or not _valid_frame(df):
            return []
        if _is_degraded(frames=_frames_from(
                df, threaded=self._threaded())):
            return []
        out: list[Candidate] = []
        for _, sig, state in self._scan_episodes(df):
            if exit_mode == "ladder":
                oc = _simulate_state5_ladder(df, sig)
            else:
                oc = simulate_signal_v2(df, sig)
            if oc is None:
                continue
            if not _exact_int(sig.direction) \
                    or sig.direction not in (1, -1) \
                    or not _is_num(sig.score) \
                    or not _is_num(sig.entry_ref):
                continue
            side = "long" if sig.direction == 1 else "short"
            out.append(Candidate(
                playbook=self.name, outcome=oc,
                base_score=_num(sig.score),
                thesis=(f"narrative {side} @ {sig.entry_ref:.1f} "
                        f"[{exit_mode}]: {state.describe()}"),
                context={"narrative_state": state.state,
                         "narrative": state.describe(),
                         "zone": __import__("copy").deepcopy(
                             state.zone)
                         if type(state.zone) is dict else {},
                         "exit_mode": exit_mode,
                         "score_calibrated": SCORE_CALIBRATED,
                         "ladder_adopted": LADDER_ADOPTED}))
        return out

    def _tactical_pattern(self, bars, direction: int,
                          trigger_ctx: dict) -> dict | None:
        """Trigger-path evaluation: bars may be a frames dict or
        a single DataFrame.  Returns the chain's entry geometry
        when the chain is complete at ``direction``, else None.
        Direction is exact +/-1 and the geometry is the strict
        _entry_geometry — junk refuses, never a fabricated
        score-80 pattern."""
        if not _exact_int(direction) or direction not in (1, -1):
            return None
        if isinstance(bars, dict):
            frames = _clock_clean(_clean_frames(bars))
            if _is_degraded(frames=frames):
                return None
        elif isinstance(bars, pd.DataFrame):
            frames = _frames_from(bars, threaded=self._threaded())
            if _is_degraded(frames=frames):
                return None
        else:
            return None
        state = self._chain_state(frames)
        ok, _ = chain_check(state, direction)
        geometry = _entry_geometry(state)
        if not ok or geometry is None:
            return None
        entry_price, stop, targets = geometry
        return {
            "score": chain_score(state),
            "invalidation": stop,
            "costs": {"stop_distance": abs(entry_price - stop)},
            "entry": entry_price, "stop": stop,
            "target": targets[0],
            "pattern": self.name,
            "location": _num(state.zone.get("level")),
            "reason": state.describe(),
        }
