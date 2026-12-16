"""Book4 slice A degenerate fail-closed audit.

Junk types / NaN / inf / bool / string / huge / negative /
duplicate / aliasing / corrupt records across journal,
journal_audit, lifecycle_ledger, judgment_book,
book_evaluation and book_grading.  Every case here failed
against base 10482e2 (crash, coercion, aliasing corruption,
or a degenerate value reading as a real measurement).
"""
from __future__ import annotations

import hashlib
import json
import math

import pytest

from goldenswing.engine import journal as J
from goldenswing.execution import book_evaluation as BE
from goldenswing.execution import book_grading as BG
from goldenswing.execution import journal_audit as JA
from goldenswing.execution import judgment_book as JB
from goldenswing.execution import lifecycle_ledger as LL


def AUTH():
    return J.FencedAuthority(1, 1, "L", 1, b"s")


def _append(j, auth, data, key=None):
    return j.append(epoch=1, term=1, leader_id="L",
                    token_version=1, token=auth.token(),
                    data=data, idempotency_key=key)


# ------------------------------------------------------------ journal

def test_authority_rejects_negative_and_huge_fencing():
    with pytest.raises((TypeError, ValueError)):
        J.FencedAuthority(-1, 1, "L", 1, b"s")
    with pytest.raises((TypeError, ValueError)):
        J.FencedAuthority(2 ** 70, 1, "L", 1, b"s")
    with pytest.raises((TypeError, ValueError)):
        J.FencedAuthority(1, 1, "L", 2 ** 40, b"s")


def test_encode_frame_range_and_chain_shape():
    with pytest.raises((TypeError, ValueError)):
        J.encode_frame(2 ** 70, 1, 1, 1, b"x", b"\0" * 32)
    with pytest.raises((TypeError, ValueError)):
        J.encode_frame(1, 1, 1, 1, b"x", b"short")
    with pytest.raises((TypeError, ValueError)):
        J.encode_frame(1, 1, 1, 1, b"x", "short" * 8)
    with pytest.raises(J.CorruptionError):
        J.decode_frame("x" * 100, 0)


def test_payload_hash_rejects_non_dict_and_key_collisions():
    with pytest.raises(TypeError):
        J.payload_hash([1, 2])
    with pytest.raises(TypeError):
        J.payload_hash({1: "a"})
    with pytest.raises(TypeError):
        J.payload_hash({"a": {2: "b"}})


def test_journal_frames_and_data_are_not_aliased(tmp_path):
    auth = AUTH()
    j = J.DeterministicJournal(str(tmp_path / "j.bin"), auth)
    data = {"x": 1}
    _append(j, auth, data, key="k1")
    data["x"] = 999
    assert j.idempotency_lookup("k1")["payload"]["data"] == {"x": 1}
    frames = j.frames()
    frames[0]["seq"] = 999
    assert j.head == 1
    look = j.idempotency_lookup("k1")
    look["payload"]["data"]["x"] = 5
    assert j.idempotency_lookup("k1")["payload"]["data"] == {"x": 1}


def test_journal_duplicate_idempotency_key_in_file_fails_closed(tmp_path):
    path = str(tmp_path / "j2.bin")
    prev = b"\0" * 32
    blobs = []
    for i, val in enumerate([1, 2], 1):
        payload = json.dumps(
            {"data": {"v": val}, "idempotency_key": "dup",
             "payload_hash": J.payload_hash({"v": val})},
            sort_keys=True).encode()
        blob = J.encode_frame(i, 1, 1, 1, payload, prev)
        blobs.append(blob)
        prev = hashlib.sha256(
            prev + blob[:J._HEADER.size + len(payload) + 4]).digest()
    (tmp_path / "j2.bin").write_bytes(b"".join(blobs))
    with pytest.raises(J.CorruptionError):
        J.DeterministicJournal(path, AUTH())


def test_journal_append_missing_fields_and_junk_authority(tmp_path):
    with pytest.raises(TypeError):
        J.DeterministicJournal(str(tmp_path / "j.bin"), object())
    auth = AUTH()
    j = J.DeterministicJournal(str(tmp_path / "j.bin"), auth)
    with pytest.raises(TypeError):
        j.append_batch([{"data": {}}])
    assert j.head == 0


# ------------------------------------------------------------ journal_audit

def test_freshness_nat_is_unmeasurable_never_zero():
    pd = pytest.importorskip("pandas")
    ts = pd.Timestamp("2026-01-01", tz="UTC")
    assert JA.freshness_seconds(pd.NaT, ts, "M1") is None
    assert JA.freshness_seconds(ts, pd.NaT, "M1") is None
    assert JA.freshness_seconds(True, ts, "M1") is None
    assert JA.freshness_seconds(ts, ts, b"M1") is None


def test_detector_facts_junk_keys_and_nonfinite():
    sig = type("S", (), {})()
    sig.live_context = {1: "a", "b": 2, "x": float("nan"),
                        "y": float("inf"), "z": "s" * 10000,
                        "huge": 10 ** 40}
    facts = JA.detector_facts(sig)
    assert facts["b"] == 2
    assert facts["x"] is None and facts["y"] is None
    assert len(facts["z"]) <= 512
    assert facts["huge"] is None
    assert 1 not in facts


def test_trigger_block_junk_facts_and_source_spoof():
    block = JA.trigger_decision_block(
        route=["r"], source="live_close", reason_code={"x": 1},
        detector_facts="abc")
    assert block["detector_facts"] == {}
    assert block["route"] is None
    assert block["reason_code"] is None

    class Spoof:
        def __str__(self):
            return "live_close"
    assert JA.is_live_decision_source(Spoof()) is False
    assert JA.source_note(Spoof()) is None


# ------------------------------------------------------------ lifecycle

def test_ledger_corrupt_r_never_crashes_or_grades():
    for bad in (10 ** 400, "1.5", float("nan"), float("inf"),
                True, 1e308, [1]):
        led = LL.build_ledger([
            {"type": "open", "playbook": "p", "alert_id": "a"},
            {"type": "close", "alert_id": "a", "r_net": bad}],
            registered_names=("p",))
        assert led["totals"]["closed"] == 1
        assert led["totals"]["fully_graded"] == 0
        assert math.isfinite(led["totals"]["total_r"])


def test_ledger_duplicate_ticket_open_suppressed():
    led = LL.build_ledger([
        {"type": "open", "playbook": "p1", "alert_id": "a1",
         "ticket": 7},
        {"type": "open", "playbook": "p2", "alert_id": "a2",
         "ticket": 7},
        {"type": "trade", "trade_id": 7, "r_multiple": 1.0},
        {"type": "close", "alert_id": "a2", "r_net": 2.0}],
        registered_names=("p1", "p2"))
    assert led["totals"]["filled"] == 1
    assert led["totals"]["closed"] == 1


def test_ledger_identityless_trades_not_suppressed_as_duplicates():
    led = LL.build_ledger([
        {"type": "trade", "trade_id": None},
        {"type": "trade", "trade_id": None},
        {"type": "trade", "trade_id": True}],
        registered_names=("p",))
    assert led["unattributed_closes"]["count"] == 3
    assert led["close_duplicates_suppressed"] == 0


def test_ledger_junk_inputs_and_aliasing():
    assert LL.build_ledger(5)["totals"]["evaluated"] == 0
    assert LL.build_ledger([], registered_names=5)["by_route"]
    assert LL.build_ledger(
        [], registered_names=([1], "p", "p", ""))["by_route"]
    fold = LL.LedgerFold(("p",))
    rec = {"type": "open", "playbook": "p", "alert_id": "a",
           "ticket": 1}
    fold.add_record(rec)
    rec["playbook"] = "evil"
    fold.add_record({"type": "close", "alert_id": "a",
                     "r_net": 1.0})
    rows = fold.result()["by_route"]
    assert rows["p"]["closed"] == 1
    assert "evil" not in rows


def test_ledger_corrupt_evaluation_decision():
    led = LL.build_ledger([
        {"type": "evaluation", "playbook": "p",
         "outcome": "candidate_emitted",
         "evaluation_source": "replay",
         "decision": [1]},
        {"type": "evaluation", "playbook": "p",
         "outcome": "candidate_emitted",
         "decision": {"result": "refused",
                      "reason_code": ["x"]}}],
        registered_names=("p",))
    assert led["totals"]["candidate"] == 2
    assert led["reconciles"]


def test_ledger_render_junk():
    assert LL.render_lines({})
    assert LL.render_lines({"totals": {"evaluated": "x"}})
    assert LL.render_lines("junk")


# ------------------------------------------------------------ judgment_book

def test_judgment_inputs_block_sanitized():
    sc = {"scenario_id": "a", "family": {"x": 1},
          "version": [1], "direction": float("nan"),
          "state": "triggered",
          "standing": {"p": float("inf"), "state": "weakened",
                       "peak_p": "junk"},
          "s1": {"decision": "take", "expected_r": 1.0,
                 "confidence": 0.9, "reason": {"bad": 1}}}
    rec = JB.judge_lone_triggered(sc, ts=object(),
                                  situation_id=["x"], cfg=None)
    json.dumps(rec, allow_nan=False)  # journalable, finite
    assert rec["inputs"]["a"]["family"] is None
    assert rec["inputs"]["a"]["direction"] is None
    assert rec["ts"] is None


def test_judgment_coverage_junk_config():
    assert JB.configuration_covered(
        {"kind": "tf", "tf": "H1", "bias": True},
        [{"clocks": {"formation_tf": "H1"}, "direction": 1}]) \
        is False
    assert JB.configuration_covered(
        {"kind": "junk"}, []) is False
    configs = JB.configurations_of({"relationships": [
        {"htf": "H1", "ltf": "H1", "kind": " competing ",
         "source": "engine"}]})
    assert configs == []


def test_judgment_evaluate_book_generator_live():
    class Book:
        def __init__(self):
            self.relationships = {}

        def live(self):
            # direction stated: a directionless lone scenario
            # abstains by design (judge5b); this pin is the
            # generator live() shape, not a directionless take.
            return (x for x in [{
                "scenario_id": "a", "state": "triggered",
                "direction": 1,
                "s1": {"decision": "take", "expected_r": 1.0,
                       "confidence": 0.9}}])
    _records, extras = JB.evaluate_book(Book(), ts="t")
    assert extras["judgment"]["lone_taken"] == 1


# ------------------------------------------------------------ book_evaluation

def test_pooled_slot_junk_counts():
    slot = BE._pooled_slot({
        "r": {"evaluated": float("nan"), "take_r": "abc",
              "take_hits": "2", "pending_outcomes": 3},
        "s": {"evaluated": -5, "take_r": [1.0, "2", True,
                                         float("inf")],
              "take_hits": -1, "pending_outcomes": 2}})
    assert slot["evaluated"] == 0
    assert slot["take_r"] == [1.0]
    assert slot["take_hits"] == 0
    assert slot["pending_outcomes"] == 5
    assert BE._pooled_slot("junk")["evaluated"] == 0
    assert BE._pooled_read(None, family="x")["evaluated"] == 0


def test_book_evaluation_junk_surfaces():
    assert BE._verdict_counts({"a": {"verdict": ["x"]},
                               "b": [1]})
    table = BE.comparison(family_states=[1], governing_state=None)
    assert table["groups"]
    assert BE.evaluate_records([1, {"type": "x"}, None])["groups"]
    assert BE.evaluate_records(None)["groups"]
    assert BE.render_lines({"last_comparison": {
        "groups": [{"label": "g",
                    "pooled": {"evaluated": "x"}}]},
        "damaged_cycles": "x"})
    assert BE.render_lines("junk")


def test_book_evaluation_cycle_junk_state_values():
    state = BE.new_state()
    state["damaged_cycles"] = "junk"
    state["cycles"] = float("nan")
    state["family_range"] = "junk"
    rec = BE.cycle(state=state, records=[], damaged_lines=True)
    assert rec is None
    assert state["damaged_cycles"] == 1
    rec = BE.cycle(state=state, records=[])
    assert rec is not None
    assert state["cycles"] == 1
    # Returned record must not alias standing state.
    rec["groups"][0]["label"] = "mutated"
    assert state["last_journaled_comparison"]["groups"][0][
        "label"] != "mutated"


# ------------------------------------------------------------ book_grading

def _scenario(sid="s1", **kw):
    base = {"scenario_id": sid, "family": "f",
            "close_reason": "filled",
            "geometry": {"entry": 100, "stop": 99,
                         "targets": [101]}}
    base.update(kw)
    return base


def test_grading_count_and_geometry_exact():
    assert BG._count("5") == 0
    assert BG._count(2.9) == 0
    assert BG._count(-3) == 0
    assert BG._is_degenerate({"geometry": {
        "entry": "100", "stop": "99", "targets": ["101"]}})
    assert BG._cell_of(
        {"clocks": {"formation_tf": ["H1"]}, "direction": 1},
        {"per_tf": {"H1": {"bias": 1,
                           "structure_phase": "x"}},
         "relationships": []}) is None


def test_grading_cycle_junk_state():
    state = BG.new_state()
    state["totals"]["closed_seen"] = "junk"
    state["folded"] = [{"x": 1}, "keep", 7, True]
    state["cycles"] = "junk"
    rec = BG.cycle(state=state, records=[],
                   closed_scenarios=[_scenario()])
    assert rec is not None
    assert state["totals"]["graded"] == 1
    assert state["cycles"] == 1
    # Damaged flag fails closed however it is spelled.
    state2 = BG.new_state()
    assert BG.cycle(state=state2, records=[],
                    closed_scenarios=[_scenario()],
                    damaged_lines=True) is None
    assert state2["totals"]["graded"] == 0
    assert state2["damaged_cycles"] == 1


def test_grading_duplicate_situation_first_wins_and_alias():
    state = BG.new_state()
    rows = [
        {"type": "situation", "kind": "situation_snapshot",
         "situation_id": "s",
         "situation": {"per_tf": {"H1": {
             "bias": 1, "structure_phase": "a"}},
             "relationships": []}},
        {"type": "situation", "kind": "situation_snapshot",
         "situation_id": "s",
         "situation": {"per_tf": {"H1": {
             "bias": -1, "structure_phase": "b"}},
             "relationships": []}}]
    BG._fold_situations(state, rows)
    assert state["situations"]["s"]["per_tf"]["H1"]["bias"] == 1
    rec = BG.cycle(state=state, records=[],
                   closed_scenarios=[_scenario()])
    rec["families"]["f"]["graded"] = 999
    assert state["last_journaled"]["families"]["f"][
        "graded"] != 999
    assert BG.cycle(state=state, records=[],
                    closed_scenarios=[]) is None


def test_grading_snapshot_and_render_junk():
    snap = BG.snapshot({"families": {"f": {
        "graded": 30,
        "outcomes": {"invalidated": 99, "bogus": "x"},
        "s1": {"take": [1], "none": "x"}}},
        "cells": {}, "totals": {"graded": "5"}})
    row = snap["families"]["f"]
    assert row["invalidated"] <= row["graded"]
    assert row["status"] == "insufficient_data"  # inconsistent
    assert snap["totals"]["graded"] == 0
    assert BG.render_lines({"last_snapshot": {
        "totals": {}, "families": {"f": {
            "status": "measured", "survival_rate": "x",
            "graded": 30, "outcomes": {},
            "s1": {"take": [1]}}}, "cells": {}}})
    assert BG.render_lines("junk")
    assert BG.snapshot("junk")["families"] == {}
