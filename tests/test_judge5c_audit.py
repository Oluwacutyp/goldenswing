"""Judge round5 slice C: thesis/calibration degenerate audit.

Forged/degenerate inputs must fail closed: negated text never
funds a scenario, respelled identities never manufacture
evidence, offset timestamps never leak the holdout, and a
contradictory calibration/verdict/report/restore never
self-certifies.  Honest flows keep working (composed
rehearsal at the end).
"""
from __future__ import annotations

import copy

import pytest

from goldenswing.execution import judgment_audit as ja
from goldenswing.execution import judgment_calibration as jc
from goldenswing.execution import judgment_thesis as jt
from goldenswing.execution import judgment_validation as jv

FLAT = {"regime": "flat/unclear/normal/transition/asia",
        "posture": "", "adr_pct": 30.0, "adr_state": "open",
        "smt": None}
UP = {"regime": "up/clean_trend/normal/distribution/ny",
      "posture": "trend", "adr_pct": 40.0, "adr_state": "open",
      "smt": None}


def _probs(a):
    return {s["name"]: s["p"] for s in a["scenarios"]}


# ---------------------------------------------------------- thesis text
@pytest.mark.parametrize("smt", [
    "divergence not present",
    "confirmation not present",
    "divergence fails to appear",
    "confirmation failed to appear",
    "no sign at all of any divergence",
    "divergence is in no way present",
    "divergence no longer present",
])
def test_negated_smt_never_funds(smt):
    a = jt.assess_market(context={**FLAT, "smt": smt}, flow={})
    assert _probs(a) == jt.PRIORS
    assert a["evidence_quality"] == 0.0


@pytest.mark.parametrize("posture", [
    "defensive not adopted", "risk-off not present",
    "defensive stance failed",
])
def test_negated_posture_never_funds(posture):
    a = jt.assess_market(context={**FLAT, "posture": posture},
                         flow={})
    assert _probs(a)["range"] == jt.PRIORS["range"]
    assert a["evidence_quality"] == 0.0


def test_negated_first_needle_does_not_block_honest_second():
    a = jt.assess_market(
        context={**FLAT,
                 "smt": "no divergence at all; "
                        "confirmation is strong"}, flow={})
    assert _probs(a)["continuation"] > jt.PRIORS["continuation"]


def test_balanced_flow_is_not_evidence():
    a = jt.assess_market(
        context=FLAT,
        flow={"evaluated_long": 50, "evaluated_short": 50,
              "qualified_long": 1, "qualified_short": 1})
    assert _probs(a) == jt.PRIORS
    assert a["evidence_quality"] == 0.0


def test_thesis_config_degenerate_gates_refused():
    for kw in ({"weaken_drop": 0.0}, {"min_margin": 0.0},
               {"weaken_drop": 0.03, "recover_band": 0.10},
               {"weaken_drop": 0.10, "recover_band": 0.10}):
        with pytest.raises(ValueError):
            jt.ThesisConfig(**kw)


def test_build_plan_invalidation_is_canonical():
    plan = jt.build_plan(
        assessment={"winner": "bullish", "direction": 1,
                    "invalidation": [{"text": "never"}] * 100},
        candidate=None)
    assert plan["invalidation"] == [
        c["text"] for c in jt._invalidation_for("bullish", 1)]


def test_unsorted_or_overconfident_assessment_refused():
    a = jt.assess_market(context=UP, flow={})
    b = copy.deepcopy(a)
    b["scenarios"] = list(reversed(b["scenarios"]))
    assert not jt._valid_assessment(b)
    keeper = jt.ThesisKeeper()
    assert keeper.update(b, ts=1000.0) == []
    assert keeper.active is None
    c = copy.deepcopy(a)
    c["analytical_confidence"] = 1.0
    c["evidence_quality"] = 1.0
    assert not jt._valid_assessment(c)


def test_child_cannot_predate_thesis():
    keeper = jt.ThesisKeeper()
    keeper.update(jt.assess_market(context=UP, flow={}),
                  ts=2000.0)
    cand = {"direction": 1, "entry": 4000.0, "stop": 3990.0,
            "targets": [4020.0]}
    assert keeper.adopt_child(cand, "pb", 500.0) is None
    assert keeper.active["children"] == []
    assert keeper.adopt_child(cand, "pb", 2100.0) is not None
    # A refresh cannot backdate the registration either.
    assert keeper.adopt_child(cand, "pb", 2050.0) is None
    assert keeper.active["children"][0]["registered_ts"] == 2100.0


def test_new_thesis_cannot_predate_previous_close():
    keeper = jt.ThesisKeeper()
    keeper.update(jt.assess_market(context=UP, flow={}),
                  ts=5000.0)
    snap = keeper.snapshot()
    # Mirror _close exactly: a closed thesis always carries
    # its close_reason and the matching orphan_close record
    # (judge9 restore refuses a reason-less close as forged).
    reason = "invalidation observed: regime direction turns down"
    snap["history"] = [dict(snap["active"], status="invalidated",
                            closed_ts=6000.0,
                            close_reason=reason)]
    snap["orphan_close"] = {
        "thesis_id": snap["active"]["id"],
        "status": "invalidated", "reason": reason, "ts": 6000.0}
    snap["active"] = None
    restored = jt.ThesisKeeper()
    restored.restore(snap)
    assert restored.update(
        jt.assess_market(context=UP, flow={}), ts=1000.0) == []
    assert restored.active is None


def _keeper_with_child():
    keeper = jt.ThesisKeeper()
    keeper.update(jt.assess_market(context=UP, flow={}),
                  ts=1000.0)
    keeper.adopt_child(
        {"direction": 1, "entry": 4000.0, "stop": 3990.0,
         "targets": [4020.0]}, "pb", 1100.0)
    return keeper


@pytest.mark.parametrize("mutate", [
    lambda s: s["active"].update(closed_ts=9999.0),
    lambda s: s["active"]["children"][0].update(
        registered_ts=1.0),
    lambda s: s["active"]["children"][0].update(
        thesis_version="junk"),
    lambda s: s["active"]["children"][0].update(
        thesis_version=99),
    lambda s: s.update(pending_supersedes="thesis-999"),
    lambda s: s["active"].update(supersedes="thesis-999"),
    lambda s: s["active"].update(supersedes=s["active"]["id"]),
    lambda s: s["active"].update(revisions=[
        {"version": 99, "ts": 10.0, "kind": "weakened"}]),
    lambda s: s["active"].update(
        standing={"scenarios": {
            "bullish": 0.1, "bearish": 0.5, "range": 0.2,
            "reversal": 0.1, "continuation": 0.1},
            "winner": "bullish", "margin": 0.9,
            "regime": "up/trend"},
        standing_p=0.1, peak_p=0.5),
])
def test_restore_contradictions_refused(mutate):
    snap = _keeper_with_child().snapshot()
    mutate(snap)
    with pytest.raises(jt.ThesisStateError):
        jt.ThesisKeeper().restore(snap)


def test_restore_orphan_contradictions_refused():
    keeper = _keeper_with_child()
    down = jt.assess_market(
        context={"regime": "down/reversal/normal/transition/asia",
                 "posture": "", "adr_pct": 30.0,
                 "adr_state": "open"}, flow={})
    keeper.update(down, ts=1200.0)
    snap = keeper.snapshot()
    assert snap["last_orphans"]
    forged = copy.deepcopy(snap)
    forged["last_orphans"] = forged["last_orphans"] * 3
    forged["orphan_close"]["status"] = "expired"
    forged["orphan_close"]["ts"] = 99999.0
    forged["last_orphans"][0]["registered_ts"] = 50000.0
    with pytest.raises(jt.ThesisStateError):
        jt.ThesisKeeper().restore(forged)
    # The honest snapshot still restores.
    jt.ThesisKeeper().restore(copy.deepcopy(snap))


# ---------------------------------------------------------- validation
def _rec(ts, pb, r=1.0):
    return [
        {"type": "judgment", "ts": ts, "playbook": pb,
         "judgment": {"decision": "take", "expected_r": 1.0,
                      "confidence": 0.8},
         "gate_order_result": "filled"},
        {"type": "judgment_reconciliation", "judged_ts": ts,
         "playbook": pb, "horizon_h": 4, "realized_r": r,
         "move": 10.0 * (1 if r >= 0 else -1), "entry": 4000.0,
         "direction": 1}]


def test_gate_hard_code_respelling_still_hard():
    for code in (8, 8.0, "8"):
        assert jv.gate_class(
            {"gate_order_result": "filled",
             "gate_reason_code": code}) == "refused_hard"


def test_respelled_duplicate_candidate_counts_once():
    records = (_rec("2026-01-01T00:00:00Z", "pb")
               + _rec("2026-01-01 00:00:00", "pb\u200b")
               + _rec("2026-01-01T01:00:00+01:00", "PB"))
    pairs = jv.build_pairs(records)
    done = [p for p in pairs if p["realized_r"] is not None]
    assert len(done) == 1
    assert jv._segment_stats(pairs)["with_outcome"] == 1


def test_long_playbook_truncation_never_collides():
    pb1, pb2 = "p" * 256 + "A", "p" * 256 + "B"
    records = (_rec("2026-01-01T00:00:00Z", pb1, 1.0)
               + _rec("2026-01-01T00:00:00Z", pb2, -1.0))
    pairs = jv.build_pairs(records)
    assert sorted(p["realized_r"] for p in pairs) == [-1.0, 1.0]
    assert pairs[0]["playbook"] != pairs[1]["playbook"]


def test_render_forged_ready_refused():
    res = jv.validate([])
    res["verdict"] = "ready_for_owner_decision"
    res["bars"] = {k: "met" for k in res["bars"]}
    out = jv.render_markdown(res)
    assert "insufficient" in out.lower()
    assert "beat the gate" not in out


# ---------------------------------------------------------- calibration
def _pair(ts, pb, sit, **over):
    pair = {"ts": ts, "playbook": pb, "structure": "trend",
            "rel_dir": "with_bias", "outcome": "continuation",
            "realized_r": 1.0, "situation_id": sit,
            "judgment_decision": "take", "gate": "executed",
            "intended_tf": None, "volatility": None,
            "scenarios": {"continuation": 0.42,
                          "reversal": 0.38, "chop": 0.20}}
    pair.update(over)
    return pair


def test_episode_identity_variants():
    key = jc.episode_key
    assert key({"situation_id": "sit_1"}) == \
        key({"situation_id": 1})
    assert key({"situation_id": "situation_1"}) == \
        key({"situation_id": "1"})
    assert key({"situation_id": "-1"}) == \
        key({"situation_id": -1})
    assert key({"situation_id": "-1"}) != \
        key({"situation_id": 1})
    assert key({"situation_id": 1.0}) == \
        key({"situation_id": 1})


def test_calibrate_identity_instant_and_punctuation():
    # Same instant, respelled: one candidate.
    pairs = [_pair("2026-01-01T01:00:00+01:00", "pb", 1),
             _pair("2026-01-01T00:00:00Z", "pb", 2)]
    assert jc.calibrate(pairs)["universe"]["n_judged"] == 1
    # Distinct fractional seconds: two candidates.
    pairs = [_pair("2026-01-01T00:00:00.100Z", "pb", 1),
             _pair("2026-01-01T00:00:00.900Z", "pb", 2)]
    assert jc.calibrate(pairs)["universe"]["n_judged"] == 2
    # Punctuation-distinct playbooks are distinct families.
    pairs = [_pair("2026-01-01T00:00:00Z", "a-b", 1),
             _pair("2026-01-01T01:00:00Z", "ab", 2)]
    subs = jc.calibrate(pairs)["sub_cells"]
    assert "trend|with_bias@family=a-b" in subs
    assert "trend|with_bias@family=ab" in subs


def test_calibrate_junk_timestamp_classifies_nothing():
    pairs = [_pair("junk", f"pb{i}", i) for i in range(5)]
    body = jc.calibrate(pairs)
    assert body["cells"] == {}
    assert body["universe"]["n_classed"] == 0


def test_compare_holdout_chronology_is_instant_not_string():
    # String order puts the +14:00 rows last (the "holdout");
    # their instants are BEFORE every eval row, so an honest
    # chronological split cannot score them as holdout.
    pairs = [_pair(f"2026-01-02T00:{i:02d}:00Z", f"pb{i}", i)
             for i in range(60)]
    pairs += [_pair(f"2026-01-02T01:{i:02d}:00Z", f"pc{i}",
                    100 + i) for i in range(10)]
    pairs += [_pair(f"2026-01-02T00:{i:02d}:00+14:00",
                    f"ph{i}", 200 + i, outcome="reversal",
                    realized_r=-1.0) for i in range(30)]
    result = jc.compare_prior_sets(pairs)
    # Instant order: 30 early reversal rows, then 70 later
    # continuation rows; eval = 30 + 40, holdout = the last
    # 30 continuation rows, and the measured side (priced
    # only on instants at/before the boundary) wins there.
    # String order instead calibrates on continuation alone
    # and scores the early reversals as "holdout" -- a
    # lookahead join that flips the verdict.
    assert result["eval_pairs"] == 70
    assert result["holdout_n"] == 30
    assert result["verdict"] == "measured_wins"


def test_provider_contradictory_body_never_serves_measured():
    cal = {"cells": {"trend|with_bias": {
                "n": 1000, "eff_n": 1000, "episodes": 1000,
                "measured": {"continuation": 1.0,
                             "reversal": 0.0, "chop": 0.0},
                "priors": {"continuation": 1042 / 1100,
                           "reversal": 38 / 1100,
                           "chop": 20 / 1100}}},
           "universe": {"n_classed": 0},
           "stated_priors": {"continuation": 0.9,
                             "reversal": 0.05, "chop": 0.05},
           "window": {"n0": 1}}
    verdict = {"verdict": "measured_wins", "holdout_n": 0,
               "stated": {"n": 0, "log_loss": 0.1},
               "measured": {"n": 0, "log_loss": 9.0}}
    provider = jc.PriorsProvider(calibration=cal,
                                 verdict=verdict,
                                 mode="calibrated")
    assert provider.in_force == "stated"
    assert provider.for_cell(
        "trend", "with_bias")["source"] == "stated"


def test_compact_pair_contradictions_refused():
    pair = {"ts": "2026-01-01T00:00:00Z", "playbook": "pb",
            "intended_tf": None, "direction": 1,
            "structure": "trend", "regime_direction": "up",
            "volatility": None, "rel_dir": "with_bias",
            "cell": "trend|with_bias",
            "judgment_decision": "take", "expected_r": 1.0,
            "confidence": 0.8, "gate": "executed",
            "realized_r": 1.0, "r_excluded": None, "hit": True,
            "outcome": "continuation", "mode": "shadow",
            "authority": None, "shadow_only": False,
            "situation_id": 1, "scenarios": {}}
    assert not jc._valid_compact_pair(pair)
    pair["shadow_only"] = True
    pair["situation_id"] = "y" * 10000
    assert not jc._valid_compact_pair(pair)
    pair["situation_id"] = 1
    pair["mode"] = "m" * 10000
    assert not jc._valid_compact_pair(pair)


def test_cycle_carried_shadow_identity_mismatch_dropped():
    state = jc.new_state()
    shadow = {"type": "judgment",
              "ts": "2026-01-01T00:00:00Z", "playbook": "realpb",
              "situation_id": 1,
              "judgment": {
                  "decision": "take", "expected_r": 1.0,
                  "confidence": 0.8,
                  "market_state": {"structure": "trend",
                                   "regime_direction": "up"},
                  "scenarios": [
                      {"name": "continuation", "p": 0.42},
                      {"name": "reversal", "p": 0.38},
                      {"name": "chop", "p": 0.20}]}}
    state["shadows"] = {
        jc._fold_key("2026-01-02T00:00:00Z", "otherpb"): shadow}
    recon = {"type": "judgment_reconciliation",
             "judged_ts": "2026-01-02T00:00:00Z",
             "playbook": "otherpb", "horizon_h": 4,
             "realized_r": 1.0, "move": 10.0, "entry": 4000.0,
             "direction": 1}
    jc.cycle(state, [recon])
    assert state["pairs"] == []


def test_calibration_join_respelled_identity():
    records = []
    for ts, pb in (("2026-01-01T00:00:00Z", "pb"),
                   ("2026-01-01 00:00:00", "pb\u200b")):
        records += [
            {"type": "judgment", "ts": ts, "playbook": pb,
             "situation_id": 1,
             "judgment": {
                 "decision": "take",
                 "market_state": {"structure": "trend",
                                  "regime_direction": "up"},
                 "scenarios": [
                     {"name": "continuation", "p": 0.42},
                     {"name": "reversal", "p": 0.38},
                     {"name": "chop", "p": 0.20}]}},
            {"type": "judgment_reconciliation",
             "judged_ts": ts, "playbook": pb, "horizon_h": 4,
             "realized_r": 1.0, "move": 10.0, "entry": 4000.0,
             "direction": 1}]
    pairs = jc.build_calibration_pairs(records)
    body = jc.calibrate(pairs)
    assert body["universe"]["n_judged"] == 1
    assert body["cells"]["trend|with_bias"]["eff_n"] == 1.0


# ---------------------------------------------------------- audit
def test_audit_absurd_prices_and_tiny_move_sign():
    assert ja.degenerate_stop(1e308, 5e307) is not None
    out = ja.forward_outcome(1, 4000.0, 4000.0 + 1e-9, 10.0)
    assert out["hit"] is True
    assert out["move"] > 0
    assert ja.forward_outcome(1, 1e308, 1.5e308, 10.0)["hit"] \
        is None
    assert ja.missed_opportunity(
        bar_open=1e308, bar_close=1.5e308, atr=1.0,
        evaluated=False) is None


# ---------------------------------------------------------- rehearsal
def test_composed_honest_flow_and_forged_variant_refused():
    # Honest thesis: directional read creates, child adopts.
    keeper = jt.ThesisKeeper()
    events = keeper.update(
        jt.assess_market(context=UP, flow={}), ts=1000.0)
    assert events[0]["event"] == "thesis_created"
    assert keeper.adopt_child(
        {"direction": 1, "entry": 4000.0, "stop": 3990.0,
         "targets": [4020.0]}, "pb", 1100.0) is not None
    # Forged variant: negated SMT/posture text funds nothing,
    # so no thesis is manufactured from it.
    forged = jt.assess_market(
        context={**FLAT, "smt": "divergence not present",
                 "posture": "defensive not adopted"}, flow={})
    assert _probs(forged) == jt.PRIORS
    assert jt.ThesisKeeper().update(forged, ts=1000.0) == []

    # Honest calibration: continuation-heavy journal earns a
    # measured win on the chronological holdout and serves.
    records = []
    for i in range(100):
        ts = f"2026-01-{(i // 24) + 1:02d}T{i % 24:02d}:00:00Z"
        records += [
            {"type": "judgment", "ts": ts, "playbook": f"pb{i}",
             "situation_id": i,
             "judgment": {
                 "decision": "take",
                 "market_state": {"structure": "trend",
                                  "regime_direction": "up"},
                 "scenarios": [
                     {"name": "continuation", "p": 0.42},
                     {"name": "reversal", "p": 0.38},
                     {"name": "chop", "p": 0.20}]}},
            {"type": "judgment_reconciliation",
             "judged_ts": ts, "playbook": f"pb{i}",
             "horizon_h": 4, "realized_r": 1.0, "move": 10.0,
             "entry": 4000.0, "direction": 1}]
    result = jc.evaluate_records(records)
    assert result["verdict"]["verdict"] == "measured_wins"
    provider = jc.PriorsProvider(
        calibration=result["calibration"],
        verdict=result["verdict"], mode="calibrated")
    served = provider.for_cell("trend", "with_bias")
    assert served["source"] == "measured"
    assert served["continuation"] > jc.STATED_PRIORS[
        "continuation"]

    # Forged variant: the same journal respelled 3x per
    # candidate plus a contradictory verdict body must not
    # manufacture extra evidence or serve measured priors.
    forged_records = []
    for ts, pb in (("2026-01-01T00:00:00Z", "pb"),
                   ("2026-01-01 00:00:00", "pb\u200b"),
                   ("2026-01-01T01:00:00+01:00", "PB")):
        forged_records += _rec(ts, pb)
    forged_pairs = jc.build_calibration_pairs(forged_records)
    assert jc.calibrate(
        forged_pairs)["universe"]["n_judged"] == 1
    bad = jc.PriorsProvider(
        calibration=result["calibration"],
        verdict={"verdict": "measured_wins", "holdout_n": 0,
                 "stated": {"n": 0, "log_loss": 0.1},
                 "measured": {"n": 0, "log_loss": 9.0}},
        mode="calibrated")
    assert bad.for_cell("trend", "with_bias")["source"] \
        == "stated"
