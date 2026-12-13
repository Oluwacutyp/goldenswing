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

import pandas as pd

from ..backtest.harness import (ExitConfig, Outcome,
                                simulate_signal_v2)
from ..contextmap import HuntingGround
from ..golden.detector import GoldenSignal
from ..live.narrative import (ENTRY, NarrativeState, advance,
                              chain_check)
from .base import Candidate, EngineContext, Playbook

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


def _attached_frames(df) -> dict:
    """Frames the caller actually attached (no H1 injection)."""
    if df is None:
        return {}
    try:
        attached = dict(getattr(df, "attrs", {}) or {}).get(
            "frames") or {}
    except (AttributeError, TypeError):
        return {}
    return {k: v for k, v in attached.items()
            if v is not None and len(v)}


def _is_degraded(df=None, frames=None) -> bool:
    """True when no HTF leg (H4/D1/W1/MN1) is attached.

    A bare single frame, or a stack of only LTF frames, cannot
    carry the chain's HTF zone leg — the chain is refused, never
    armed on one frame's swings.
    """
    attached = frames if frames is not None \
        else _attached_frames(df)
    return not any(k in HTF_FRAMES and v is not None and len(v)
                   for k, v in (attached or {}).items())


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
    """
    links = 0
    if state.zone:
        links += 1
    if state.sweep:
        links += 1
    if (state.displacement or {}).get("valid"):
        links += 1
    if (state.confirm or {}).get("decision") in (
            "confirm", "wait_retracement", "complex_pullback"):
        links += 1
    fresh = float((state.freshness or {}).get("effective_score", 0.0)
                  or 0.0)
    from ..finite import clamp_finite, finite_or
    fresh = clamp_finite(fresh, 0.0, 100.0, 0.0)
    move = float((state.displacement or {}).get("move_atr", 0.0)
                 or 0.0)
    move = max(0.0, finite_or(move, 0.0))
    score = (10.0 * links + 20.0 * (fresh / 100.0)
             + 20.0 * min(move / 3.0, 1.0))
    return clamp_finite(score, 0.0, 100.0, 0.0)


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
    exits = exits or ExitConfig()
    t = sig.index
    n = len(df)
    if t + 1 >= n:
        return None
    open_ = df["open"].to_numpy(dtype=float)
    high = df["high"].to_numpy(dtype=float)
    low = df["low"].to_numpy(dtype=float)
    close = df["close"].to_numpy(dtype=float)

    d = sig.direction
    entry = float(open_[t + 1])
    inv = sig.invalidation
    stop = float(inv)
    risk = (entry - stop) * d
    if risk <= 0:
        return None
    targets = [float(x) for x in (sig.targets or [])
               if x is not None]
    if len(targets) < 3:
        return None
    tp1, tp2, tp3 = targets[0], targets[1], targets[2]
    if not all((tp - entry) * d > 0 for tp in (tp1, tp2, tp3)):
        return None
    if not ((tp2 - tp1) * d > 0 and (tp3 - tp2) * d > 0):
        return None
    if (tp2 - entry) * d / risk < RR_TP2_FLOOR:
        return None

    last = min(t + exits.horizon, n - 1)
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
        exit_price, exit_idx, reason = float(close[last]), last, \
            "timeout"

    r_net = r_banked + rest_frac * d * (exit_price - entry) / risk \
        - exits.cost / risk
    return Outcome(signal=sig, entry_index=t + 1,
                   exit_index=exit_idx, exit_reason=reason,
                   r_net=float(r_net), hold_bars=exit_idx - t,
                   partial_taken=tp1_done or tp2_done,
                   wicked_inv=wicked, ladder=True,
                   tp1_taken=tp1_done, tp2_taken=tp2_done,
                   tp1_price=tp1, tp2_price=tp2)


def _entry_frame(frames: dict):
    """First non-empty entry frame, M15 -> M5 -> H1.

    (The old ``frames.get("M15") or ...`` chain evaluated a
    DataFrame's truth value, which raises — the playbook could
    never select an entry frame when one was attached.)
    """
    for tf in ("M15", "M5", "H1"):
        frame = frames.get(tf)
        if frame is not None and len(frame):
            return frame
    return None


def _frames_from(df, states=None, threaded: dict | None = None) -> dict:
    frames: dict = {}
    if threaded:
        frames.update({k: v for k, v in threaded.items()
                       if v is not None and len(v)})
    if df is not None:
        try:
            attached = dict(getattr(df, "attrs", {}) or {}).get(
                "frames") or {}
        except Exception:
            attached = {}
        if attached:
            frames.update(attached)
        if "H1" not in frames and len(df):
            frames["H1"] = df
    return frames


def _causal_frames(frames_full: dict, ts) -> dict:
    """Each frame truncated to bars at or before ``ts`` (views).

    The chain is driven bar-by-bar over the window; a frame must
    never see a bar after the bar being evaluated.
    """
    out = {}
    for tf, frame in (frames_full or {}).items():
        if frame is None or len(frame) == 0:
            continue
        try:
            k = frame.index.searchsorted(ts, side="right")
        except (TypeError, ValueError):
            k = len(frame)
        if k:
            out[tf] = frame.iloc[:k]
    return out


def _signal_from_state(state: NarrativeState, entry_frame,
                       index: int | None = None) -> GoldenSignal | None:
    if state.state != ENTRY or not state.entry:
        return None
    entry_price = float(state.entry["price"])
    stop = float(state.entry["stop"])
    # The opposing-zone adjustment can null a leg (STATE 4 sets
    # tp3 = None when no opposing-adjusted TP3 exists).  A null
    # leg is a MISSING leg, never a crash: it is dropped here, so
    # the ladder (which needs all three legs) refuses the
    # candidate while the v2 control still sees the live legs.
    targets = [float(t) for t in state.entry.get("targets", [])
               if t is not None]
    sig = GoldenSignal(
        index=int(len(entry_frame) - 1) if index is None
        else int(index),
        timestamp=entry_frame.index[-1],
        direction=int(state.direction),
        score=chain_score(state),
        kind="narrative",
        factors=["htf_zone", "liquidity_sweep", "displacement",
                 "choch_bos_fvg", "narrative_chain_complete"],
        entry_zone=(entry_price, entry_price),
        entry_ref=entry_price,
        invalidation=stop,
        targets=targets,
        atr=float(state.entry.get("atr", 0.0) or 0.0))
    sig.live_context = {
        "narrative_state": int(state.state),
        "narrative": state.describe(),
        "zone": dict(state.zone),
        "sweep": dict(state.sweep),
        "displacement": dict(state.displacement),
        "confirm": {k: (str(v) if not isinstance(v, dict) else v)
                    for k, v in dict(state.confirm).items()},
    }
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
        self._stack_frames = dict(frames) if frames else None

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
        if h1 is None or len(h1) == 0:
            return []
        state: NarrativeState | None = None
        prev_entry = False
        episodes: list[tuple[int, GoldenSignal, NarrativeState]] = []
        for i in range(40, len(h1)):
            frames_i = _causal_frames(frames_full, h1.index[i])
            state = self._chain_state(frames_i, state)
            if state.state == ENTRY and not prev_entry:
                entry_frame = _entry_frame(frames_i)
                if entry_frame is None:
                    entry_frame = h1.iloc[:i + 1]
                sig = _signal_from_state(state, entry_frame,
                                         index=i)
                if sig is not None:
                    episodes.append((i, sig, state))
            prev_entry = state.state == ENTRY
        return episodes

    def live_signal(self, states: list, t: int, df=None) -> list:
        if df is None or len(df) == 0:
            return []
        frames = _frames_from(df, threaded=self._threaded())
        if _is_degraded(frames=frames):
            return []
        state = self._chain_state(frames)
        if state.state != ENTRY:
            return []
        entry_frame = _entry_frame(frames)
        if entry_frame is None:
            entry_frame = df
        sig = _signal_from_state(state, entry_frame)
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
        if exit_mode not in ("control", "ladder"):
            raise ValueError(f"unknown exit_mode {exit_mode!r}")
        df = ctx.df
        if df is None or len(df) < 40:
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
            side = "long" if sig.direction > 0 else "short"
            out.append(Candidate(
                playbook=self.name, outcome=oc,
                base_score=float(sig.score),
                thesis=(f"narrative {side} @ {sig.entry_ref:.1f} "
                        f"[{exit_mode}]: {state.describe()}"),
                context={"narrative_state": int(state.state),
                         "narrative": state.describe(),
                         "zone": dict(state.zone),
                         "exit_mode": exit_mode,
                         "score_calibrated": SCORE_CALIBRATED,
                         "ladder_adopted": LADDER_ADOPTED}))
        return out

    def _tactical_pattern(self, bars, direction: int,
                          trigger_ctx: dict) -> dict | None:
        """Trigger-path evaluation: bars may be a frames dict or
        a single DataFrame.  Returns the chain's entry geometry
        when the chain is complete at ``direction``, else None."""
        if isinstance(bars, dict):
            frames = dict(bars)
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
        if not ok or not state.entry:
            return None
        entry_price = float(state.entry["price"])
        stop = float(state.entry["stop"])
        targets = [float(t) for t in state.entry.get("targets", [])
                   if t is not None]
        return {
            "score": chain_score(state),
            "invalidation": stop,
            "costs": {"stop_distance": abs(entry_price - stop)},
            "entry": entry_price, "stop": stop,
            "target": targets[0] if targets else None,
            "pattern": self.name,
            "location": state.zone.get("level"),
            "reason": state.describe(),
        }
