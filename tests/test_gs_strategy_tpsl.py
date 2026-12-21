"""GoldenSwing strategy TP/SL fix — failing-first tests.

Owner order 2026-12-07 (first live trade, ticket 646323819): the hot_scalp
TP/SL are wrong — T1 paid ~0.94R net on 2.6 risk, and the ladder rungs sat
0.5 points apart. These tests FAIL on base 03ce64e and pass after the fix:

- the ticket's exact geometry must NOT plan T1 at 3780.9 (0.94R net);
  it must plan further out (first leg clearing the 1.50R net floor) or decline;
- the planned ladder must step by structure (>= 1.0R between rungs), never
  0.5-point hierarchy rungs;
- the sleeve must consult the order-boundary cost gate (net-tp1-r >= 0.6)
  on the hot_scalp promotion path;
- scripts/risk_reset.py must default to the live engine's state file
  (data/mt5_risk_state.json), not the stale data/risk_state.json.
"""
import importlib.util
import itertools
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from goldenswing.execution.executor import AccountState
from goldenswing.execution.exness_paper import ExnessPaperExecutor
from goldenswing.execution.learning import TradeJournal
from goldenswing.execution.mt5_runner import (
    MT5Runner,
    MT5RunnerConfig,
    _hot_scalp_cost_gate,
    _hot_scalp_order_targets,
)
from goldenswing.execution.risk import gold_spec
from goldenswing.live.hot_scalp import (
    HotScalpConfig,
    _plan_targets,
    _target_hierarchy,
)
from goldenswing.live.sizing import kelly_fraction, size_for_risk


def _load_risk_reset():
    path = (Path(__file__).resolve().parents[1] / "scripts"
            / "risk_reset.py")
    spec = importlib.util.spec_from_file_location("risk_reset_under_test",
                                                  path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------- ticket replay
# Ticket 646323819 (2026-12-07, first live trade ever): SHORT hot_scalp M15,
# fill 3783.4, stop 3786.0 (structural), hierarchy legs 3780.9 / 3780.4 /
# 3780.0 on the journal chart, ladder of 372 legs 0.5 apart.  Attainable
# entry for a short is mid - spread/2; spread 0.20 (the trade placed, so
# the friction gate passed: spread <= 0.10 x 2.6 = 0.26).

def test_ticket_646323819_old_t1_rejected_new_plan_goes_further_out():
    hierarchy = [3780.9, 3780.4, 3780.0, 3779.0, 3778.5, 3776.0]
    plan = _plan_targets(hierarchy_prices=hierarchy, direction=-1,
                         entry_mid=3783.5, spread=0.20, stop=3786.0,
                         cfg=HotScalpConfig())
    # Attainable entry is the bid: 3783.4.  Risk 2.6.
    assert plan["entry_attainable"] == pytest.approx(3783.4)
    assert plan["risk"] == pytest.approx(2.6)
    # The three chart legs all pay net but below the 1.50R floor:
    # 3780.9 -> 0.92R, 3780.4 -> 1.12R, 3780.0 -> 1.27R.
    for leg in plan["legs"][:3]:
        assert leg["verdict"] == "rejected"
        assert leg["net_rr"] < 1.50
    # First leg clearing the floor is 3779.0 (net 4.3 / 2.6 = 1.65R).
    assert plan["planned_objective"] == pytest.approx(3779.0)
    assert plan["plan_kind"] == "continuation"
    # 3778.5 is 0.5 from 3779.0 (< 1.0R step of 2.6) — dropped.
    # 3776.0 is 3.0 away — kept.  The ladder is short and separated.
    assert plan["planned_targets"] == [3779.0, 3776.0]


def test_ticket_646323819_dense_372_leg_ladder_collapses():
    hierarchy = [3780.9 - 0.5 * i for i in range(372)]
    plan = _plan_targets(hierarchy_prices=hierarchy, direction=-1,
                         entry_mid=3783.5, spread=0.20, stop=3786.0,
                         cfg=HotScalpConfig())
    # The 3779.4 leg is nominally exactly 1.50R net (3.9 / 2.6),
    # but its stored float sits a hair under the floor
    # (exact net 3.899999999999909 < 3.9): the geo7b exact-
    # boundary rule refuses a hair-under leg instead of letting
    # float rounding (1.5000000000000524) dress it onto the
    # floor.  The first leg that truly clears is 3778.9.
    assert plan["legs"][3]["price"] == pytest.approx(3779.4)
    assert plan["legs"][3]["verdict"] == "rejected"
    assert plan["planned_objective"] == pytest.approx(3778.9)
    targets = plan["planned_targets"]
    assert targets[0] == pytest.approx(3778.9)
    # Every kept rung is >= 1.0R (2.6 points) from the previous one.
    assert all(abs(b - a) >= 2.599
               for a, b in itertools.pairwise(targets))
    # The dense 372-leg ladder collapses to a short separated one.
    assert len(targets) < 100
    assert len(targets) == 62


# ---------------------------------------------------------------- the floor

def test_sub_floor_leg_with_positive_net_reward_rejects_now():
    # Survey finding 1.4 used to select a ~0.9R leg ("a real scalp").
    # Owner order 2026-12-07 supersedes it: below the 1.50R floor is
    # not a trade at that leg.
    plan = _plan_targets(hierarchy_prices=[101.78], direction=1,
                         entry_mid=100.45, spread=0.02, stop=99.0,
                         cfg=HotScalpConfig())
    assert plan["legs"][0]["net_rr"] == pytest.approx(0.897, abs=1e-3)
    assert plan["legs"][0]["verdict"] == "rejected"
    assert plan["planned_objective"] is None
    assert plan["plan_kind"] == "blocked"
    assert plan["planned_targets"] == []


def test_floor_boundary_just_below_rejects_just_above_selects():
    below = _plan_targets(hierarchy_prices=[101.53], direction=1,
                          entry_mid=100.0, spread=0.02, stop=99.0,
                          cfg=HotScalpConfig())
    assert below["legs"][0]["net_rr"] < 1.50
    assert below["legs"][0]["verdict"] == "rejected"
    assert below["planned_objective"] is None
    above = _plan_targets(hierarchy_prices=[101.54], direction=1,
                          entry_mid=100.0, spread=0.02, stop=99.0,
                          cfg=HotScalpConfig())
    assert above["legs"][0]["net_rr"] > 1.50
    assert above["legs"][0]["verdict"] == "selected"
    assert above["planned_objective"] == pytest.approx(101.54)


def test_ladder_steps_by_structure_not_by_rung():
    # Legs 1.56R, 1.66R, 2.66R, 3.77R: the 1.66R rung is 0.1 from the
    # selected leg (< 1.0R step of 1.01) so it drops out of the ladder
    # even though it is viable; the later rungs are >= 1.01 apart.
    plan = _plan_targets(hierarchy_prices=[101.6, 101.7, 102.7, 103.8],
                         direction=1, entry_mid=100.0, spread=0.02,
                         stop=99.0, cfg=HotScalpConfig())
    assert plan["planned_objective"] == pytest.approx(101.6)
    assert plan["planned_targets"] == [101.6, 102.7, 103.8]
    # The full table still prices every leg (audit); only the ladder
    # is separated.
    assert [leg["price"] for leg in plan["legs"]] == \
        [101.6, 101.7, 102.7, 103.8]


def test_plan_records_the_floor_it_gated_on():
    plan = _plan_targets(hierarchy_prices=[104.0], direction=1,
                         entry_mid=100.45, spread=0.02, stop=99.0,
                         cfg=HotScalpConfig())
    assert plan["min_planned_net_rr"] == pytest.approx(1.50)
    assert plan["min_ladder_step_r"] == pytest.approx(1.0)


# ---------------------------------------------------------------- cost gate

def test_cost_gate_consulted_on_planned_ladder_passes():
    # The new planned T1 (3779.0) clears the order-boundary cost gate:
    # risk 2.6 >= 2 x spread 0.20, net-tp1-r 1.62 >= 0.6.
    ok, reason = _hot_scalp_cost_gate(
        entry_ref=3783.4, stop=3786.0, direction=-1,
        targets=[3779.0, 3776.0], spread_px=0.20)
    assert ok, reason


def test_cost_gate_consulted_refuses_when_tp1_too_close():
    # A planned T1 paying 0.54R gross with a wide spread fails both
    # legs' spirit: net-tp1-r 0.35 < 0.6.
    ok, reason = _hot_scalp_cost_gate(
        entry_ref=3783.4, stop=3786.0, direction=-1,
        targets=[3782.0], spread_px=0.50)
    assert not ok
    assert "net-tp1-r-too-low" in reason


def test_cost_gate_consulted_refuses_when_risk_too_small():
    # Risk 0.30 < 2 x spread 0.50: the stop is too tight for the cost.
    ok, reason = _hot_scalp_cost_gate(
        entry_ref=3783.4, stop=3783.7, direction=-1,
        targets=[3780.0], spread_px=0.50)
    assert not ok
    assert "risk-too-small" in reason


def test_cost_gate_passes_old_ticket_geometry_but_floor_blocks_it():
    # The cost gate alone would NOT have blocked ticket 646323819:
    # old T1 3780.9 nets 0.88R after cost — above the 0.6 floor.  The
    # planner floor (1.50R) is the real fix; the gate is the tripwire.
    ok, _reason = _hot_scalp_cost_gate(
        entry_ref=3783.4, stop=3786.0, direction=-1,
        targets=[3780.9, 3780.4, 3780.0], spread_px=0.20)
    assert ok


# ---------------------------------------------------------------- order ladder

def test_order_targets_hands_the_separated_ladder():
    candidate = {"planned_targets": [3779.0, 3776.0],
                 "targets": {"tp1": 3780.9, "tp2": 3780.4}}
    assert _hot_scalp_order_targets(candidate) == [3779.0, 3776.0]


# ---------------------------------------------------------------- reset script

def test_risk_reset_defaults_to_live_engine_state_file():
    module = _load_risk_reset()
    assert module.DEFAULT_RISK_STATE == "mt5_risk_state.json"
    engine_default = MT5RunnerConfig.__dataclass_fields__[
        "risk_state_path"].default
    assert engine_default.name == "mt5_risk_state.json"
    assert engine_default.name == module.DEFAULT_RISK_STATE


# ================================================================ owner
# refinement 2026-12-07 ~23:19 MST: flat 1% replaced by Kelly-style
# dynamic sizing; first target is the setup's real objective
# (distinct structural level, not the nearest rung); leverage
# 1:2000 verified from records and journaled live.
# (Imports for this section live in the top block.)

def _rows(wins, losses, win_r=1.0, loss_r=1.0):
    rows = [{"r_net": win_r} for _ in range(wins)]
    rows += [{"r_net": -loss_r} for _ in range(losses)]
    return rows


def test_kelly_cold_start_below_min_trades():
    # One win proves nothing: the live account has 1 closed trade.
    assert kelly_fraction([], cap=0.02)["fraction"] == pytest.approx(0.01)
    assert kelly_fraction([], cap=0.02)["source"] == "cold_start"
    assert kelly_fraction(_rows(3, 2), cap=0.02)["fraction"] == \
        pytest.approx(0.01)
    assert kelly_fraction(_rows(3, 2), cap=0.02)["source"] == "cold_start"


def test_kelly_quarter_kelly_from_journal():
    # p=0.5, b=1.1: f* = 0.5 - 0.5/1.1 = 0.04545; quarter = 0.01136.
    ev = kelly_fraction(_rows(10, 10, win_r=1.1, loss_r=1.0), cap=0.02)
    assert ev["source"] == "journal"
    assert ev["n"] == 20
    assert ev["win_rate"] == pytest.approx(0.5)
    assert ev["payoff"] == pytest.approx(1.1)
    assert ev["full_kelly"] == pytest.approx(0.04545, abs=1e-4)
    assert ev["fraction"] == pytest.approx(0.01136, abs=1e-4)


def test_kelly_negative_edge_falls_to_floor_not_zero():
    # p=0.4, b=1.5: f* = 0.4 - 0.6/1.5 = 0.0 -> floor 0.005.
    # The sizer never sizes to zero; the halt invariants decide
    # when to stop.
    ev = kelly_fraction(_rows(8, 12, win_r=1.5, loss_r=1.0), cap=0.02)
    assert ev["fraction"] == pytest.approx(0.005)
    ev2 = kelly_fraction(_rows(4, 16, win_r=1.0, loss_r=1.0), cap=0.02)
    assert ev2["fraction"] == pytest.approx(0.005)


def test_kelly_strong_edge_capped_at_risk_pct():
    # p=0.6, b=2.0: f* = 0.4, quarter = 0.10 -> capped at 0.02.
    ev = kelly_fraction(_rows(12, 8, win_r=2.0, loss_r=1.0), cap=0.02)
    assert ev["fraction"] == pytest.approx(0.02)
    # All wins: f* -> p = 1.0, quarter 0.25 -> capped at 0.02.
    ev2 = kelly_fraction(_rows(20, 0), cap=0.02)
    assert ev2["fraction"] == pytest.approx(0.02)


def test_ticket_sizing_new_rule_cold_start_matches_old():
    # Ticket 646323819 under the NEW rule, cold start (n=1 < 20):
    # f = 0.01 -> risk $0.50 on $50.34 -> wants 0.002 lots -> the
    # broker minimum floors it to 0.01 (min_override), realized
    # risk $2.60.  Stated plainly: on $52 the minimum dominates
    # ANY risk fraction — the rule change bites as balance and
    # proven edge grow (next test), not on this trade.
    spec = gold_spec()
    risk_money = 50.34 * 0.01
    result = size_for_risk(risk_money, 2.6, spec)
    assert result.ok
    assert float(result.lots) == pytest.approx(0.01)
    assert result.min_override is True
    assert float(result.realized_risk) == pytest.approx(2.60)


def test_dynamic_rule_scales_with_balance_and_edge():
    # At $500 equity with a proven f = 0.018: risk $9.00 -> 0.03
    # lots at a 2.6-point stop.  The OLD flat rule at $500: risk
    # $5.00 -> 0.01 lots.  The size grows with balance and edge.
    spec = gold_spec()
    new = size_for_risk(500.0 * 0.018, 2.6, spec)
    assert float(new.lots) == pytest.approx(0.03)
    assert float(new.realized_risk) == pytest.approx(7.80)
    old = size_for_risk(500.0 * 0.01, 2.6, spec)
    assert float(old.lots) == pytest.approx(0.01)


def _swing_frame():
    """50 M5 bars, tight range (high 3783, low 3781) with four
    swing lows BELOW the zone edge 3781.5: 3780.9 / 3780.4 /
    3780.0 (0.5 apart — one level re-priced) and 3778.0."""
    n = 50
    high = np.full(n, 3783.0)
    low = np.full(n, 3781.0)
    close = np.full(n, 3782.0)
    for pos, price in ((10, 3780.9), (20, 3780.4), (30, 3780.0),
                       (40, 3778.0)):
        low[pos] = price
    idx = pd.date_range("2026-12-07T00:00:00Z", periods=n, freq="5min")
    return pd.DataFrame(
        {"open": close - 0.1, "high": high, "low": low, "close": close,
         "volume": np.full(n, 100.0)}, index=idx)


def test_hierarchy_collapses_to_distinct_structural_levels():
    # ATR 2.0: legs within 2.0 of the last kept level are the same
    # level.  3780.9 kept; 3780.4 and 3780.0 dropped (0.5 / 0.9
    # away); 3778.0 kept (2.9 away).  The hierarchy is the setup's
    # real objectives, not a rung grid.
    objs = _target_hierarchy(_swing_frame(), -1, 3781.0, 3781.5,
                             atr=2.0, min_separation_atr=1.0)
    assert [o["price"] for o in objs] == [3780.9, 3778.0]
    assert [o["role"] for o in objs] == ["tp1", "tp2"]
    assert all(o["source"] == "m5_swing_low" for o in objs)


def test_hierarchy_no_collapse_when_atr_unknown():
    # atr=0.0: the collapse is off, every swing kept (old shape).
    objs = _target_hierarchy(_swing_frame(), -1, 3781.0, 3781.5)
    assert [o["price"] for o in objs] == \
        [3780.9, 3780.4, 3780.0, 3778.0]


def _fraction_runner(tmp_path, journal=None):
    runner = MT5Runner.__new__(MT5Runner)
    runner.cfg = MT5RunnerConfig()
    runner.journal = journal or TradeJournal(tmp_path / "j.jsonl")
    return runner


def _seed_journal(journal, *, playbook, wins, losses,
                  win_r=1.1, loss_r=1.0):
    for i in range(wins + losses):
        aid = f"{playbook}-{i}"
        journal.log_open(
            alert_id=aid, instrument="XAUUSD", mode="MT5",
            playbook=playbook, phase="live", direction=-1, score=60.0,
            source="mt5", ticket=1000 + i, entry=3783.4, stop=3786.0,
            volume=0.01, risk_money=0.50, factors=[],
            intended_entry=3783.4, slippage=0.0)
        r = win_r if i < wins else -loss_r
        # Producer-shaped close reason: sizing11 Kelly skips rows
        # whose verdict word contradicts r_net ("tp" over a loss),
        # so a loss must close as "sl" like the live journal.
        journal.log_close(
            alert_id=aid, ticket=1000 + i, exit_price=3780.0,
            reason="tp" if r > 0 else "sl",
            pnl_money=r * 0.5, r_net=r)


def test_dynamic_fraction_cold_starts_on_empty_journal(tmp_path):
    runner = _fraction_runner(tmp_path)
    fraction, ev = runner._dynamic_risk_fraction()
    assert fraction == pytest.approx(0.01)
    assert ev["source"] == "cold_start"


def test_dynamic_fraction_reads_hot_scalp_journal_only(tmp_path):
    journal = TradeJournal(tmp_path / "j.jsonl")
    # 20 STRONG qm_m5 trades must NOT move the hot_scalp fraction:
    # Kelly inputs come from the sleeve's own population.
    _seed_journal(journal, playbook="qm_m5", wins=18, losses=2,
                  win_r=2.0, loss_r=1.0)
    runner = _fraction_runner(tmp_path, journal)
    fraction, ev = runner._dynamic_risk_fraction()
    assert fraction == pytest.approx(0.01)
    assert ev["source"] == "cold_start"
    # 20 hot_scalp trades at p=0.5, b=1.1: quarter-Kelly 0.01136.
    _seed_journal(journal, playbook="hot_scalp", wins=10, losses=10,
                  win_r=1.1, loss_r=1.0)
    fraction, ev = runner._dynamic_risk_fraction()
    assert fraction == pytest.approx(0.01136, abs=1e-4)
    assert ev["source"] == "journal"
    assert ev["n"] == 20


def test_leverage_surfaces_on_account_state_and_paper(tmp_path):
    # The broker-reported leverage is a recorded fact now, not an
    # assumption carried in anyone's head: AccountState carries it,
    # and the paper executor reports its configured 1:2000.
    assert AccountState(balance=50.0, equity=50.0).leverage is None
    assert AccountState(balance=50.0, equity=50.0,
                        leverage=2000.0).leverage == 2000.0
    paper = ExnessPaperExecutor(balance=50.34)
    assert paper.leverage == pytest.approx(2000.0)
    assert paper.account_state().leverage == pytest.approx(2000.0)


def test_kelly_evidence_is_json_serializable():
    # The evidence dict is journaled in the run manifest: no
    # infinities (payoff undefined with no losses, full_kelly
    # undefined with no wins) — plain JSON, no Infinity tokens.
    import json

    for rows in (_rows(20, 0), _rows(0, 20), _rows(10, 10)):
        ev = kelly_fraction(rows, cap=0.02)
        text = json.dumps(ev)
        assert "Infinity" not in text
        assert json.loads(text)["fraction"] == pytest.approx(
            ev["fraction"])
