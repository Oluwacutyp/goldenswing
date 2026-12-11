"""Demotion wiring: a shadow playbook is graded but never orders.

ROSTER S2 (shipped ea1bd979) demoted 9 playbooks and TREND S4
demotes trend_momentum_acceleration — but parent verification
found the demotions were display-only: nothing in the order
path consulted the shadow list or the class live flag, so a
losing playbook (PF 0.65-0.88, worst -134.3R) could still be
evaluated AND ordered.  This lane wires the mechanism:

- SHADOW_PLAYBOOK_NAMES derives from the whole registry (all
  families), not just ROSTER_SPECS.
- _executes() returns False for a shadow name: the signal path
  logs decision="shadow" and never orders.
- _place_live_order() refuses a shadow playbook at the shared
  order boundary (defense-in-depth: no route can bypass it).
- _run_qm_d1() respects _executes like _run_qm_m5() already
  does (the native D1 route had no execute-list gate at all).

These tests pin that: a demoted playbook's signal is graded
(the evaluation still lands in the journal) but places no
order, on every route.
"""
from __future__ import annotations

import importlib
import json
from types import SimpleNamespace

from test_confluence_rework import _point3_frames, _runner, _StubPB
from test_qm_d1 import BEARISH
from test_qm_d1 import _df as _d1_df

from goldenswing.execution.mt5_config import (
    EXECUTE_PLAYBOOK_NAMES,
    SHADOW_PLAYBOOK_NAMES,
)
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.live.zones import StructuralZone

# The 9 ROSTER-demoted playbooks on this base (live=False).
DEMOTED = ("inversion", "turtle_soup", "v_reversal",
           "retracement_trap", "order_block",
           "range_qm", "range_mean_reversion",
           "range_compression_breakout", "narrative")


def _signal_drive(tmp_path, name):
    """One stub signal for ``name`` through the shared signal
    path (the point-3 acceptance geometry).  Returns
    (runner, stats, signal records)."""
    runner = _runner(tmp_path)
    frames = _point3_frames()
    zone = StructuralZone(
        tf="H4", side="support", level=4110.0, top=4122.0,
        bottom=4098.0, score=85.0, tier="MAJOR", status="active",
        touches=0, atr=12.0, displacement_atr=2.5,
        departure_atr=2.5, swing_ts="2026-10-18T00:00:00+00:00")
    runner._structural_zones = [zone]
    runner._stack = SimpleNamespace(frames=frames)
    runner._last_tick = {"mid": 4114.0, "spread": 0.3}
    h1 = frames["H1"]
    sig = SimpleNamespace(
        direction=1, score=72.0, entry_ref=4114.0,
        invalidation=4090.0, targets=[4180.0], atr=12.0,
        index=len(h1) - 1, factors=["absorption"])
    pb = _StubPB(name, sig)
    runner._get_playbooks = lambda: [pb]
    verdict = {
        "allowed": True, "bias_d1": -1, "bias_h4": 1,
        "regime": "trend", "direction": 1,
        "zone": {"top": 4122.0, "bottom": 4098.0, "level": 4110.0},
        "major_zone": zone.to_dict(),
        "trigger": "absorption", "entry": 4114.0, "stop": 4090.0,
        "target": 4180.0, "risk": 24.0, "entry_clock": "M15",
        "session": {}, "amd_phase": "accumulation",
        "qm": {"status": "none"}, "volume": {"volume_ratio": 1.2},
        "dxy_corr": -0.35, "urgency": None,
    }
    stats: dict = {"signals": 0, "gated": 0}
    runner._run_signal_path(h1, len(h1) - 1, [], 1.0, verdict, stats)
    records = [json.loads(line) for line in
               (tmp_path / "mt5_journal.jsonl").read_text().splitlines()
               if line.strip()]
    sig_recs = [r for r in records if r.get("type") == "signal"
                and r.get("playbook") == name]
    return runner, stats, sig_recs


def test_shadow_derivation_covers_all_families(monkeypatch):
    """A non-ROSTER live=False class lands in the shadow tier.

    Simulates the TREND S4 demotion
    (trend_momentum_acceleration) before it ships: the
    ROSTER-only derivation misses it, so it would stay
    executable while /playbooks called it live."""
    from goldenswing.execution import mt5_config
    from goldenswing.playbooks.trend_momentum import TrendMomentumAccelerationPlaybook
    assert TrendMomentumAccelerationPlaybook.live is True
    monkeypatch.setattr(
        TrendMomentumAccelerationPlaybook, "live", False)
    importlib.reload(mt5_config)
    try:
        assert ("trend_momentum_acceleration"
                in mt5_config.SHADOW_PLAYBOOK_NAMES)
        assert ("trend_momentum_acceleration"
                not in mt5_config.EXECUTE_PLAYBOOK_NAMES)
    finally:
        monkeypatch.undo()
        importlib.reload(mt5_config)
    # And the real tier is exactly the 9 demoted playbooks.
    assert tuple(mt5_config.SHADOW_PLAYBOOK_NAMES) == tuple(DEMOTED)


def test_shadow_tier_is_the_full_registry_demoted_set():
    """Guard: the shadow tier is exactly the registry's
    live=False set — no more, no less, whatever family."""
    assert tuple(SHADOW_PLAYBOOK_NAMES) == tuple(
        s.name for s in PLAYBOOK_REGISTRY
        if not s.playbook_class.live)
    assert tuple(EXECUTE_PLAYBOOK_NAMES) == tuple(
        s.name for s in PLAYBOOK_REGISTRY
        if s.playbook_class.live)


def test_shadow_playbook_does_not_execute(tmp_path):
    """_executes() is False for every demoted playbook and True
    for every live one, on the default config (no explicit
    execute_playbooks tuple)."""
    runner = _runner(tmp_path)
    assert runner.cfg.execute_playbooks is None
    for name in DEMOTED:
        assert not runner._executes(name), \
            f"{name} is shadow but still execute-eligible"
    for name in EXECUTE_PLAYBOOK_NAMES:
        assert runner._executes(name), \
            f"{name} is live but not execute-eligible"
    assert runner._executes("qm_m5") and runner._executes("qm_d1")


def test_explicit_narrowing_cannot_reinstate_shadow(tmp_path):
    """Shadow wins over an explicit execute_playbooks tuple:
    an owner narrowing that lists a demoted playbook does not
    re-enable it — re-promotion (live=True) is the only way
    back.  The live member of the same tuple still executes."""
    runner = _runner(tmp_path, execute_playbooks=(
        "order_block", "fvg_midline"))
    assert not runner._executes("order_block")
    assert runner._executes("fvg_midline")
    assert not runner._executes("judas_swing")


def test_shadow_signal_graded_but_never_orders(tmp_path):
    """The demoted playbook's signal is evaluated and journaled
    (decision=shadow) but places NO order — the whole point of
    the tier.  order_block is the worst ROSTER demotion
    (PF 0.67, -134.3R)."""
    runner, stats, sig_recs = _signal_drive(tmp_path, "order_block")
    assert stats.get("executed", 0) == 0
    assert runner.executor.orders == []
    assert sig_recs, "the shadow signal must still be graded"
    assert sig_recs[-1]["decision"] == "shadow"
    text = (tmp_path / "mt5_journal.jsonl").read_text()
    assert "not_executable" in text or "execute_list" in text


def test_live_signal_still_orders(tmp_path):
    """Control: the same drive with a live playbook places the
    order — the gate is the shadow tier, not the harness."""
    runner, stats, sig_recs = _signal_drive(tmp_path, "fvg_midline")
    assert stats.get("executed") == 1
    assert len(runner.executor.orders) == 1
    assert sig_recs and sig_recs[-1]["decision"] == "accepted"


def test_place_live_order_refuses_shadow_playbook(tmp_path):
    """Defense-in-depth at the shared order boundary: even a
    caller that bypasses _executes cannot submit a shadow
    playbook's order.  Mirrors the execution-eligibility stamp
    refusal in the same function."""
    from mt5_fakes import FakeMT5
    from test_mt5_runner import FakeExecutor
    from test_mt5_runner import _runner as _iso_runner

    from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig
    from goldenswing.live.hierarchy import TimeframeStack
    feed = MT5Feed(MT5FeedConfig(), mt5_module=FakeMT5())
    feed.connect()
    runner = _iso_runner(tmp_path, feed=feed,
                         executor=FakeExecutor())
    runner._stack = TimeframeStack.from_frames(feed.warm_start_all())
    sig = SimpleNamespace(direction=1, score=80.0, entry_ref=2000.0,
                          invalidation=1990.0, targets=[2030.0],
                          atr=10.0, index=100)
    stats: dict = {"executed": 0}
    runner._place_live_order(SimpleNamespace(name="order_block"),
                             sig, stats)
    assert runner.executor.orders == []
    assert stats.get("executed", 0) == 0
    text = (tmp_path / "mt5_journal.jsonl").read_text()
    assert "shadow" in text.lower()
    assert "never submitted" in text


def test_place_live_order_still_places_for_live_playbook(tmp_path):
    """Control: the boundary refusal is shadow-only."""
    from mt5_fakes import FakeMT5
    from test_mt5_runner import FakeExecutor
    from test_mt5_runner import _runner as _iso_runner

    from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig
    from goldenswing.live.hierarchy import TimeframeStack
    feed = MT5Feed(MT5FeedConfig(), mt5_module=FakeMT5())
    feed.connect()
    runner = _iso_runner(tmp_path, feed=feed,
                         executor=FakeExecutor())
    runner._stack = TimeframeStack.from_frames(feed.warm_start_all())
    sig = SimpleNamespace(direction=1, score=80.0, entry_ref=2000.0,
                          invalidation=1990.0, targets=[2030.0],
                          atr=10.0, index=100)
    stats: dict = {"executed": 0}
    runner._place_live_order(SimpleNamespace(name="fvg_midline"),
                             sig, stats)
    assert len(runner.executor.orders) == 1
    assert stats["executed"] == 1


def test_qm_d1_route_respects_shadow(tmp_path, monkeypatch):
    """The native D1 route had NO execute-list gate at all
    (unlike qm_m5, which checks _executes): a demoted qm_d1
    would still order.  Simulate the demotion by adding qm_d1
    to the runner's shadow set — the route must return early
    with no order and an eval record, never reaching the desk
    machinery.  The control run (no patch) proves the frame
    yields a candidate that proceeds, so the patched early
    return is the gate, not an empty frame."""
    from mt5_fakes import FakeMT5
    from test_mt5_runner import FakeExecutor
    from test_mt5_runner import _runner as _iso_runner

    from goldenswing.execution import mt5_runner as _mr
    from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig
    from goldenswing.live.hierarchy import TimeframeStack

    def _live_runner(path):
        feed = MT5Feed(MT5FeedConfig(), mt5_module=FakeMT5())
        feed.connect()
        runner = _iso_runner(path, feed=feed, executor=FakeExecutor())
        runner._stack = TimeframeStack.from_frames(
            feed.warm_start_all())
        return runner

    # Control: the BEARISH frame yields a candidate that the
    # route carries through the desk machinery.
    (tmp_path / "control").mkdir()
    (tmp_path / "patched").mkdir()
    control = _live_runner(tmp_path / "control")
    assert control._executes("qm_d1")
    out = control._run_qm_d1(_d1_df(BEARISH))
    assert out, "control must proceed — else the test is vacuous"
    # Patched: qm_d1 demoted — the route returns early.
    runner = _live_runner(tmp_path / "patched")
    shadowed = tuple(list(SHADOW_PLAYBOOK_NAMES) + ["qm_d1"])
    monkeypatch.setattr(_mr, "SHADOW_PLAYBOOK_NAMES", shadowed)
    assert not runner._executes("qm_d1")
    out = runner._run_qm_d1(_d1_df(BEARISH))
    assert out == []
    assert runner.executor.orders == []
    text = (tmp_path / "patched" / "mt5_journal.jsonl").read_text()
    assert "execute_list" in text
