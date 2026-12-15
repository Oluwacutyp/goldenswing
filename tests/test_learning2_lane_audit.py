"""Learning/grading degenerate paths: corrupt is absent, never
a fabricated grade (NaN median read verdict ready on base)."""
import math

from goldenswing.execution import book_grading as bg
from goldenswing.execution import evaluation as ev
from goldenswing.execution import judgment_calibration as jc
from goldenswing.execution import judgment_validation as jv
from goldenswing.execution import learning as ln

SNAP = {"per_tf": {"H1": {"bias": 1, "structure_phase": "up"}}}


def test_cell_exact_direction_and_bias():
    base = {"clocks": {"formation_tf": "H1", "trigger_tf": "M5"}}
    assert ":neutral:" in bg._cell_of({**base, "direction": "x"}, SNAP)
    assert ":neutral:" in bg._cell_of({**base, "direction": 1.9}, SNAP)
    assert ":with:" in bg._cell_of({**base, "direction": 1}, SNAP)
    junk_bias = {"per_tf": {"H1": {"bias": "x",
                                   "structure_phase": "up"}}}
    assert ":unknown:" in bg._cell_of({**base, "direction": 1},
                                      junk_bias)
    bias5 = {"per_tf": {"H1": {"bias": 5, "structure_phase": "up"}}}
    assert ":unknown:" in bg._cell_of({**base, "direction": 1}, bias5)


def test_degenerate_geometry_corrupt():
    for geo in ({"entry": math.inf, "stop": 1, "targets": [2]},
                {"entry": math.nan, "stop": 1, "targets": [2]},
                {"entry": -5, "stop": -6, "targets": [-4]},
                {"entry": 5, "stop": 4, "targets": "123"},
                {"entry": 5, "stop": 4, "targets": ["x"]},
                {"entry": True, "stop": 4, "targets": [6]}):
        assert bg._is_degenerate({"geometry": geo})
    assert not bg._is_degenerate(
        {"geometry": {"entry": 5, "stop": 4, "targets": [6]}})


def test_book_grading_total_on_junk():
    bg._fold_situations(bg.new_state(), ["x", {
        "type": "situation", "kind": "situation_snapshot",
        "situation_id": "a", "situation": "junk"}])
    # Junk damaged_lines ("false" string) is a damaged window:
    # counted, nothing folded, no journal record.
    damaged_state = bg.new_state()
    assert bg.cycle(state=damaged_state, records=[],
                    closed_scenarios=["x"],
                    damaged_lines="false") is None
    assert damaged_state["damaged_cycles"] == 1
    rec = bg.cycle(state=bg.new_state(), records=[],
                   closed_scenarios=["x"], damaged_lines=0)
    assert rec["totals"]["graded"] == 0
    assert bg.snapshot({"families": {"f": "junk"},
                        "cells": {"c": None},
                        "totals": "x"})["families"]["f"]["graded"] == 0
    row = bg._row({"graded": 25, "outcomes": {"invalidated": 30}})
    # Inconsistent distribution (30 invalidated > 25 graded)
    # is corrupt state: survival absent, never dressed measured.
    assert row["survival_rate"] is None
    assert row["status"] == "insufficient_data"
    assert bg._row({"graded": -5, "outcomes": {}})["graded"] == 0


def test_evaluation_nan_median_never_ready():
    verdict, _ = ev.verdict_for({
        "evaluated": 50, "take_r": [math.nan] * 25, "take_hits": 20,
        "abstain_r": [-1.0] * 25, "abstain_hits": 0})
    assert verdict == ev.VERDICT_INSUFFICIENT
    arm = ev._arm([1.0] * 25, 30)
    assert arm["hit_rate"] == 1.0 and arm["hits"] == 25
    assert ev._arm([math.inf] * 25, 10)["paired"] == 0
    assert ev._arm(["x"] * 25, "x")["median_r"] is None


def test_evaluation_total_on_junk():
    ev.snapshot({"pending": ["x"], "routes": {}})
    ev.accumulate(ev.new_state(), ["x", {
        "type": "judgment", "playbook": ev.RANGE_PLAYBOOKS[0],
        "judgment": "junk"}])
    assert ev._stamped_judgment({
        "type": "judgment", "playbook": ev.RANGE_PLAYBOOKS[0],
        "judgment": "junk"}) is None


def test_learning_bool_is_not_money():
    assert ln._to_float(True) == 0.0
    assert ln.pnl_or_none(True) is None
    book = ln.PerformanceBook([
        {"type": "open", "alert_id": "a", "direction": "x",
         "score": math.nan},
        {"type": "close", "alert_id": "a", "r_net": True,
         "pnl_money": True}])
    row = book.rows[0]
    assert row["direction"] == 0 and row["score"] == 0.0
    assert row["r_net"] is None and row["pnl_money"] is None


def test_calibration_validation_total():
    assert jc.classify_outcome(True) is None
    assert jc.rel_direction("up", 1.9) == "no_bias"
    jc.calibrate(["x", {"structure": "s"}])
    jc.build_calibration_pairs(["x"])
    jc.cycle(state=jc.new_state(), records=["x"],
             damaged_lines="false")
    assert jv.build_pairs(["x"]) == []
    assert jv.build_pairs([], horizon_h=math.nan) == []
    assert jv.build_pairs([], horizon_h=-4) == []
    jv.validate(["x"])
    pairs = jv.build_pairs([
        {"type": "judgment", "ts": "t", "playbook": "p",
         "judgment": {"decision": "take"}},
        {"type": "judgment_reconciliation", "judged_ts": "t",
         "playbook": "p", "horizon_h": 4,
         "realized_r": math.inf, "hit": "false"}])
    assert pairs[0]["realized_r"] is None
    # Corrupt outcome (inf R, string hit) is UNKNOWN, not a
    # recorded miss: hit is derived from realized_r only
    # (intel4), so an excluded R states no hit at all.
    assert pairs[0]["hit"] is None
