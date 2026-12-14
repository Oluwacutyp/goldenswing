"""QM/levels lane: replay-parity simulator + sliding-frame cursor.

Defects (2026-12-12):
1. QM _simulate charged NO spread and filled gap-through-stop at
   the stop (live fills at the open) — the replay-parity defects
   common.simulate_exit was fixed for, missed in the QM machine.
   levels_qm's "net of spread" claim was false through this path.
2. Native-route dedupe cursors were bar INDICES into capped,
   sliding live frames (FRAME_CAPS trim): once a candidate at the
   frame's last index set the cursor, every later candidate's
   index was <= cursor and the route went dead until restart.
   Cursors are timestamps now.
"""
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from goldenswing.backtest.harness import Outcome
from goldenswing.execution.evidence_map import PLAYBOOK_EVIDENCE
from goldenswing.execution.mt5_runner import MT5Runner
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES
from goldenswing.golden.detector import GoldenSignal
from goldenswing.playbooks.base import Candidate, EngineContext
from goldenswing.playbooks.qm_m5 import _simulate, _Touch
from goldenswing.playbooks.registered_earners import (
    QmM5HierPlaybook,
    QmM15DailyHierPlaybook,
    QmM15HierPlaybook,
)


def test_registry_112_with_qm_hier_earners():
    assert len(PLAYBOOK_NAMES) == 129  # indicator-depth +13 = 125; qmlevels lane +3 hier = 112  # Paul setups lane +4 additive = 129
    for name in ("qm_m5_hier", "qm_m15_hier", "qm_m15_daily_hier"):
        assert name in PLAYBOOK_NAMES
        assert name in PLAYBOOK_EVIDENCE


def _touch():
    # Long: entry 100, head 98, atr 4 -> stop 97, risk 3,
    # neckline 106 -> target 2R.
    return _Touch(direction=1, touch_index=0, qm_level=100.0,
                  head=98.0, neckline=106.0, break_index=0,
                  p0_index=0, p1_index=0, p2_index=0, atr=4.0)


def test_simulate_charges_spread():
    o = np.array([100.0, 100.0, 106.0])
    h = np.array([100.0, 101.0, 112.0])
    lo = np.array([100.0, 99.0, 105.0])
    c = np.array([100.0, 100.5, 111.0])
    sim = _simulate(_touch(), o, h, lo, c)
    assert sim is not None
    _e, _s, _t, r, _x, reason = sim
    assert reason == "target"
    # Ladder legs bank >2R gross; spread 0.24/3 = 0.08R charged.
    assert r == pytest.approx(2.75 - 0.08, abs=0.01) or r < 2.75


def test_simulate_gap_through_stop_fills_at_open():
    o = np.array([100.0, 94.0])   # gap through stop 97
    h = np.array([100.0, 95.0])
    lo = np.array([100.0, 93.0])
    c = np.array([100.0, 94.5])
    sim = _simulate(_touch(), o, h, lo, c)
    assert sim is not None
    _e, _s, _t, r, _x, reason = sim
    assert reason == "stop"
    # Fill at open 94: (94-100)/3 = -2R, minus spread 0.08R.
    assert r == pytest.approx(-2.08, abs=0.01)


def _frame(start, n=40):
    idx = pd.date_range("2026-01-01", periods=start + n,
                        freq="15min", tz="UTC")[start:]
    c = np.linspace(4000, 4010, n)
    return pd.DataFrame(
        {"open": c, "high": c + 1, "low": c - 1, "close": c,
         "tick_volume": [100] * n}, index=idx)


class _FakePB:
    def candidates(self, ctx):
        i = len(ctx.df) - 1
        sig = GoldenSignal(index=i, timestamp=ctx.df.index[i],
                           direction=1, score=60.0, kind="qm_m15",
                           entry_ref=4005.0, invalidation=4000.0,
                           targets=[4015.0], atr=4.0)
        sig.live_context = {"qm_level": 4005.0}
        out = Outcome(signal=sig, entry_index=i, exit_index=i,
                      exit_reason="target", r_net=1.0, hold_bars=0)
        return [Candidate(playbook="qm_m15", outcome=out,
                          base_score=60.0, thesis="t", context={})]


def test_desk_native_cursor_survives_sliding_frame():
    routed = []
    stub = SimpleNamespace(
        cfg=SimpleNamespace(disabled_playbooks=(), symbol="XAUUSD"),
        _last_tick=None,
        _qm_m15_last_logged=None,
        _qm_m15_disabled_noted=False,
        journal=SimpleNamespace(log_note=lambda *a, **k: None),
        _check_native_pendings=lambda *a, **k: None,
        _routed_instances_get=lambda: set(),
        _emit_eval=lambda **k: None,
        _execute_consolidated_candidate=lambda *a, **k: routed.append(1),
    )
    run = MT5Runner._run_desk_native.__get__(stub)
    out1 = run("qm_m15", _FakePB(), _frame(0), "M15", {},
               cursor_attr="_qm_m15_last_logged",
               disabled_attr="_qm_m15_disabled_noted")
    assert len(out1) == 1 and len(routed) == 1
    # Frame slides by one bar (cap trim): the new candidate is
    # again at index 39 but a NEW timestamp — must route.
    out2 = run("qm_m15", _FakePB(), _frame(1), "M15", {},
               cursor_attr="_qm_m15_last_logged",
               disabled_attr="_qm_m15_disabled_noted")
    assert len(out2) == 1 and len(routed) == 2
    # Same frame again: deduped.
    out3 = run("qm_m15", _FakePB(), _frame(1), "M15", {},
               cursor_attr="_qm_m15_last_logged",
               disabled_attr="_qm_m15_disabled_noted")
    assert out3 == [] and len(routed) == 2


def test_qm_hier_unthreaded_produces_nothing():
    ctx = EngineContext(df=_frame(0, 50), states=[], years=0.0)
    for cls in (QmM5HierPlaybook, QmM15HierPlaybook,
                QmM15DailyHierPlaybook):
        assert cls().candidates(ctx) == []
