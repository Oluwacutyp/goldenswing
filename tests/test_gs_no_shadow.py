"""No shadow: every registered playbook is live and executable.

Owner order 2026-12-10: "no shadow means no shadow, doesn't
matter how you reword it."  There is no shadow tier — not a
grading tier, not a holding pen, not "flagged off".  A playbook
is live and trading, or it is being fixed while staying live.
The only off-switch is the manual per-playbook kill switch
(``disabled_playbooks``), an operator control, not a tier.

These tests pin that: EXECUTE is every registry name, every
playbook class carries live=True, no SHADOW_PLAYBOOK_NAMES
exists anywhere, and the default config executes every
evaluated playbook.  The positive controls prove the order
path still works for live playbooks, and the qm_d1 gate test
proves the native D1 route still respects the execute list
(via the explicit tuple, not a shadow set).
"""
from __future__ import annotations

import json
from types import SimpleNamespace

from test_confluence_rework import _point3_frames, _runner, _StubPB
from test_qm_d1 import BEARISH
from test_qm_d1 import _df as _d1_df

from goldenswing.execution import mt5_config
from goldenswing.execution.mt5_config import EXECUTE_PLAYBOOK_NAMES
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.live.zones import StructuralZone


def test_all_registered_playbooks_live_and_executable(tmp_path):
    """No shadow tier: EXECUTE is all 34, every class live=True."""
    assert not hasattr(mt5_config, "SHADOW_PLAYBOOK_NAMES"), \
        "the shadow tier must not exist, under any name"
    assert tuple(EXECUTE_PLAYBOOK_NAMES) == tuple(
        s.name for s in PLAYBOOK_REGISTRY), \
        "EXECUTE must be the whole registry — all 43"
    assert len(EXECUTE_PLAYBOOK_NAMES) == 129  # indicator-depth +13 = 125; qmlevels lane +3 qm hier earners = 112; families lane +1 auction_rejection_hier = 109; roster lane +2 hier earners = 108  # deadcensus merge +3, indicators +10 = 87  # Paul setups lane +4 additive = 129
    for spec in PLAYBOOK_REGISTRY:
        assert spec.playbook_class.live is True, \
            f"{spec.name} is not live"
    runner = _runner(tmp_path)
    assert runner.cfg.execute_playbooks is None
    for name in EXECUTE_PLAYBOOK_NAMES:
        assert runner._executes(name), \
            f"{name} is live but not execute-eligible"
    assert runner._executes("qm_m5") and runner._executes("qm_d1")


def test_explicit_narrowing_still_narrows(tmp_path):
    """The explicit execute_playbooks tuple still narrows
    execution to exactly its members; evaluation is
    unaffected (the kill switch is separate)."""
    runner = _runner(tmp_path, execute_playbooks=("fvg_midline",))
    assert runner._executes("fvg_midline")
    assert not runner._executes("judas_swing")
    assert not runner._executes("order_block")
    assert not runner._executes("qm_m5")


def _signal_drive(tmp_path, name):
    """One stub signal for ``name`` through the shared signal
    path (the point-3 acceptance geometry).  Returns
    (runner, stats, signal records)."""
    runner = _runner(tmp_path)
    frames = _point3_frames()
    # Reader entry-source gate (owner case 2026-12-11): a setup
    # born at an H4 zone with NO lower-TF confirmation now WAITS
    # (first-touch neither declared nor validated for
    # fvg_midline) — the point-3 M15 absorption tail (closes
    # 4114/4113/4115, flat at the entry) is exactly that
    # unconfirmed shape, so this control would test the wait,
    # not shadow.  Give the M15 the confirmation the gate asks
    # for: a displacement leg rising through the 4114 entry
    # (closes 4116/4119/4122, acceptance beyond the level) —
    # the reader then hunts on M15 and the order proceeds.
    # Local copy only: the shared point-3 frames keep their
    # absorption shape for the confluence tests.
    m15 = frames["M15"].copy()
    for i, close in enumerate((4116.0, 4119.0, 4122.0)):
        pos = len(m15) - 3 + i
        m15.iloc[pos, m15.columns.get_loc("open")] = close - 3.0
        m15.iloc[pos, m15.columns.get_loc("high")] = close + 1.0
        m15.iloc[pos, m15.columns.get_loc("low")] = close - 6.0
        m15.iloc[pos, m15.columns.get_loc("close")] = close
    frames["M15"] = m15
    # Judgment minimum-evidence bar: a take needs >= 2 measured
    # reads.  The point-3 H1 leg (closes ...4116/4120) reads
    # displacement "none" under current ATR — one follow-through
    # read only, abstain.  Strengthen the local H1 leg through
    # the 4114 entry (closes 4118/4124/4130): displacement +
    # acceptance + follow-through, a genuine take.
    h1f = frames["H1"].copy()
    for i, close in enumerate((4118.0, 4124.0, 4130.0)):
        pos = len(h1f) - 3 + i
        h1f.iloc[pos, h1f.columns.get_loc("open")] = close - 4.0
        h1f.iloc[pos, h1f.columns.get_loc("high")] = close + 1.0
        h1f.iloc[pos, h1f.columns.get_loc("low")] = close - 5.0
        h1f.iloc[pos, h1f.columns.get_loc("close")] = close
    frames["H1"] = h1f
    zone = StructuralZone(
        tf="H4", side="support", level=4110.0, top=4122.0,
        bottom=4098.0, score=85.0, tier="MAJOR", status="active",
        touches=0, atr=12.0, displacement_atr=2.5,
        departure_atr=2.5, swing_ts="2026-10-18T00:00:00+00:00")
    runner._structural_zones = [zone]
    runner._stack = SimpleNamespace(frames=frames)
    # Tick clock pinned to the frames' own last bar (Wed
    # 2026-10-21 13:00 UTC): without a tick time the order
    # boundary falls back to the wall clock, and the
    # Friday-close / market-closed gates refuse on a Friday
    # evening or weekend — calendar, not shadow.
    runner._last_tick = {"mid": 4114.0, "spread": 0.3,
                         "time": "2026-10-21T13:00:00+00:00"}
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


def test_live_signal_still_orders(tmp_path):
    """Control: a live playbook's signal places the order."""
    runner, stats, sig_recs = _signal_drive(tmp_path, "fvg_midline")
    assert stats.get("executed") == 1
    assert len(runner.executor.orders) == 1
    assert sig_recs and sig_recs[-1]["decision"] == "accepted"


def test_place_live_order_still_places_for_live_playbook(tmp_path):
    """Control: the shared order boundary places a live
    playbook's order."""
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
    # Pin the tick clock to a trading weekday (Wed 2026-10-21):
    # with no tick the order boundary reads the WALL clock, and
    # on a Friday evening / weekend the Friday-close and
    # market-closed gates refuse — the control then fails for
    # the calendar, not for shadow.  Those gates have their
    # own tests (test_entry_gates.py).
    runner._last_tick = {"mid": 2000.0, "spread": 0.3,
                         "time": "2026-10-21T13:00:00+00:00"}
    sig = SimpleNamespace(direction=1, score=80.0, entry_ref=2000.0,
                          invalidation=1990.0, targets=[2030.0],
                          atr=10.0, index=100)
    stats: dict = {"executed": 0}
    runner._place_live_order(SimpleNamespace(name="fvg_midline"),
                             sig, stats)
    assert len(runner.executor.orders) == 1
    assert stats["executed"] == 1


def test_qm_d1_route_respects_execute_list(tmp_path):
    """The native D1 route respects _executes like _run_qm_m5()
    does: with an explicit execute list that excludes qm_d1,
    the route returns early with no order.  The control run
    (no narrowing) proves the frame yields a candidate that
    proceeds, so the narrowed early return is the gate, not
    an empty frame."""
    from mt5_fakes import FakeMT5
    from test_mt5_runner import FakeExecutor
    from test_mt5_runner import _runner as _iso_runner

    from goldenswing.feed.mt5 import MT5Feed, MT5FeedConfig
    from goldenswing.live.hierarchy import TimeframeStack

    def _live_runner(path, **kw):
        feed = MT5Feed(MT5FeedConfig(), mt5_module=FakeMT5())
        feed.connect()
        runner = _iso_runner(path, feed=feed, executor=FakeExecutor(),
                             **kw)
        runner._stack = TimeframeStack.from_frames(
            feed.warm_start_all())
        return runner

    # Control: the BEARISH frame yields a candidate that the
    # route carries through the desk machinery.
    (tmp_path / "control").mkdir()
    (tmp_path / "narrowed").mkdir()
    control = _live_runner(tmp_path / "control")
    assert control._executes("qm_d1")
    out = control._run_qm_d1(_d1_df(BEARISH))
    assert out, "control must proceed — else the test is vacuous"
    # Narrowed: qm_d1 excluded from the execute list — the
    # route returns early.
    runner = _live_runner(tmp_path / "narrowed",
                          execute_playbooks=("fvg_midline",))
    assert not runner._executes("qm_d1")
    out = runner._run_qm_d1(_d1_df(BEARISH))
    assert out == []
    assert runner.executor.orders == []
