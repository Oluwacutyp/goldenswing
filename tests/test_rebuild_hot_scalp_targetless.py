"""Rebuild follow-up (survey-fix lane 5, shipped 59c9cef): a Hot Scalp
setup with no target DEFERS in the sleeve instead of dying — but a
targetless candidate that still reaches promotion was handed a
PHANTOM target by the runner.

``_hot_scalp_order_targets`` (mt5_runner.py) returns ``[0.0]`` for ANY
targetless candidate (``float(candidate.get("target_reference") or
0.0)``).  Nothing on the promotion route catches it: the cost gate
never runs there (``_place_hot_scalp_candidate`` never calls
``gate_paper_signal``).  And the earned profit-lock IS live for
hot_scalp — with ``_tp1 = 0.0`` a long earns its lock on the first M5
close after the fill (``(_m5_close - 0.0) * 1 > 0`` for any real
close) and exits almost immediately.

The fix: a targetless candidate hands the shared order path an EMPTY
ladder (``[]``), never ``[0.0]``.  The downstream path was verified
in code to carry an empty ladder before this change was made:

- order placement (``_place_live_order``): ``take_profit`` is
  ``float(_targets[0]) if _targets else None`` and the request
  carries ``targets=list(_targets)`` — an empty ladder places a
  stop-only market order, no broker TP;
- management plan (``management_block_for`` /
  ``build_management_plan``): ``management_target`` is None when
  there are no targets; partial tiers are R-based TickConfig tiers
  (``_narrative_tiers(plan) or tick_cfg.partial_tiers``), never
  target-indexed;
- judgment (``measure_decision_structure``): the targets loop takes
  the first measurable target; empty targets leave ``target_level``
  None and the hot-scalp seam carries no ``inferred`` dict, so
  ``expected_r`` is None — absent, never invented, never a gate;
- profit-lock (``_manage_positions_bar_close``): the acceptance feed
  is guarded by ``pos.targets`` — an empty ladder can never earn;
- reconcile drift, close classification, ``_risk_reward`` and the
  self-audit's ``_register_closes`` all guard on a non-empty
  targets list first (a targetless close is unmeasurable for the
  audit, not a crash).

This file pins the whole chain: the ladder itself, the judgment's
absent (never invented) payoff, the order + position carrying no
phantom, and the profit-lock never earning on an empty ladder.
The profit-lock leg constructs its position directly, so it is a
PIN on the guard the fix relies on, not a failing-first leg — the
failing-first legs are the ladder and the order path, which read
through ``_hot_scalp_order_targets``.
"""

from types import SimpleNamespace

import pytest
from test_hot_scalp_earned_lock import (
    ACCEPT_CLOSE,
    STOP0,
    TICKET,
)
from test_hot_scalp_earned_lock import (
    _ctx as _el_ctx,
)
from test_hot_scalp_earned_lock import (
    _notes as _el_notes,
)
from test_hot_scalp_earned_lock import (
    _open as _el_open,
)
from test_hot_scalp_earned_lock import (
    _runner as _el_runner,
)
from test_hot_scalp_earned_lock import (
    _stack as _el_stack,
)
from test_mt5_tick_clock import FakeExecutor, _runner, _tick

from goldenswing.execution.judgment import evaluate_judgment
from goldenswing.execution.mt5_runner import (
    _hot_scalp_order_targets,
    execution_intent_for,
    management_block_for,
)

# ---------------------------------------------------------------- the ladder

def test_targetless_candidate_returns_an_empty_ladder():
    """No planned targets, no staged tp1/tp2, no target reference —
    the ladder is empty, never the phantom [0.0]."""
    assert _hot_scalp_order_targets({}) == []
    assert _hot_scalp_order_targets({"target_reference": 0.0}) == []
    assert _hot_scalp_order_targets({"target_reference": None}) == []
    assert _hot_scalp_order_targets(
        {"targets": {"tp1": None, "tp2": None}}) == []
    assert _hot_scalp_order_targets({"planned_targets": []}) == []
    assert _hot_scalp_order_targets(
        {"planned_targets": [], "targets": {},
         "target_reference": 0.0}) == []


def test_targeted_candidates_unchanged():
    """The fix touches only the targetless fallback — every real
    target still rides the ladder exactly as before."""
    assert _hot_scalp_order_targets(
        {"planned_targets": [3955.51, 3964.50],
         "targets": {"tp1": 3955.51, "tp2": 3964.50},
         "target_reference": 3955.51}) == [3955.51, 3964.50]
    assert _hot_scalp_order_targets(
        {"targets": {"tp1": 101.0, "tp2": 102.0},
         "target_reference": 101.0}) == [101.0, 102.0]
    assert _hot_scalp_order_targets({"target_reference": 99.5}) == [99.5]


# ------------------------------------------------------- judgment: no payoff

def test_targetless_judgment_reports_no_payoff_instead_of_inventing_one():
    """A targetless hot-scalp candidate judged on its geometry:
    no target level exists, no room_r is inferred on this seam,
    so expected_r is None — absent, never invented, never a gate.
    (The verdict itself abstains on the frameless evidence; the
    pin here is the absent payoff, not the decision.)"""
    candidate = {
        "direction": 1, "entry": 2001.8, "stop": 1991.85,
        "targets": [], "score": 80.0, "asymmetry_score": None,
    }
    evidence = {
        "observed": {"bias_d1": 1, "bias_h4": 1,
                     "stop_dist": abs(2001.8 - 1991.85)},
        "supporting": ["signal factor: hot_scalp trigger at 2001.80"],
        "contradictory": [],
        "evidence_groups": {},
    }
    verdict = evaluate_judgment(candidate=candidate, decision={},
                                evidence=evidence, context={},
                                frames=None, entry_tf="M5")
    assert verdict["expected_r"] is None
    assert verdict["structure"]["target_level"] is None


# ------------------------------------------------- order path: no phantom

def _wire_feed(runner):
    runner.feed = SimpleNamespace(
        account_state=lambda: {"equity": 10000.0, "balance": 10000.0,
                               "free_margin": 10000.0,
                               "trade_mode": 0},
        order_margin=lambda *, volume, price, direction:
            float(volume) * 100.0 * float(price) / 500.0)


def _promotion_sig(candidate):
    """The signal ``_place_hot_scalp_candidate`` builds at
    mt5_runner.py:13217 — same fields, same order."""
    sig = SimpleNamespace(
        direction=1, entry_ref=2001.8, invalidation=1991.85,
        targets=_hot_scalp_order_targets(candidate),
        atr=1.47, index=30, score=80.0, execution_eligible=True)
    sig.execution_intent = execution_intent_for("hot_scalp", sig)
    sig.setup_key = "hot_scalp:targetless-test"
    sig.trigger_key = "hot_scalp:targetless-test@2026-10-26T09:00:00+00:00"
    sig.management = management_block_for("hot_scalp", sig)
    return sig


def test_targetless_candidate_reaches_order_path_with_empty_ladder(
        tmp_path):
    """End to end through the shared order path: the order carries
    take_profit None and targets [], the opened position carries
    targets [], the management block carries management_target
    None — and 0.0 appears nowhere as a target."""
    executor = FakeExecutor()
    runner = _runner(tmp_path, executor=executor)
    _wire_feed(runner)
    runner._last_tick = _tick("2026-10-26 09:00", 2001.8)
    sig = _promotion_sig({})
    assert sig.management["management_target"] is None
    stats: dict = {}
    runner._place_live_order(SimpleNamespace(name="hot_scalp"), sig,
                             stats, verdict={"entry": 2001.8},
                             score=None)
    assert len(executor.orders) == 1
    order = executor.orders[0]
    assert order["tp"] is None
    assert stats.get("executed") == 1
    ticket = order["ticket"]
    pos = runner.tick_manager.position(ticket)
    assert pos is not None
    assert list(pos.targets) == []
    assert 0.0 not in list(pos.targets)
    journal = (tmp_path / "mt5_journal.jsonl").read_text()
    assert "take_profit\": 0.0" not in journal
    assert "\"targets\": [0.0]" not in journal


def test_targeted_candidate_still_places_with_its_target(tmp_path):
    """Control: the same path with a real target still carries it
    onto the broker order and the position — Slice S1: the
    broker TP sits at the RUNNER leg (2042.335), not at TP1
    (2021.7), so the remainder lives past its first target;
    the position's own target list still carries TP1 2021.7
    (risk = stop0 1991.4825 − fill 2001.8 = 10.3175; TP2
    2032.0175, runner 2042.335)."""
    executor = FakeExecutor()
    runner = _runner(tmp_path, executor=executor)
    _wire_feed(runner)
    runner._last_tick = _tick("2026-10-26 09:00", 2001.8)
    sig = _promotion_sig({"target_reference": 2021.7})
    assert sig.management["management_target"] == pytest.approx(2021.7)
    stats: dict = {}
    runner._place_live_order(SimpleNamespace(name="hot_scalp"), sig,
                             stats, verdict={"entry": 2001.8},
                             score=None)
    assert len(executor.orders) == 1
    assert executor.orders[0]["tp"] == pytest.approx(2042.335)
    pos = runner.tick_manager.position(executor.orders[0]["ticket"])
    assert list(pos.targets) == [pytest.approx(2021.7)]


# --------------------------------------- profit-lock: never earns on empty

def test_targetless_position_never_earns_profit_lock(tmp_path):
    """PIN (see module docstring): a targetless hot_scalp position
    whose M5 bar closes ABOVE the entry — the exact close that
    earned the lock instantly under the phantom [0.0] — earns
    nothing, journals nothing, and keeps its structural stop.
    The acceptance feed is guarded by ``pos.targets``."""
    ex = _el_runner(tmp_path, FakeExecutor(), None)
    runner = ex
    runner._stack = _el_stack(ACCEPT_CLOSE)
    _el_open(runner.tick_manager, targets=())
    runner._position_ctx = {TICKET: _el_ctx(runner)}
    runner._manage_positions_bar_close({}, clocks=("M5",))
    state = runner.tick_manager.pl_state(TICKET)
    assert state["earned"] is False
    assert state["done"] is False
    assert "profit lock EARNED" not in _el_notes(tmp_path)
    assert runner.tick_manager.effective_stop(TICKET) == pytest.approx(
        STOP0)


def test_targetless_position_rides_to_structural_stop(tmp_path):
    """The targetless position's honest exit: with no lock ever
    earned, a collapse through the structural stop exits at the
    stop itself — never at a phantom lock level."""
    ex = _el_runner(tmp_path, FakeExecutor(), None)
    runner = ex
    runner._stack = _el_stack(ACCEPT_CLOSE)
    _el_open(runner.tick_manager, targets=())
    runner._position_ctx = {TICKET: _el_ctx(runner)}
    runner._manage_positions_bar_close({}, clocks=("M5",))
    tm = runner.tick_manager
    hits = []
    for price in (4138.55, 4141.36, 4120.0, 4112.0, 4110.20, 4100.0):
        acts = tm.on_tick(TICKET, price)
        assert [a for a in acts if a.kind == "modify_sl"] == []
        hits += [(price, a) for a in acts if a.kind == "stop_hit"]
    assert hits
    assert hits[0][0] == 4110.20
    assert all(a.level == pytest.approx(STOP0) for _, a in hits)
    assert tm.effective_stop(TICKET) == pytest.approx(STOP0)
    assert tm.pl_state(TICKET)["done"] is False
