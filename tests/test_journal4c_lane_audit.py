"""Journal round4 slice C: learning/calibration/grading joins.

Degenerate fail-closed: a training label joins only the open
that actually preceded its close, bool/NaN is no identity,
duplicate candidate identities count once, a reconciliation
recorded before its judgment is lookahead and joins nothing,
measured priors must be shrinkage-possible at their stated
effective n, and grading dedupe must not evict the scenario
it just graded.
"""
import json
import math

from goldenswing.execution import book_grading as bg
from goldenswing.execution import judgment_calibration as jc
from goldenswing.execution import learning as ln
from goldenswing.execution.judgment_validation import build_pairs


def _open(aid, score, playbook="p"):
    return {"type": "open", "alert_id": aid, "playbook": playbook,
            "phase": "x", "mode": "paper", "direction": 1,
            "score": score, "features": {"score": score}}


def test_export_joins_only_the_preceding_open(tmp_path):
    records = [
        _open("a", 11, "p1"),
        {"type": "close", "alert_id": "a", "r_net": 1.0,
         "pnl_money": 10.0},
        # Id reused: second sample carries the SECOND open's
        # features, never the first trade's.
        _open("a", 22, "p2"),
        {"type": "close", "alert_id": "a", "r_net": -1.0,
         "pnl_money": -10.0},
        # Close before its open: the future open's features are
        # lookahead; with no joined open there is no sample.
        {"type": "close", "alert_id": "b", "r_net": 2.0,
         "pnl_money": 20.0},
        _open("b", 99, "future"),
        # Missing/NaN/bool r_net fabricates no label either.
        _open("c", 33),
        {"type": "close", "alert_id": "c", "pnl_money": 5.0},
        _open("d", 44),
        {"type": "close", "alert_id": "d", "r_net": True},
    ]
    out = tmp_path / "train.jsonl"
    assert ln.export_training_data(records, out) == 2
    rows = [json.loads(line) for line in out.read_text().splitlines()]
    assert [r["features"]["score"] for r in rows] == [11, 22]
    assert [r["label"] for r in rows] == [1, 0]


def test_bool_and_nonfinite_ids_are_no_identity():
    records = [
        {"type": "open", "alert_id": True, "playbook": "boolpb",
         "phase": "x", "mode": "m"},
        {"type": "close", "alert_id": True, "r_net": 1.0},
        {"type": "open", "alert_id": float("nan"),
         "playbook": "nanpb", "phase": "x", "mode": "m"},
        {"type": "close", "alert_id": float("nan"), "r_net": 1.0},
        {"type": "open", "alert_id": 0, "playbook": "zero",
         "phase": "x", "mode": "m"},
        {"type": "close", "alert_id": 0, "r_net": 1.0},
    ]
    book = ln.PerformanceBook(records)
    # Bool/NaN closes grade standalone (playbook unknown);
    # only the honest 0 identity joins its open.
    assert [r["playbook"] for r in book.rows] == [
        "unknown", "unknown", "zero"]


def test_aggregate_key_collision_and_label_types():
    records = []
    for aid, phase, playbook in (
            ("a", "x × y", "z"), ("b", "x", "y × z"),
            ("c", ["junk"], {"k": 1})):
        records.append({"type": "open", "alert_id": aid,
                        "phase": phase, "playbook": playbook,
                        "mode": "m"})
        records.append({"type": "close", "alert_id": aid,
                        "r_net": 1.0})
    agg = ln.PerformanceBook(records).aggregate()
    groups = agg["by_phase_playbook_mode"]
    # Forged separator labels never pool two cells into one,
    # and non-string labels read unknown, not their repr.
    assert len(groups) == 3
    assert all(g["trades"] == 1 for g in groups.values())


def test_index_readers_do_not_alias_index_state(tmp_path):
    journal = ln.TradeJournal(tmp_path / "j.jsonl")
    journal.append({"type": "open", "alert_id": "a",
                    "playbook": "p", "features": {"score": 1}})
    journal.append({"type": "close", "alert_id": "a",
                    "r_net": 1.0, "pnl_money": 5.0})
    journal.append({"type": "open", "alert_id": "b",
                    "playbook": "q", "features": {"score": 2}})
    assert journal.refresh_index()
    journal.index_closed_trades()[0]["r_net"] = -999.0
    journal.index_last_open()["playbook"] = "HACKED"
    journal.index_last_record()["playbook"] = "HACKED"
    journal.index_open_positions()[0]["features"]["score"] = -1
    journal.index_opens()["b"]["playbook"] = "HACKED"
    assert journal.index_closed_trades()[0]["r_net"] == 1.0
    assert journal.index_last_open()["playbook"] == "q"
    assert journal.index_last_record()["playbook"] == "q"
    assert journal.index_open_positions()[0]["features"] == {
        "score": 2}
    assert journal.index_opens()["b"]["playbook"] == "q"


def _shadow(ts="2026-01-01T00:00:00", playbook="p"):
    return {"type": "judgment_shadow", "ts": ts,
            "playbook": playbook,
            "judgment": {"decision": "take",
                         "market_state": {
                             "structure": "trend",
                             "regime_direction": "up"},
                         "scenarios": [
                             {"name": "continuation", "p": 0.42},
                             {"name": "reversal", "p": 0.38},
                             {"name": "chop", "p": 0.20}]},
            "situation_id": "s1"}


def _recon(ts="2026-01-01T00:00:00", playbook="p", r=1.0):
    return {"type": "judgment_reconciliation", "judged_ts": ts,
            "playbook": playbook, "horizon_h": 4,
            "realized_r": r, "move": 10.0 * (1 if r >= 0 else -1),
            "entry": 3000.0, "direction": 1}


def test_reconciliation_before_judgment_is_lookahead():
    # An outcome recorded BEFORE the judgment it grades cannot
    # have been produced by it: pending, never a classed pair,
    # in every join (validation, calibration pairs, fold).
    pairs = build_pairs([_recon(), _shadow()])
    assert pairs[0]["realized_r"] is None
    cal_pairs = jc.build_calibration_pairs([_recon(), _shadow()])
    assert cal_pairs[0]["outcome"] is None
    state = jc.new_state()
    jc.cycle(state, [_recon(), _shadow()])
    assert state["pairs"] == []
    # The honest order still joins everywhere.
    assert build_pairs([_shadow(), _recon()])[0]["realized_r"] == 1.0
    state = jc.new_state()
    jc.cycle(state, [_shadow(), _recon()])
    assert len(state["pairs"]) == 1


def _pair(i, **over):
    pair = {"ts": f"2026-01-01T{i // 60:02d}:{i % 60:02d}:00",
            "playbook": "p", "cell": "trend|with_bias",
            "structure": "trend", "rel_dir": "with_bias",
            "outcome": "continuation", "realized_r": 1.0,
            "situation_id": f"s{i}",
            "scenarios": {"continuation": 0.42, "reversal": 0.38,
                          "chop": 0.20}}
    pair.update(over)
    return pair


def test_calibrate_duplicate_identity_and_forged_cell():
    # Thirty copies of ONE candidate identity (forged distinct
    # situation ids) are one sample, not eff_n=30 evidence.
    dup = [_pair(0, situation_id=f"forged{i}") for i in range(30)]
    body = jc.calibrate(dup)
    assert body["universe"]["n_judged"] == 1
    assert body["cells"]["trend|with_bias"]["eff_n"] == 1.0
    # The cell is derived from structure/rel_dir, never
    # believed: a forged cell cannot pool into a victim cell.
    forged = _pair(1, cell="victim|with_bias", structure="other",
                   rel_dir="no_bias")
    body = jc.calibrate([forged])
    assert "victim|with_bias" not in body["cells"]
    # Unknown structure vocabulary pools into unknown|no_bias;
    # it never mints an arbitrary "other" cell (intel5c).
    assert "other|no_bias" not in body["cells"]
    assert "unknown|no_bias" in body["cells"]


def test_compare_duplicate_identity_cannot_manufacture_win():
    pairs = [_pair(i) for i in range(10)]
    # One holdout candidate copied 30x under forged episodes:
    # copies cannot push a thin holdout over the bar.
    pairs += [_pair(10_000, ts="2026-02-01T00:00:00",
                    situation_id=f"copy{i}") for i in range(30)]
    result = jc.compare_prior_sets(pairs)
    assert result["holdout_n"] == 4
    assert result["verdict"] == jc.VERDICT_INSUFFICIENT


def test_compare_holdout_episode_seen_in_eval_is_leakage():
    pairs = [_pair(i) for i in range(70)]
    # Holdout rows reusing eval episodes: their outcomes were
    # already in the calibration the measured side prices from.
    pairs += [_pair(100 + i, ts=f"2026-02-01T00:{i:02d}:00",
                    situation_id=f"s{i}") for i in range(30)]
    result = jc.compare_prior_sets(pairs)
    assert result["holdout_n"] == 0
    assert result["verdict"] == jc.VERDICT_INSUFFICIENT


def test_measured_priors_must_be_shrinkage_possible():
    extreme = {"continuation": 0.98, "reversal": 0.01,
               "chop": 0.01}
    for eff_n in (0.001, 1, 25):
        cal = {"cells": {"trend|with_bias": {
            "priors": extreme, "eff_n": eff_n, "n": 100}},
            "sub_cells": {}}
        provider = jc.PriorsProvider(
            calibration=cal,
            verdict={"verdict": "measured_wins"},
            mode="calibrated")
        # N0=100 shrinkage: eff_n<=25 cannot move priors to
        # 0.98; fractional eff_n is not an episode count.
        assert provider.for_cell(
            "trend", "with_bias")["source"] == "stated", eff_n
    # A genuinely large evidence base may serve extreme priors.
    cal = {"cells": {"trend|with_bias": {
        "priors": extreme, "eff_n": 100000, "n": 100000}},
        "sub_cells": {}}
    provider = jc.PriorsProvider(
        calibration=cal, verdict={"verdict": "measured_wins"},
        mode="calibrated")
    assert provider.for_cell(
        "trend", "with_bias")["source"] == "measured"
    # Real calibrate() output always serves (bound is exact).
    body = jc.calibrate([_pair(i) for i in range(5)])
    provider = jc.PriorsProvider(
        calibration=body, verdict={"verdict": "measured_wins"},
        mode="calibrated")
    assert provider.for_cell(
        "trend", "with_bias")["source"] == "measured"


def _scenario(sid="sc1", **over):
    scen = {"scenario_id": sid, "family": "f",
            "close_reason": "filled", "direction": 1,
            "formed_situation_id": "sit1",
            "clocks": {"formation_tf": "H1", "trigger_tf": "M5"},
            "geometry": {"entry": 100.0, "stop": 99.0,
                         "targets": [102.0]},
            "closed_ts": "2026-01-02T00:00:00"}
    scen.update(over)
    return scen


def _situation(sid="sit1", ts="2026-01-01T00:00:00"):
    return {"type": "situation", "kind": "situation_snapshot",
            "situation_id": sid, "ts": ts,
            "situation": {
                "per_tf": {"H1": {"bias": 1,
                                  "structure_phase": "up"}},
                "relationships": []}}


def test_book_grading_folded_cap_never_regrades_newest():
    state = bg.new_state()
    state["folded"] = [f"s{i:05d}" for i in range(8000)]
    scen = _scenario("a-first")
    bg.cycle(state=state, records=[_situation()],
             closed_scenarios=[scen])
    assert state["totals"]["graded"] == 1
    # The just-graded id survives the cap (FIFO, not sorted
    # eviction): re-feeding it grades nothing twice.
    assert "a-first" in state["folded"]
    bg.cycle(state=state, records=[], closed_scenarios=[scen])
    assert state["totals"]["graded"] == 1
    assert state["totals"]["closed_seen"] == 1


def test_book_grading_zero_ids_and_future_snapshot():
    state = bg.new_state()
    bg.cycle(
        state=state, records=[_situation(0)],
        closed_scenarios=[_scenario(0, formed_situation_id=0)])
    # 0 is an identity, not absence: graded and paired.
    assert state["totals"]["graded"] == 1
    assert state["totals"]["unpaired"] == 0
    # A snapshot timestamped after the scenario closed cannot
    # be the picture it was formed under: unpaired, no cell.
    state = bg.new_state()
    bg.cycle(
        state=state,
        records=[_situation(ts="2026-01-03T00:00:00")],
        closed_scenarios=[_scenario()])
    assert state["totals"]["graded"] == 1
    assert state["totals"]["unpaired"] == 1
    assert state["cells"] == {}


def test_book_grading_render_never_dresses_thin_as_measured():
    state = bg.new_state()
    state["last_snapshot"] = {
        "totals": {"graded": 1, "unpaired": 0,
                   "degenerate_excluded": 0},
        "families": {"f": {
            "graded": 1, "status": "measured",
            "survival_rate": 5.0,
            "outcomes": {"invalidated": 0, "filled": 1,
                         "expired": 0},
            "s1": {"take": {"graded": 0, "invalidated": 0},
                   "abstain": {"graded": 0, "invalidated": 0},
                   "none": 0}}},
        "cells": {}}
    lines = bg.render_lines(state)
    assert not any("survival 500%" in line for line in lines)
    assert any("not enough data" in line for line in lines)


def test_missing_r_never_fabricated_anywhere_in_scope():
    for bad in (None, math.nan, math.inf, True, "1.5"):
        assert ln.r_or_none(bad) is None
        assert jc.classify_outcome(bad) is None
    book = ln.PerformanceBook([
        {"type": "open", "alert_id": "a", "playbook": "p",
         "phase": "x", "mode": "m"},
        {"type": "close", "alert_id": "a"}])  # no r_net at all
    stats = book.aggregate()["overall"]
    assert stats["avg_r"] is None and stats["r_unknown"] == 1
    assert stats["total_r"] == 0.0  # sum of known (none), counted
