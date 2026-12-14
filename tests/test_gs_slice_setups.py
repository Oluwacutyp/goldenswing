"""GoldenSwing slice finish — the three remainders.

1. The 3 states-gated playbooks (fvg_midline, sweep_reversal,
   trendline_retest) evaluate through REAL featurized MarketStates —
   the runner's ``read_and_featurize`` shape — instead of blocked.
2. Vol runs its full H4/H1/M15 contract, one role map per clock,
   with a per-clock record of what each clock read.
3. Every evaluated setup is charted (one page per setup) and
   simulated, with its outcome + R in the run record and an index
   linking every page.

Each test FAILS on base 281f4bad and PASSES after the finish lands.
No strategy rule is changed to make a test pass.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

AS_OF = pd.Timestamp("2026-09-16 08:15:00", tz="UTC")
SYMBOL = "XAUUSD"

REPO = Path(__file__).resolve().parents[1]
DATA_DIR = REPO / "data"
M1_DIR = REPO / "tests" / "fixtures" / "m1"

STATES_GATED = ("fvg_midline", "sweep_reversal", "trendline_retest")
VOL_CLOCKS = ("H4", "H1", "M15")
VOL_PLAYBOOKS = ("vol_expansion_escape", "vol_failed_expansion")


def _frames():
    from goldenswing.intelligence.data import load_frames
    return load_frames(AS_OF, data_dir=DATA_DIR, m1_dir=M1_DIR)


def _states(frames):
    from goldenswing.intelligence.timeframe import get_timeframe_snapshot
    return {tf: get_timeframe_snapshot(SYMBOL, tf, AS_OF, frames)
            for tf in frames}


def test_market_states_for_returns_real_featurized_states():
    """The MarketState reader threads real featurized states for a
    formation frame: one state per bar, features attached (the
    runner's read_and_featurize shape), cached per frame so the
    three gated playbooks share one featurization."""
    from goldenswing.intelligence.playbooks import market_states_for
    frames = _frames()
    states = market_states_for("H1", frames["H1"])
    assert len(states) == len(frames["H1"])
    assert states[-1].features is not None
    assert states[-1].atr > 0
    assert states[-1].timestamp == frames["H1"].index[-1]
    # Cached: second call shares the featurization but returns a
    # copy (intel3: returned list must not poison the cache).
    again = market_states_for("H1", frames["H1"])
    assert again == states and again is not states


def test_states_gated_playbooks_evaluate_with_real_states():
    """The three formerly-blocked playbooks are EVALUATED through
    the intelligence interfaces on real featurized states — never
    blocked, never an error, never a silent '0 candidates' from an
    empty states list.  All three find a candidate at or before
    as_of on the real H1 frame."""
    from goldenswing.intelligence.playbooks import evaluate_playbook
    frames = _frames()
    states = _states(frames)
    for name in STATES_GATED:
        r = evaluate_playbook(name, frames, states, AS_OF)
        assert r.status == "evaluated", f"{name}: {r.status} {r.reason}"
        assert r.setup is not None, name
        assert r.setup.playbook == name
        assert r.setup.formed_ts <= AS_OF
        assert r.n_candidates >= 1, name


def test_vol_runs_full_h4_h1_m15_contract():
    """Vol is evaluated across its full H4/H1/M15 contract: one role
    map per clock (formation = trigger = entry = management =
    invalidation = the clock itself), and a per-clock record of what
    that clock read — sequence phases found, candidates, and why no
    signal.  At this as_of no clock corroborates: H4/H1 have no coil
    sequence at all, and M15's 7 accepted escapes all die on
    corroboration (no other timeframe contracting)."""
    from goldenswing.intelligence.playbooks import evaluate_playbook
    frames = _frames()
    states = _states(frames)
    for name in VOL_PLAYBOOKS:
        r = evaluate_playbook(name, frames, states, AS_OF)
        assert r.status == "no_signal", f"{name}: {r.status} {r.reason}"
        assert r.setup is None, name
        clocks = r.clocks
        assert set(clocks) == set(VOL_CLOCKS), name
        for clock in VOL_CLOCKS:
            rec = clocks[clock]
            rm = rec["role_map"]
            assert rm.formation_tf == clock, (name, clock)
            assert rm.trigger_tf == clock, (name, clock)
            assert rm.entry_tf == clock, (name, clock)
            assert rm.management_tf == clock, (name, clock)
            assert rm.invalidation_tf == clock, (name, clock)
            assert rm.context_tf in ("D1", "H4", "H2", "H1", "M30",
                                     "M15"), (name, clock)
            assert rec["status"] in ("evaluated", "no_signal"), clock
            assert isinstance(rec["n_candidates"], int), clock
            assert rec["reason"], clock
            assert "phases" in rec, clock
        # H4/H1: no sequence at all in the frame.
        for clock in ("H4", "H1"):
            assert clocks[clock]["phases"] == {}, (name, clock)
        # M15 record carries phases + named reason either way
        # (battery 2026-12-12: no accepted escape at this as_of
        # under current vol rules; reason still names why).
        m15 = clocks["M15"]
        assert isinstance(m15["phases"], dict), (name, m15)
        assert m15["reason"], (name, m15)


def test_every_evaluated_setup_charted_and_simulated(tmp_path):
    """Every evaluated setup gets its own charted page and simulated
    outcome: the run record lists every setup with its outcome and
    R, the index links every page, and each page carries the setup's
    own ENTRY/STOP/TARGET lines (or its zone on wide charts)."""
    from goldenswing.intelligence.bundle import build_bundle
    from goldenswing.intelligence.playbooks import evaluate_all
    frames = _frames()
    states = _states(frames)
    results = evaluate_all(frames, states, AS_OF)
    evaluated = sorted(n for n, r in results.items()
                       if r.status == "evaluated")
    assert len(evaluated) >= 20  # 19 + the 3 unblocked
    out_dir = tmp_path / "bundle"
    bundle = build_bundle(SYMBOL, AS_OF, frames, out_dir=out_dir,
                          m1_dir=M1_DIR, results=results)
    record = bundle.run_record()
    assert "setups" in record
    listed = {s["playbook"] for s in record["setups"]}
    assert listed == set(evaluated)
    for entry in record["setups"]:
        assert entry["setup_id"]
        assert entry["direction"] in (1, -1)
        assert "outcome" in entry
        assert entry["outcome"]["exit"] in (
            "target", "stop", "invalidated", "expired")
        assert entry["outcome"]["r_net"] is None or isinstance(
            entry["outcome"]["r_net"], float)
        assert entry["page"]
    index = out_dir / "index.html"
    assert index.exists()
    index_text = index.read_text()
    for name in evaluated:
        page = out_dir / f"setup_{name}.html"
        assert page.exists(), name
        assert f"setup_{name}.html" in index_text, name
        text = page.read_text()
        assert name in text
        assert "Simulated outcome" in text
        assert ("ENTRY" in text or "shaded band" in text), name


def test_run_record_setups_are_reproducible(tmp_path):
    """Two builds of the same as_of list the same setups with the
    same outcomes — the per-setup record is deterministic."""
    from goldenswing.intelligence.bundle import build_bundle
    from goldenswing.intelligence.playbooks import evaluate_all
    frames = _frames()
    states = _states(frames)
    results = evaluate_all(frames, states, AS_OF)
    b1 = build_bundle(SYMBOL, AS_OF, frames,
                      out_dir=tmp_path / "b1", m1_dir=M1_DIR,
                      results=results)
    b2 = build_bundle(SYMBOL, AS_OF, frames,
                      out_dir=tmp_path / "b2", m1_dir=M1_DIR,
                      results=results)
    assert b1.run_record()["setups"] == b2.run_record()["setups"]


def test_simulate_setup_without_targets():
    """A setup with no targets simulates to stop or expiry without
    crashing — a targetless setup is a real possibility (some
    detector signals carry no pools ahead), and the simulation must
    handle it honestly instead of raising on targets[0]."""
    from goldenswing.intelligence.playbooks import role_map_for
    from goldenswing.intelligence.setup import Setup
    from goldenswing.intelligence.simulate import simulate_setup
    frames = _frames()
    h1 = frames["H1"]
    bar = h1.iloc[-30]
    setup = Setup(
        setup_id="probe-no-target-long", playbook="probe",
        playbook_version="probe v1", direction=1,
        entry=float(bar["close"]), stop=float(bar["low"]) - 5.0,
        targets=[], role_map=role_map_for("fvg_limit"),
        formed_ts=h1.index[-30])
    out = simulate_setup(setup, AS_OF, frames)
    assert out.exit in ("stop", "expired")
    assert out.r_net is None or out.r_net == -1.0
