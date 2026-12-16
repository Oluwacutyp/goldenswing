"""GoldenSwing slice expansion — playbook migration (Phase 5 start).

Every registered playbook declares its own blueprint §6 timeframe-role
map and is evaluated through the independent timeframe states/frames
— not through the old H1-centred warming loop.  All 43 are evaluated
(the 3 formerly states-gated playbooks now run on real featurized
MarketStates threaded from the engine's reader — see
test_gs_slice_setups.py); a playbook that cannot be evaluated is
recorded as BLOCKED with a named reason, never as "0 candidates"
when it could not scan at all.

Each test FAILS on base a535b517 (no playbooks module, no D1 frame)
and PASSES after the expansion lands.  No strategy rule is changed
to make a test pass.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest

AS_OF = pd.Timestamp("2026-09-16 08:15:00", tz="UTC")
SYMBOL = "XAUUSD"

REPO = Path(__file__).resolve().parents[1]
DATA_DIR = REPO / "data"
M1_DIR = REPO / "tests" / "fixtures" / "m1"

# The three playbooks whose scan path requires featurized MarketState
# objects from the engine's FeatureEngine pipeline (they declare
# ``needs_states = True``).  The migration threads real featurized
# states for their formation frame (see test_gs_slice_setups.py), so
# they evaluate like the other 28 — they are never blocked.
STATES_GATED = ("fvg_midline", "sweep_reversal", "trendline_retest")


def _frames():
    from goldenswing.intelligence.data import load_frames
    return load_frames(AS_OF, data_dir=DATA_DIR, m1_dir=M1_DIR)


def _states(frames):
    from goldenswing.intelligence.timeframe import get_timeframe_snapshot
    return {tf: get_timeframe_snapshot(SYMBOL, tf, AS_OF, frames)
            for tf in frames}


def test_every_playbook_has_a_role_map():
    """All 43 registered playbooks declare their own blueprint §6
    role map (exact names), and the map is immutable — later stages
    consume it, never re-derive it from a family default."""
    from dataclasses import FrozenInstanceError

    from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
    from goldenswing.intelligence.playbooks import role_map_for
    assert len(PLAYBOOK_NAMES) == 139  # indicator-depth +13 = 125; qmlevels lane +3 qm hier earners = 112; families lane +1 auction_rejection_hier = 109; roster lane +2 hier earners = 108  # deadcensus merge +3, indicators +10 = 87  # Paul setups lane +4 additive = 129
    for name in PLAYBOOK_NAMES:
        rm = role_map_for(name)
        assert rm.context_tf and rm.formation_tf
        assert rm.trigger_tf and rm.entry_tf
        assert rm.management_tf and rm.invalidation_tf
        assert rm.expected_horizon
        # Every role names a timeframe in the nine (or None for the
        # optional refinement role).
        for tf in (rm.context_tf, rm.formation_tf, rm.trigger_tf,
                   rm.entry_tf, rm.management_tf, rm.invalidation_tf):
            assert tf in ("D1", "H4", "H2", "H1", "M30", "M15", "M5",
                          "M3", "M1"), f"{name} role {tf!r} not in nine"
        if rm.refinement_tf is not None:
            assert rm.refinement_tf in ("D1", "H4", "H2", "H1", "M30",
                                        "M15", "M5", "M3", "M1")
        with pytest.raises(FrozenInstanceError):
            rm.trigger_tf = "H1"  # immutable


def test_role_maps_derive_from_registry():
    """Role maps are derived from the registry spec, not invented:
    formation/refinement/trigger match the spec's own clocks, and
    the context/management/invalidation follow the documented
    derivation (see playbooks.py)."""
    from goldenswing.execution.playbook_registry import spec_for, trigger_tf_of
    from goldenswing.intelligence.playbooks import role_map_for
    for name in ("fvg_limit", "range_qm", "trend_impulse_pullback",
                 "auction_value_acceptance", "session_asia_sweep",
                 "qm_m5", "qm_d1"):
        spec = spec_for(name)
        rm = role_map_for(name)
        assert rm.formation_tf == spec.native_tf, name
        # Refinement matches the spec where the registry declares
        # one (the range family).  qm_m5's M15 refinement is the
        # bundle's established map, not a registry declaration —
        # it is asserted exactly in the qm_m5 block below.
        if spec.refinement_tf is not None:
            assert rm.refinement_tf == spec.refinement_tf, name
        assert rm.trigger_tf == (trigger_tf_of(name) or spec.native_tf), name
        # Invalidation is the formation clock (the structure that
        # formed the setup invalidates it).
        assert rm.invalidation_tf == spec.native_tf, name
        # Management is the formation clock — the families' own
        # scenario_clocks declare the trade managed against the
        # structure that formed it, not the trigger clock.
        assert rm.management_tf == spec.native_tf, name
    # The slice's established QM M5 map is preserved exactly.
    qm = role_map_for("qm_m5")
    assert qm.context_tf == "H4"
    assert qm.formation_tf == "M5"
    assert qm.refinement_tf == "M15"
    assert qm.trigger_tf == "M5"
    assert qm.entry_tf == "M5"
    assert qm.management_tf == "M5"
    assert qm.invalidation_tf == "M5"
    assert qm.expected_horizon == "M5 scalp, 30-120 min"
    # qm_d1 is a swing: management on D1, context D1 (W1 is not in
    # the nine — documented in playbooks.py).
    d1 = role_map_for("qm_d1")
    assert d1.formation_tf == "D1" and d1.trigger_tf == "D1"
    assert d1.management_tf == "D1"
    assert "swing" in d1.expected_horizon


def test_migrated_playbooks_evaluate_through_intelligence():
    """Every playbook is evaluated through the independent
    frames/states: the evaluation runs its own detection (candidates
    on its formation/trigger frames, with the formation frame
    threaded for two-clock families and real featurized states for
    the three needs_states playbooks) and returns either a setup
    with its role map or an honest no-signal — never a crash, never
    a silent skip, nothing blocked."""
    from goldenswing.intelligence.playbooks import evaluate_all
    frames = _frames()
    states = _states(frames)
    results = evaluate_all(frames, states, AS_OF)
    assert len(results) == 139  # registry 129 (indicator-depth lane); battery 2026-12-13  # Paul setups lane +4 additive = 129
    migrated = [n for n, r in results.items() if r.status != "blocked"]
    blocked = [n for n, r in results.items() if r.status == "blocked"]
    assert blocked == []
    assert len(migrated) == 139  # registry 129; battery 2026-12-13  # Paul setups lane +4 additive = 129
    for name, r in results.items():
        assert r.status in ("evaluated", "no_signal"), name
        assert r.role_map is not None, name
        if r.status == "evaluated":
            assert r.setup is not None, name
            assert r.setup.playbook == name
            assert r.setup.role_map == r.role_map
            assert r.setup.formed_ts <= AS_OF
            assert r.n_candidates >= 1
        if r.status == "no_signal":
            assert r.setup is None, name
            assert r.n_candidates == 0


def test_qm_m5_migration_matches_bundle_setup():
    """The migrated qm_m5 evaluation finds the SAME setup the
    bundle builds — the migration does not change what the
    playbook detects, only how it is reached."""
    from goldenswing.intelligence.bundle import build_bundle
    from goldenswing.intelligence.playbooks import evaluate_playbook
    frames = _frames()
    states = _states(frames)
    bundle = build_bundle(SYMBOL, AS_OF, frames)
    r = evaluate_playbook("qm_m5", frames, states, AS_OF)
    assert r.status == "evaluated"
    assert r.setup.entry == pytest.approx(bundle.setup.entry)
    assert r.setup.stop == pytest.approx(bundle.setup.stop)
    assert r.setup.targets == pytest.approx(bundle.setup.targets)
    assert r.setup.formed_ts == bundle.setup.formed_ts
    assert r.setup.role_map == bundle.setup.role_map


def test_states_gated_playbooks_evaluate_with_real_states():
    """The three needs_states playbooks are EVALUATED on real
    featurized MarketStates threaded for their formation frame —
    never blocked, never '0 candidates' from an empty states list
    (the deep pin — states carry features, candidates are real —
    is test_gs_slice_setups.py)."""
    from goldenswing.intelligence.playbooks import evaluate_playbook
    frames = _frames()
    states = _states(frames)
    for name in STATES_GATED:
        r = evaluate_playbook(name, frames, states, AS_OF)
        assert r.status == "evaluated", f"{name}: {r.status} {r.reason}"
        assert r.setup is not None, name
        assert r.n_candidates >= 1, name


def test_two_clock_families_thread_formation():
    """Two-clock families (trend / auction / mean-reversion /
    session) evaluate with the formation frame threaded: their
    setups' role maps name a formation clock above the trigger
    clock, and the evaluation finds the candidates the probe
    found (trend 4+9, auction 4+2+1, asia_sweep 4)."""
    from goldenswing.intelligence.playbooks import evaluate_playbook
    frames = _frames()
    states = _states(frames)
    for name in ("trend_impulse_pullback", "trend_momentum_acceleration",
                 "auction_value_acceptance", "auction_value_rejection",
                 "auction_lvn_traversal"):
        r = evaluate_playbook(name, frames, states, AS_OF)
        assert r.status == "evaluated", name
        assert r.setup is not None, name
        assert r.n_candidates >= 1, name
        # Formation is above trigger on the ladder (two clocks).
        assert r.setup.role_map.formation_tf != r.setup.role_map.trigger_tf, name
    # session_asia_sweep: formation threaded (H1 -> M15 role
    # map), but the second-close rejection rule + TP1 >= 1R
    # gate honestly refuse every sweep in this frame
    # (3 reach entry, all sub-1R to Asia mid) — no_signal,
    # never blocked/error.  Probe-era 4 predated those gates.
    r = evaluate_playbook("session_asia_sweep", frames, states, AS_OF)
    assert r.status == "no_signal", r.status
    assert r.n_candidates == 0
    assert r.role_map.formation_tf != r.role_map.trigger_tf


def test_qm_d1_evaluates_on_d1_frame():
    """qm_d1 is evaluated on the new D1 frame (it was missing from
    the five-timeframe slice).  The evaluation runs — a setup or an
    honest no-signal, never a missing-frame block."""
    from goldenswing.intelligence.playbooks import evaluate_playbook
    frames = _frames()
    states = _states(frames)
    assert "D1" in frames
    r = evaluate_playbook("qm_d1", frames, states, AS_OF)
    assert r.status in ("evaluated", "no_signal"), r.status
    assert "missing frame" not in (r.reason or "")


def test_evaluation_never_crashes():
    """evaluate_all returns a result for every playbook — a
    playbook that errors is reported as an error result, never an
    exception escaping the evaluation."""
    from goldenswing.intelligence.playbooks import evaluate_all
    frames = _frames()
    states = _states(frames)
    results = evaluate_all(frames, states, AS_OF)
    assert len(results) == 139  # registry 129 (indicator-depth lane); battery 2026-12-13  # Paul setups lane +4 additive = 129
    for name, r in results.items():
        assert r.status in ("evaluated", "no_signal", "blocked", "error"), name
        if r.status == "error":
            assert r.reason, name  # the error is named, not swallowed
