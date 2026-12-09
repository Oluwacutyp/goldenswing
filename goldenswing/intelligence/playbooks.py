"""Playbook migration into the intelligence interfaces (blueprint
§5/§6, Phase 5 start).

Every registered playbook declares its own blueprint §6
timeframe-role map and is evaluated through the independent
timeframe frames/states — not through the old H1-centred warming
loop.  The evaluation runs each playbook's OWN detection
(``candidates``) on its own formation/trigger frames, with the
formation frame threaded for the two-clock families, the H4 frame
threaded for the range family, and the slice's frames attached for
narrative — the same threading the runner performs, on the same
frames the readers produced.

A playbook that cannot be evaluated through the intelligence
interfaces is recorded as BLOCKED with a named reason; it is never
reported as "0 candidates" when it could not scan at all.

Blocked (3) — the ``needs_states`` playbooks.  Their scan paths
require featurized MarketState objects from the engine's
FeatureEngine pipeline; the slice's independent TimeframeState is
a different object, and passing ``[]`` silently finds nothing
(fvg_midline, sweep_reversal) or crashes (trendline_retest).
Threading the engine's MarketState reader for the formation frame
(or porting the three detectors to read the slice's
TimeframeState/swings directly) is the follow-up; until then they
are blocked, not silent.

Role-map derivation (from the registry spec + the families' own
``scenario_clocks``):
- formation = spec.native_tf (the generation clock)
- refinement = spec.refinement_tf (only the range family declares
  one; qm_m5's M15 is the bundle's established map, preserved)
- trigger = spec.trigger_tf or native_tf (the playbook's own entry
  clock, never an H1 default)
- entry = trigger
- management = formation (the trend/auction/mean-reversion/session
  families' own scenario_clocks declare the trade managed against
  the structure that formed it; vol agrees; the QM natives agree)
- invalidation = formation (the structure that formed the setup
  invalidates it)
- context = one step above formation on the nine-ladder (D1 is its
  own context — W1 is not in the slice)
- expected_horizon = the spec's declared management horizon on the
  trigger clock (qm_m5 keeps the bundle's exact "M5 scalp,
  30-120 min"; qm_d1 keeps "D1 swing, multi-day")

No strategy rule is changed: the playbooks run unmodified, on real
frames, and the migration only reads their candidates.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from ..execution.playbook_registry import PLAYBOOK_NAMES, spec_for, trigger_tf_of
from .data import ABOVE_TF, NINE_TFS
from .roles import TimeframeRoleMap
from .setup import Setup

#: Playbooks whose scan path requires featurized MarketState
#: objects (``needs_states = True`` on the class) — blocked with a
#: named reason, never reported as "0 candidates".
STATES_GATED: tuple[str, ...] = (
    "fvg_midline", "sweep_reversal", "trendline_retest")

#: The bundle's established role maps for the two QM natives
#: (blueprint §6, exact names).  qm_m5's M15 refinement is the
#: bundle's map — the registry declares no refinement for it.
_QM_ROLE_MAPS: dict[str, TimeframeRoleMap] = {
    "qm_m5": TimeframeRoleMap(
        context_tf="H4", formation_tf="M5", refinement_tf="M15",
        trigger_tf="M5", entry_tf="M5", management_tf="M5",
        invalidation_tf="M5",
        expected_horizon="M5 scalp, 30-120 min"),
    "qm_d1": TimeframeRoleMap(
        context_tf="D1", formation_tf="D1", refinement_tf=None,
        trigger_tf="D1", entry_tf="D1", management_tf="D1",
        invalidation_tf="D1",
        expected_horizon="D1 swing, multi-day"),
}

#: The slice's repo state, for the per-playbook version stamp.
PLAYBOOK_VERSION = "slice a535b517"


def role_map_for(name: str) -> TimeframeRoleMap:
    """The blueprint §6 role map for ``name`` (immutable)."""
    if name in _QM_ROLE_MAPS:
        return _QM_ROLE_MAPS[name]
    spec = spec_for(name)
    if spec is None:
        raise ValueError(f"unregistered playbook {name!r}")
    formation = spec.native_tf
    trigger = trigger_tf_of(name) or formation
    horizon = spec.management_horizon
    return TimeframeRoleMap(
        context_tf=ABOVE_TF.get(formation, formation),
        formation_tf=formation,
        refinement_tf=spec.refinement_tf,
        trigger_tf=trigger,
        entry_tf=trigger,
        management_tf=formation,
        invalidation_tf=formation,
        expected_horizon=f"{trigger} {horizon}")


@dataclass
class PlaybookResult:
    """One playbook's evaluation through the intelligence interfaces."""
    name: str
    status: str            # evaluated | no_signal | blocked | error
    role_map: TimeframeRoleMap
    setup: Setup | None = None
    n_candidates: int = 0
    reason: str = ""

    def as_dict(self) -> dict:
        return {
            "playbook": self.name,
            "status": self.status,
            "role_map": self.role_map.as_dict(),
            "setup": self.setup.as_dict() if self.setup else None,
            "n_candidates": self.n_candidates,
            "reason": self.reason,
        }


def _signal_ts(sig, trig_frame: pd.DataFrame) -> pd.Timestamp:
    """A candidate signal's formed time: the signal's own timestamp
    when it carries one (the signal bar's real time on the frame it
    was built on), else the trigger frame's bar at its index.
    Narrative's signal index points into its M15 entry frame, not
    the trigger frame — the timestamp is the frame-independent
    fact, so it is the primary source."""
    ts = getattr(sig, "timestamp", None)
    if ts is not None:
        return pd.Timestamp(ts)
    return pd.Timestamp(trig_frame.index[int(sig.index)])


def _candidate_ts(cand, trig_frame: pd.DataFrame) -> pd.Timestamp | None:
    """A candidate's signal time, or None when the signal carries
    no usable time (no timestamp and no index into the trigger
    frame) — such a candidate cannot be placed at or before as_of
    and is skipped by the caller."""
    try:
        return _signal_ts(cand.outcome.signal, trig_frame)
    except Exception:  # noqa: BLE001 - unusable candidate, None
        return None


def _candidate_to_setup(name: str, cand, trig_frame: pd.DataFrame,
                        as_of: pd.Timestamp) -> Setup:
    """Convert the latest candidate into a Setup with its role map.
    The setup is the playbook's own signal — entry/stop/targets are
    its geometry, not invented — and it walks the lifecycle to
    ``candidate``, as the bundle's QM setup does."""
    sig = cand.outcome.signal
    formed_ts = _signal_ts(sig, trig_frame)
    direction = int(sig.direction)
    role_map = role_map_for(name)
    setup = Setup(
        setup_id=(f"{name}-{formed_ts.strftime('%Y%m%d-%H%M')}-"
                  f"{'long' if direction > 0 else 'short'}"),
        playbook=name,
        playbook_version=f"{name} v1 ({PLAYBOOK_VERSION})",
        direction=direction,
        entry=float(sig.entry_ref),
        stop=float(sig.invalidation),
        targets=[float(t) for t in (sig.targets or [])],
        role_map=role_map, formed_ts=formed_ts)
    setup.transition("formed", f"{name} pattern formed", formed_ts)
    setup.transition("refined", "structural context checked", formed_ts)
    setup.transition("armed", f"{name} level armed", formed_ts)
    setup.transition("triggered", f"price reached the {name} level",
                     formed_ts)
    setup.transition("candidate", "evaluated as a candidate", as_of)
    return setup


def evaluate_playbook(name: str, frames: dict[str, pd.DataFrame],
                      states: dict, as_of: pd.Timestamp) -> PlaybookResult:
    """Evaluate one playbook through the intelligence interfaces.

    ``frames``/``states`` are the slice's independent nine-timeframe
    frames/states; ``as_of`` is the decision instant.  The playbook
    runs its own ``candidates`` on its own formation/trigger frames
    and the latest candidate at or before ``as_of`` becomes the
    setup — or an honest no-signal / blocked / error result."""
    role_map = role_map_for(name)
    if name in STATES_GATED:
        return PlaybookResult(
            name=name, status="blocked", role_map=role_map,
            reason=(f"{name} needs_states: its scan path requires "
                    f"featurized MarketState objects from the "
                    f"engine's FeatureEngine pipeline; the slice's "
                    f"independent TimeframeState is a different "
                    f"object.  Passing [] would silently find "
                    f"nothing (or crash for trendline_retest). "
                    f"Thread the engine's MarketState reader for "
                    f"the formation frame, or port the detector to "
                    f"read the slice's TimeframeState/swings."))
    spec = spec_for(name)
    if spec is None:
        return PlaybookResult(
            name=name, status="error", role_map=role_map,
            reason=f"unregistered playbook {name!r}")
    formation_tf = spec.native_tf
    trigger_tf = trigger_tf_of(name) or formation_tf
    form_frame = frames.get(formation_tf)
    trig_frame = frames.get(trigger_tf)
    if form_frame is None or trig_frame is None:
        return PlaybookResult(
            name=name, status="error", role_map=role_map,
            reason=(f"missing frame: formation {formation_tf} or "
                    f"trigger {trigger_tf} not in the slice frames"))
    try:
        pb = spec.playbook_class()
        # Thread the family's own frame APIs (the runner's shape):
        # two-clock families get their formation frame; the range
        # family gets its H4 frame; vol gets its formation clock.
        if hasattr(pb, "set_formation"):
            pb.set_formation(form_frame, formation_tf)
        if hasattr(pb, "set_h4_frame"):
            pb.set_h4_frame(frames["H4"])
        if hasattr(pb, "set_formation_tf"):
            pb.set_formation_tf(formation_tf)
        # Narrative reads the slice's frames from the trigger
        # frame's attrs (real M15/M5, never fabricated).  Copy so
        # the shared frame is not mutated.
        scan_frame = trig_frame
        if name == "narrative":
            scan_frame = trig_frame.copy()
            scan_frame.attrs["frames"] = {
                tf: frames[tf] for tf in NINE_TFS if tf in frames}
        from ..playbooks.base import EngineContext
        ctx = EngineContext(df=scan_frame, states=[], years=1.0,
                            instrument="XAUUSD")
        cands = pb.candidates(ctx)
    except Exception as e:  # noqa: BLE001 - reported, never swallowed
        return PlaybookResult(
            name=name, status="error", role_map=role_map,
            reason=f"{type(e).__name__}: {e}")
    # Latest candidate at or before as_of (by the signal's own
    # timestamp — the frame-independent fact).  A candidate with no
    # usable time is skipped, not placed.
    at_or_before = []
    for cand in cands:
        ts = _candidate_ts(cand, trig_frame)
        if ts is None:
            continue
        if ts <= as_of:
            at_or_before.append((ts, cand))
    if not at_or_before:
        return PlaybookResult(
            name=name, status="no_signal", role_map=role_map,
            n_candidates=0,
            reason=(f"no {name} candidate at or before {as_of} "
                    f"({len(cands)} in the full frame)"))
    at_or_before.sort(key=lambda pair: pair[0])
    latest_ts, latest = at_or_before[-1]
    try:
        setup = _candidate_to_setup(name, latest, trig_frame, as_of)
    except Exception as e:  # noqa: BLE001 - reported, never swallowed
        return PlaybookResult(
            name=name, status="error", role_map=role_map,
            n_candidates=len(cands),
            reason=f"setup conversion failed: {type(e).__name__}: {e}")
    return PlaybookResult(
        name=name, status="evaluated", role_map=role_map, setup=setup,
        n_candidates=len(cands),
        reason=(f"latest candidate formed {latest_ts} "
                f"({len(cands)} in the frame)"))


def evaluate_all(frames: dict[str, pd.DataFrame], states: dict,
                 as_of: pd.Timestamp) -> dict[str, PlaybookResult]:
    """Evaluate all 31 registered playbooks.  A playbook that
    errors is reported as an error result, never an exception
    escaping the evaluation."""
    return {name: evaluate_playbook(name, frames, states, as_of)
            for name in PLAYBOOK_NAMES}


def migration_status(results: dict[str, PlaybookResult]) -> dict:
    """The migration record: which playbooks are migrated (evaluated
    or honest no-signal through the intelligence interfaces) and
    which remain (blocked / error, with reasons)."""
    migrated = sorted(n for n, r in results.items()
                      if r.status in ("evaluated", "no_signal"))
    remaining = {n: r.reason for n, r in sorted(results.items())
                 if r.status in ("blocked", "error")}
    return {
        "total": len(results),
        "migrated": migrated,
        "n_migrated": len(migrated),
        "remaining": remaining,
        "n_remaining": len(remaining),
        "evaluated": sorted(n for n, r in results.items()
                            if r.status == "evaluated"),
        "no_signal": sorted(n for n, r in results.items()
                            if r.status == "no_signal"),
    }
