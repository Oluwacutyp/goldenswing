"""Pending validity re-judgment (owner correction 2026-12-12,
replacing score-decay bar counting): a resting pending is
re-read against full current context every entry-clock close;
the playbook re-score is one evidence input.  It dies only
when conviction collapses — never after N bars below a floor,
never because time passed.  A re-score crash abstains as
evidence; it never cancels by itself.
"""
from types import SimpleNamespace

import pandas as pd
import pytest

from goldenswing.execution.executor import OrderResult
from goldenswing.execution.mt5_runner import (
    MT5Runner, MT5RunnerConfig, PendingOrderState)
from goldenswing.live.hierarchy import TimeframeStack


class _Exec:
    def __init__(self):
        self.cancelled: list[int] = []

    def cancel_pending(self, ticket):
        self.cancelled.append(ticket)
        return OrderResult(True, ticket=ticket)

    def positions(self, symbol=None):
        return []


class _StubPB:
    name = "fvg_midline"

    def __init__(self, sigs=None, exc=None):
        self._sigs = sigs
        self._exc = exc

    def live_signal(self, states, t, df=None):
        if self._exc is not None:
            raise self._exc
        return list(self._sigs or [])


def _runner(tmp_path, *, pb, **cfg_kw):
    cfg = MT5RunnerConfig(
        journal_path=tmp_path / "mt5_journal.jsonl",
        risk_state_path=tmp_path / "mt5_risk.json",
        kill_switch_path=tmp_path / "mt5_KILL",
        **cfg_kw)
    runner = MT5Runner(cfg, feed=None, executor=_Exec())
    h1 = pd.DataFrame(
        {"open": [2000.0] * 60, "high": [2001.0] * 60,
         "low": [1999.0] * 60, "close": [2000.5] * 60,
         "volume": [100] * 60, "real_volume": [0] * 60,
         "spread": [30] * 60},
        index=pd.date_range("2026-01-01", periods=60, freq="h",
                            tz="UTC"))
    runner._stack = TimeframeStack.from_frames({"H1": h1})
    runner._playbooks = [pb]
    return runner


def _pending(runner, *, score=80.0, level=2000.0):
    # Placed at the live edge.  There is no expiry to dodge:
    # validity conviction is what is being tested.
    state = PendingOrderState(
        ticket=777, kind="limit", direction=1, level=level,
        volume=0.01, sl=1990.0, tp=2030.0, alert_id="MT5-x",
        playbook="fvg_midline", zone=None, invalidation=1990.0,
        placed_bar=58, expiry_bar=58 + 4, placed_score=score)
    runner._pending_orders[777] = state
    return state


def _h1_close(runner):
    # Grow the frame one bar per close, as live closes do —
    # validity judges once per entry-clock close.
    h1 = runner._stack.frames["H1"]
    nxt = h1.index[-1] + pd.Timedelta(hours=1)
    runner._stack.frames["H1"] = pd.concat([h1, pd.DataFrame(
        {"open": [2000.0], "high": [2001.0], "low": [1999.0],
         "close": [2000.5], "volume": [100], "real_volume": [0],
         "spread": [30]}, index=[nxt])])
    runner._on_h1_close(
        {"mid": 2000.5, "time": nxt.to_pydatetime()}, {})


def _sig(score, entry_ref=2000.0, direction=1, atr=10.0):
    return SimpleNamespace(direction=direction, score=score,
                           entry_ref=entry_ref, atr=atr)


def test_gone_setup_erodes_conviction_until_collapse(tmp_path):
    # The playbook no longer emits the setup: conviction falls
    # every close and the pending dies when it collapses —
    # journaled with the evidence, not after a bar count.
    runner = _runner(tmp_path, pb=_StubPB(sigs=[]))
    # Context turned too: regime now argues the other way.
    # Rescore-gone alone in a neutral context erodes to
    # weakened; collapse is the evidence agreeing.
    runner._live_setup = {"regime": "trend", "direction": -1}
    state = _pending(runner, score=60.0)
    convictions = []
    for _ in range(40):
        if 777 not in runner._pending_orders:
            break
        _h1_close(runner)
        if state.validity is not None:
            convictions.append(state.validity.conviction)
    assert 777 not in runner._pending_orders
    assert runner.executor.cancelled == [777]
    assert convictions == sorted(convictions, reverse=True)
    notes = [r["text"] for r in runner.journal.records()
             if r.get("type") == "note"]
    assert any("validity_collapse" in n for n in notes)
    assert any("rescore" in n for n in notes)


def test_neutral_context_never_ages_out(tmp_path):
    # Setup still re-emits at the floor and context is neutral:
    # many closes pass, the pending lives — time alone never
    # kills (the three-days-resting case).
    runner = _runner(tmp_path, pb=_StubPB(sigs=[_sig(60.0)]))
    _pending(runner, score=60.0)
    for _ in range(72):  # three days of H1 closes
        _h1_close(runner)
    assert 777 in runner._pending_orders
    assert runner.executor.cancelled == []


def test_recovery_raises_conviction(tmp_path):
    pb = _StubPB(sigs=[])
    runner = _runner(tmp_path, pb=pb)
    state = _pending(runner, score=60.0)
    _h1_close(runner)
    _h1_close(runner)
    low = state.validity.conviction
    pb._sigs = [_sig(95.0)]  # setup re-emits strongly
    _h1_close(runner)
    _h1_close(runner)
    assert 777 in runner._pending_orders
    assert state.validity.conviction > low


def test_below_floor_reemission_argues_against(tmp_path):
    pb = _StubPB(sigs=[_sig(40.0)])  # re-emits below floor 60
    runner = _runner(tmp_path, pb=pb)
    state = _pending(runner, score=60.0)
    before = None
    for _ in range(40):
        if 777 not in runner._pending_orders:
            break
        _h1_close(runner)
        if before is None and state.validity is not None:
            before = state.validity.conviction
    # Below-floor re-emission erodes conviction and is the
    # weakest evidence; alone in neutral context it weakens
    # rather than kills — collapse needs the context to agree.
    assert state.validity.conviction < before
    assert "rescore" in state.last_verdict["weakest"]


def test_wrong_direction_or_level_is_gone_evidence(tmp_path):
    pb = _StubPB(sigs=[_sig(90.0, direction=-1)])
    runner = _runner(tmp_path, pb=pb)
    state = _pending(runner, score=60.0)
    _h1_close(runner)
    first = state.validity.conviction
    pb._sigs = [_sig(90.0, entry_ref=2050.0)]  # far from level
    for _ in range(40):
        if 777 not in runner._pending_orders:
            break
        _h1_close(runner)
    assert state.validity.conviction < first
    assert "rescore" in state.last_verdict["weakest"]


def test_rejudgment_disabled_leaves_pending_alone(tmp_path):
    runner = _runner(tmp_path, pb=_StubPB(sigs=[]),
                     score_decay_enabled=False)
    _pending(runner)
    for _ in range(10):
        _h1_close(runner)
    assert 777 in runner._pending_orders


def test_reevaluation_crash_abstains_never_cancels(tmp_path):
    # A crashed re-score is absent evidence, not a verdict:
    # the pending is judged on the remaining context and a
    # neutral context keeps it alive.
    runner = _runner(tmp_path,
                     pb=_StubPB(exc=RuntimeError("boom")))
    _pending(runner, score=80.0)
    for _ in range(5):
        _h1_close(runner)
    assert 777 in runner._pending_orders
    notes = [r["text"] for r in runner.journal.records()
             if r.get("type") == "note"]
    assert any("validity re-score failed" in n for n in notes)


def test_placed_score_recorded_at_track_time(tmp_path):
    runner = _runner(tmp_path, pb=_StubPB(sigs=[]))
    sig = _sig(77.0)
    order = SimpleNamespace(ticket=888, kind="limit", direction=1,
                            price=2000.0, volume=0.01, sl=1990.0,
                            tp=2030.0, alert_id="MT5-y")
    state = runner._track_pending_order(
        order, playbook="fvg_midline", zone=None, invalidation=1990.0,
        placed_bar=50, sig=sig, verdict=None, track_request=None)
    assert state.placed_score == pytest.approx(77.0)
    assert state.decay_bars == 0
