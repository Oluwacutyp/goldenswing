"""Intel5c lane audit: judgment/desk/thesis/calibration
degenerate fail-closed defects (probe_judgment.py).

Corrupt bars must not manufacture a take, label variants
(NFKC / zero-width / case) must not inflate or demote
evidence, junk reader aggregates must not mask the snapshot,
and forged aggregates/state must not serve measured priors.
"""
import copy

import pandas as pd
import pytest

from goldenswing.execution.consolidated_desk import (
    ConsolidatedDesk,
    DeskDecision,
    DeskProposal,
    OpportunityLedger,
    RiskAssessment,
    SetupLifecycle,
    TradeLifecycle,
    _agg_split,
    classify_trade_risk,
)
from goldenswing.execution.judgment import (
    _confluence_votes,
    _deep,
    _tf_agreement_votes,
    evaluate_judgment,
)
from goldenswing.execution.judgment_calibration import (
    PriorsProvider,
    calibrate,
    cycle,
    episode_key,
    new_state,
    provider_from_state,
)
from goldenswing.execution.judgment_go import JudgmentGoError, _validate_go_verdict
from goldenswing.execution.judgment_thesis import (
    ThesisKeeper,
    _candidate_geometry,
    _name,
    assess_market,
    build_plan,
)
from goldenswing.live.displacement import measure_reaction

CAND = {"direction": 1, "entry": 3900.0, "stop": 3890.0,
        "targets": [3920.0], "intended_tf": "M15"}
FLAT = [{"open": 3900.0, "high": 3900.01, "low": 3899.99,
         "close": 3900.0} for _ in range(40)]


def _reaction(rows):
    return measure_reaction(pd.DataFrame(rows), entry=3900.0,
                            stop=3890.0, direction=1)


# ---------------------------------------------------------- displacement
def test_impossible_close_is_absent_not_strong():
    rows = FLAT + [{"open": 3900.0, "high": 3900.01,
                    "low": 3899.99, "close": c}
                   for c in (3903.0, 3904.0, 3905.0)]
    r = _reaction(rows)
    assert r["displacement"] == "absent"
    assert r["acceptance"] == "absent"
    v = evaluate_judgment(candidate=CAND, decision=None,
                          evidence={}, context={},
                          frames={"M15": pd.DataFrame(rows)},
                          entry_tf="M15")
    assert v["decision"] == "abstain"


@pytest.mark.parametrize("tail", [
    [3901.0, 3902.0, float("inf")],
    [3903.0, 3904.0, float("nan")],
    [3903.0, float("nan"), 3905.0],
    [-5.0, -6.0, -7.0],
    [1e12, 1e12, 1e12],
])
def test_corrupt_close_window_absent(tail):
    rows = FLAT + [{"open": 3900.0, "high": 3901.0,
                    "low": 3899.0, "close": c} for c in tail]
    assert _reaction(rows)["displacement"] == "absent"


def test_sane_jump_still_strong():
    rows = FLAT + [{"open": c - 0.4, "high": c + 0.5,
                    "low": c - 0.5, "close": c}
                   for c in (3903.0, 3904.0, 3905.0)]
    assert _reaction(rows)["displacement"] == "strong"


def test_reversed_or_duplicate_index_absent():
    idx = pd.date_range("2026-12-15", periods=43, freq="15min")
    rows = FLAT + [{"open": c, "high": c + .5, "low": c - .5,
                    "close": c} for c in (3903.0, 3904.0, 3905.0)]
    fr = pd.DataFrame(rows, index=idx)
    assert measure_reaction(
        fr, entry=3900.0, stop=3890.0,
        direction=1)["displacement"] == "strong"
    assert measure_reaction(
        fr.iloc[::-1], entry=3900.0, stop=3890.0,
        direction=1)["displacement"] == "absent"
    dup = fr.copy()
    dup.index = [idx[0]] * len(dup)
    assert measure_reaction(
        dup, entry=3900.0, stop=3890.0,
        direction=1)["displacement"] == "absent"


# ---------------------------------------------------------- confluence / TF
@pytest.mark.parametrize("pieces", [
    ["ob", "ob\u200b"], ["ob", "\uff4f\uff42"],
    ["ob", "o\u0301b"], ["ob", "ob\ufe0f"], ["ob", " OB "],
])
def test_confluence_variant_duplicates_count_once(pieces):
    assert _confluence_votes(
        {"direction": 1, "score": 2, "pieces": pieces}, 1) == 0


def test_confluence_against_variant_duplicates():
    assert _confluence_votes(
        {"direction": -1, "score": 1, "pieces": ["x"],
         "against": ["ob", "ob\u200b"]}, 1) == 0


def test_confluence_two_real_pieces_vote():
    assert _confluence_votes(
        {"direction": 1, "score": 2, "pieces": ["ob", "fvg"]},
        1) == 1


@pytest.mark.parametrize("agree", [
    ["D1", "H4"], ["d1", "h4"], ["D1\u200b", "H4"],
    ["\uff24\uff11", "H4"],
])
def test_tf_agreement_label_variants(agree):
    assert _tf_agreement_votes(
        {"agree": agree, "conflict": ["M5"]}, 1, 1) is True


def _tie_frame():
    rows = [{"open": 3900.0, "high": 3901.0, "low": 3899.0,
             "close": 3900.0} for _ in range(40)]
    rows += [{"open": c, "high": c + .5, "low": c - .5,
              "close": c} for c in (3910.0, 3895.0, 3894.0)]
    return pd.DataFrame(rows)


def test_dup_variant_confluence_does_not_break_tie():
    ev = {"observed": {"bias_d1": 1, "bias_h4": 1}}
    reader = {"confluence": {"direction": 1, "score": 2,
                             "pieces": ["ob", "ob\u200b"]}}
    v = evaluate_judgment(candidate=CAND, decision=None,
                          evidence=ev, context={},
                          frames={"M15": _tie_frame()},
                          entry_tf="M15", reader=reader)
    assert v["decision"] == "abstain"


def test_reader_junk_aggregates_do_not_mask_snapshot():
    mc = {"bias_d1": 1, "bias_h4": 1,
          "tf_agreement": {"majority": 1,
                           "agree": ["D1", "H4", "H1"],
                           "conflict": ["M5"]},
          "confluence": {"direction": 1, "score": 2,
                         "pieces": ["ob", "fvg"]}}
    ev = {"observed": {}, "market_context": mc}
    reader = {"tf_agreement": {"note": "junk"},
              "confluence": {"note": "junk"}}
    v = evaluate_judgment(candidate=CAND, decision=None,
                          evidence=ev, context={},
                          frames={"M15": _tie_frame()},
                          entry_tf="M15", reader=reader)
    assert v["decision"] == "take"
    mcs = v["structure"]["market_context"]
    assert mcs["tf_agreement_source"] == "snapshot"
    assert mcs["confluence_source"] == "snapshot"


def test_deep_key_collision_first_wins():
    assert _deep({"a\x00b": 1, "ab": 2}) == {"ab": 1}


# ---------------------------------------------------------- desk
def _prop(**kw):
    base = {"playbook": "qm_m5", "direction": 1, "entry": 3900.0,
                "stop": 3890.0, "tp1": 3920.0,
                "invalidation": "close below 3890"}
    base.update(kw)
    return DeskProposal(**base)


@pytest.mark.parametrize("zone", [
    "RED", " red ", "RED\u200b", "\uff32\uff25\uff24",
    "R E D", "RED.",
])
def test_red_variants_are_high(zone):
    r = classify_trade_risk(_prop(opposing_zone=zone))
    assert r.risk_class == "HIGH"
    assert "opposing_red" in r.factors


@pytest.mark.parametrize("inv", ["\u200b\u200b", "\ufeff",
                                 " \u200b ", "!!!"])
def test_invisible_invalidation_rejected(inv):
    d = ConsolidatedDesk().evaluate(_prop(invalidation=inv))
    assert d.decision == "REJECT"


def test_red_variant_conflict_holds():
    desk = ConsolidatedDesk()
    a = desk.evaluate(_prop(playbook="a_pb", htf_agrees=False))
    b = desk.evaluate(_prop(
        playbook="b_pb", direction=-1, entry=3901.0,
        stop=3911.0, tp1=3881.0, opposing_zone="RED\u200b"))
    assert a.decision == "PROPOSE"
    assert b.decision == "HOLD"
    assert b.risk.risk_class == "HIGH"


def test_identity_variant_close_active():
    desk = ConsolidatedDesk()
    assert desk.evaluate(_prop()).decision == "PROPOSE"
    desk.close_active("QM_M5\u200b")
    assert list(desk._active) == []


@pytest.mark.parametrize("kw", [
    {"tp1": None, "spread": 5000.0},
    {"tp1": None, "spread": 100.0},
    {"invalidation_level": 1.0},
])
def test_targetless_corrupt_fields_not_proposed(kw):
    d = ConsolidatedDesk().evaluate(_prop(**kw))
    assert d.decision != "PROPOSE"
    assert d.risk.risk_class == "HIGH"


def test_sound_invalidation_level_still_proposes():
    d = ConsolidatedDesk().evaluate(
        _prop(invalidation_level=3895.0))
    assert d.decision == "PROPOSE"


def test_lifecycle_junk_r_does_not_consume_outcome():
    led = OpportunityLedger()
    lc = TradeLifecycle(
        DeskDecision("PROPOSE", "x", RiskAssessment("LOW"),
                     _prop(), ledger=led), ledger=led)
    lc.advance("SETUP")
    lc.advance("CONFIRMED")
    lc.advance("ACTIVATED")
    lc.advance("CLOSED", r=float("nan"))
    lc.advance("CLOSED", r=2.0)
    stats = led.stats()
    assert stats["closed"] == 1
    assert stats["expectancy"] == 2.0
    assert stats["unknown_outcomes"] == 0


@pytest.mark.parametrize("atr", [500.0, 10000.0, 1e7])
def test_setup_reclaim_corrupt_relative_atr(atr):
    su = SetupLifecycle(
        setup_id="s1", playbook="qm_m5", direction=1,
        entry=3900.0, invalidation=3895.0, broker_stop=3890.0,
        target=3920.0, ob_top=3902.0, ob_bottom=3895.0, atr=atr)
    su.on_bar({"open": 3896, "high": 3897, "low": 3893,
               "close": 3894.0})
    cand = su.reclaim_candidate(
        {"open": 3896, "high": 3898, "low": 3895.5,
         "close": 3897.0})
    assert cand is None


def test_setup_reclaim_sane_atr_still_candidate():
    su = SetupLifecycle(
        setup_id="s1", playbook="qm_m5", direction=1,
        entry=3900.0, invalidation=3895.0, broker_stop=3890.0,
        target=3920.0, ob_top=3902.0, ob_bottom=3895.0, atr=5.0)
    su.on_bar({"open": 3896, "high": 3897, "low": 3893,
               "close": 3894.0})
    cand = su.reclaim_candidate(
        {"open": 3896, "high": 3898, "low": 3895.5,
         "close": 3897.0})
    assert cand is not None and cand["stop"] == 3891.5


def test_agg_split_label_collision_merges():
    out = _agg_split({"qm": [2, 2.0, 1], " qm ": [5, 5.0, 5],
                      "QM": [3, -3.0, 0]})
    assert list(out) == ["qm"]
    assert out["qm"]["closed"] == 10
    assert out["qm"]["total_r"] == 4.0
    assert out["qm"]["win_rate"] == pytest.approx(0.6)


# ---------------------------------------------------------- thesis
def _range_p(a):
    return next(s["p"] for s in a["scenarios"]
            if s["name"] == "range")


def _continuation_p(a):
    return next(s["p"] for s in a["scenarios"]
            if s["name"] == "continuation")


@pytest.mark.parametrize("smt", [
    "unconfirmed", "disconfirming", "confirmation absent",
    "divergence absent", "no, divergence", "not divergence",
    "divergences ruled out",
])
def test_thesis_negated_smt_funds_nothing(smt):
    base = assess_market(context={})
    a = assess_market(context={"smt": smt})
    assert _continuation_p(a) == _continuation_p(base)
    assert _range_p(a) == _range_p(base)


def test_thesis_real_smt_still_funds():
    base = assess_market(context={})
    a = assess_market(context={"smt": "divergence"})
    assert _range_p(a) != _range_p(base)


@pytest.mark.parametrize("posture", [
    "non-defensive", "not defensive",
    "defensive posture absent",
])
def test_thesis_negated_posture_funds_nothing(posture):
    base = assess_market(context={})
    a = assess_market(context={"posture": posture})
    assert _range_p(a) == _range_p(base)


@pytest.mark.parametrize("posture", [
    "defensive", "risk-off", "risk_off", "risk off",
])
def test_thesis_defensive_posture_variants_fund(posture):
    base = assess_market(context={})
    a = assess_market(context={"posture": posture})
    assert _range_p(a) > _range_p(base)


@pytest.mark.parametrize("cand", [
    {"direction": 1, "entry": 1e12, "stop": 9e11,
     "targets": [1.1e12]},
    {"direction": 1, "entry": 3900.0, "stop": 3890.0,
     "targets": [1e15]},
    {"direction": 1, "entry": 3900.0, "stop": 3890.0,
     "targets": [1e7]},
])
def test_thesis_geometry_envelope(cand):
    assert _candidate_geometry(cand) is None
    plan = build_plan(
        assessment={"winner": "bullish", "direction": 1,
                    "invalidation": []},
        candidate={**cand, "playbook": "qm_m5"})
    assert plan["entry"] is None


def test_thesis_name_truncation_no_collision():
    long_a, long_b = "x" * 512 + "alpha", "x" * 512 + "beta"
    assert _name(long_a) != _name(long_b)
    assert len(_name(long_a)) <= 512


def _bull():
    return assess_market(
        context={"regime": "up/clean_trend/normal/expansion/london"},
        flow={"evaluated_long": 10, "evaluated_short": 0,
              "qualified_long": 5, "qualified_short": 0})


def test_thesis_long_name_child_link_exact():
    long_a, long_b = "x" * 512 + "alpha", "x" * 512 + "beta"
    keeper = ThesisKeeper()
    keeper.update(
        _bull(), ts=1_700_000_000.0,
        candidate={"direction": 1, "entry": 3900.0,
                   "stop": 3890.0, "targets": [3920.0],
                   "playbook": long_a},
        playbook=long_a)
    assert keeper.child_link(
        playbook=long_a, direction=1, entry=3900.0,
        stop=3890.0) is not None
    assert keeper.child_link(
        playbook=long_b, direction=1, entry=3900.0,
        stop=3890.0) is None
    gate = keeper.gate_check(
        playbook=long_b, direction=1, entry=3900.0, atr=5.0,
        ts=1_700_000_100.0)
    assert gate.get("registered") is not True


def test_thesis_orphan_targets_not_aliased():
    keeper = ThesisKeeper()
    keeper.update(
        _bull(), ts=1_700_000_000.0,
        candidate={"direction": 1, "entry": 3900.0,
                   "stop": 3890.0, "targets": [3920.0],
                   "playbook": "qm_m5"},
        playbook="qm_m5")
    bear = assess_market(
        context={"regime": "down/reversal/normal/expansion/london"})
    keeper.update(bear, ts=1_700_000_600.0)
    assert keeper._last_orphans
    keeper._last_orphans[0]["targets"].append(9999.0)
    assert keeper.history[-1]["children"][0]["targets"] == [3920.0]


def test_thesis_restore_forged_plan_refused():
    keeper = ThesisKeeper()
    keeper.update(
        _bull(), ts=1_700_000_000.0,
        candidate={"direction": 1, "entry": 3900.0,
                   "stop": 3890.0, "targets": [3920.0],
                   "playbook": "qm_m5"},
        playbook="qm_m5")
    snap = keeper.snapshot()
    # Clean snapshot restores.
    ThesisKeeper().restore(copy.deepcopy(snap))
    snap["active"]["plan"]["invalidation_price"] = 3899.9999999
    snap["active"]["plan"]["target"] = 1e15
    snap["active"]["plan"]["playbook"] = {"junk": [1, 2]}
    with pytest.raises(Exception, match='thesis state invalid'):
        ThesisKeeper().restore(snap)


# ---------------------------------------------------------- calibration
def _cell(priors, eff, n=None, **kw):
    c = {"priors": priors, "eff_n": eff,
         "n": eff if n is None else n}
    c.update(kw)
    return c


def test_calib_subcell_forged_not_served():
    cal = {"cells": {
               "trend|with_bias": _cell(
                   {"continuation": .42, "reversal": .38,
                    "chop": .20}, 1),
               "range|no_bias": _cell(
                   {"continuation": .42, "reversal": .38,
                    "chop": .20}, 5)},
           "sub_cells": {"trend|with_bias@family=qm_m5": {
               **_cell({"continuation": .90, "reversal": .05,
                        "chop": .05}, 1000),
               "cleared": True, "pooled_into": "range|no_bias"}}}
    p = PriorsProvider(calibration=cal,
                       verdict={"verdict": "measured_wins"},
                       mode="calibrated")
    served = p.for_cell("trend", "with_bias", playbook="qm_m5")
    assert served["cell"] == "trend|with_bias"
    assert served["continuation"] == pytest.approx(.42)


def test_calib_cell_contradiction_not_served():
    cal = {"cells": {"trend|with_bias": _cell(
        {"continuation": .90, "reversal": .05, "chop": .05},
        1000, episodes=1,
        measured={"continuation": 0.0, "reversal": 1.0,
                  "chop": 0.0})},
        "sub_cells": {}}
    p = PriorsProvider(calibration=cal,
                       verdict={"verdict": "measured_wins"},
                       mode="calibrated")
    assert p.for_cell("trend", "with_bias")["source"] == "stated"


@pytest.mark.parametrize("sit", [1, "1", " 1 ", "sit-1",
                                 "SIT-1", "sit-1\u200b"])
def test_episode_identity_variants(sit):
    assert episode_key(
        {"situation_id": sit,
         "ts": "2026-12-15T10:00:00"}) == episode_key(
             {"situation_id": 1, "ts": "2026-12-15T10:00:00"})


@pytest.mark.parametrize("ts", ["2026-12-15T10:00:00",
                                "2026-12-15 10:00:00",
                                "2026-12-15T10:00:00Z"])
def test_episode_hour_variants(ts):
    assert episode_key({"ts": ts}) == "hour:2026-12-15T10"


def test_calib_episode_variants_one_episode():
    pairs = []
    for i, sit in enumerate((7, "7", "SIT-7", "sit-7")):
        pairs.append({
            "ts": f"2026-12-1{i}T10:00:00", "playbook": f"pb{i}",
            "structure": "trend", "rel_dir": "with_bias",
            "outcome": "continuation", "realized_r": 1.0,
            "situation_id": sit,
            "scenarios": {"continuation": .42,
                          "reversal": .38, "chop": .20}})
    cell = calibrate(pairs)["cells"]["trend|with_bias"]
    assert cell["eff_n"] == 1.0
    assert cell["episodes"] == 1


def test_calib_label_variants_one_cell():
    base = {"ts": "2026-12-20T10:00:00", "playbook": "q0",
            "structure": "trend", "rel_dir": "with_bias",
            "outcome": "continuation", "realized_r": 1.0,
            "situation_id": "s0",
            "scenarios": {"continuation": .42,
                          "reversal": .38, "chop": .20}}
    pairs = [dict(base, ts=f"2026-12-2{i}T10:00:00",
                  playbook=f"q{i}", structure=s, rel_dir=r,
                  situation_id=f"s{i}")
             for i, (s, r) in enumerate((
                 ("trend", "with_bias"),
                 ("Trend", "with_bias"),
                 ("trend\u200b", "with_bias"),
                 ("trend", "with_bias\u200b"),
                 ("victim|with_bias", "x")))]
    cells = calibrate(pairs)["cells"]
    assert set(cells) == {"trend|with_bias", "unknown|no_bias"}
    assert cells["trend|with_bias"]["n"] == 4


def test_calib_forged_state_pairs_manufacture_nothing():
    st = new_state()
    st["pairs"] = [{
        "ts": f"2026-{(i % 12) + 1:02d}-{(i % 27) + 1:02d}T10:00:00",
        "playbook": f"pb{i}", "structure": "trend",
        "rel_dir": "with_bias", "outcome": "continuation",
        "realized_r": 1.0, "situation_id": f"sit-{i}",
        "scenarios": {"continuation": .42, "reversal": .38,
                      "chop": .20}} for i in range(300)]
    cycle(st, [], now=None)
    prov = provider_from_state(st, mode="calibrated")
    assert (st.get("last_verdict") or {}).get(
        "verdict") != "measured_wins"
    assert prov.in_force == "stated"
    assert prov.for_cell(
        "trend", "with_bias")["source"] == "stated"


# ---------------------------------------------------------- Go verdict caps
def _go_verdict(**kw):
    v = {"mode": "live", "rung": "code", "decision": "take",
         "direction": 1, "expected_r": 2.0, "confidence": 0.75,
         "confidence_basis": "read-share 3/3, capped",
         "expected_r_basis": "geometric",
         "market_state": {},
         "structure": {"reads": [
             {"name": "displacement", "direction": 1,
              "note": "x"},
             {"name": "htf_bias", "direction": 1,
              "note": "y"}]},
         "reason": "structure reads LONG",
         "reason_category": 4}
    v.update(kw)
    return v


def test_go_verdict_clean_accepted():
    _validate_go_verdict(_go_verdict())


@pytest.mark.parametrize("kw", [
    {"confidence": 1.0},
    {"confidence": 0.7501},
    {"expected_r": 20.0001},
    {"expected_r": -5.0, "decision": "abstain"},
    {"expected_r": 0.0},
    {"mode": "evil"},
    {"rung": "evil"},
    {"reason_category": "evil"},
    {"reason_category": 99},
])
def test_go_verdict_caps_and_vocab(kw):
    with pytest.raises(JudgmentGoError):
        _validate_go_verdict(_go_verdict(**kw))


def test_go_verdict_missing_shape_rejected():
    with pytest.raises(JudgmentGoError):
        _validate_go_verdict(
            {"decision": "take", "direction": -1,
             "reason": "x", "confidence": 1.0,
             "expected_r": 20.0})
