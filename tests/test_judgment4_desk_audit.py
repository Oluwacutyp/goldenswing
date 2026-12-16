"""Judgment4 slice C audit: desk identity/flags, thesis forgery,
validation/calibration fail-closed seams."""
import copy
import math

import pytest

from goldenswing.execution.consolidated_desk import (
    ConsolidatedDesk,
    DeskDecision,
    DeskProposal,
    OpportunityLedger,
    RiskAssessment,
    SetupLifecycle,
    TradeLifecycle,
    classify_trade_risk,
    size_for_trade,
)
from goldenswing.execution.desks import DeskState, manage_positions
from goldenswing.execution.judgment_calibration import (
    STATED_PRIORS,
    PriorsProvider,
    _rebase,
    build_calibration_pairs,
    calibrate,
    classify_outcome,
    compare_prior_sets,
    cycle,
    evaluate_records,
    provider_from_state,
)
from goldenswing.execution.judgment_thesis import (
    ThesisConfig,
    ThesisKeeper,
    ThesisStateError,
    assess_market,
    build_plan,
)
from goldenswing.execution.judgment_validation import (
    build_pairs,
    gate_class,
    render_markdown,
    validate,
)

NAN = float("nan")
INF = float("inf")
HUGE = 10 ** 400


def prop(**kw):
    # in_killzone declared: geo5c stopped defaulting an
    # unmeasured proposal into the killzone (unknown != in);
    # these scenarios were written under the old default.
    base = {"playbook": "pb", "direction": 1, "entry": 4300.0,
            "stop": 4290.0, "tp1": 4320.0, "invalidation": "close below",
            "in_killzone": True}
    base.update(kw)
    return DeskProposal(**base)


# --------------------------------------------------------------- desk identity
@pytest.mark.parametrize("pb", [123, None, "", "   ", ["pb"], "pb\x00x",
                                "x" * 513, HUGE, True])
def test_playbook_identity_rejected(pb):
    assert ConsolidatedDesk().evaluate(prop(playbook=pb)).decision == "REJECT"
    assert prop(playbook=pb).degenerate_reason()


def test_playbook_identity_separate_from_label_collision_conflict():
    desk = ConsolidatedDesk()
    a = "a" * 200 + "1"
    b = "a" * 200 + "2"  # same 128-char display label prefix
    assert desk.evaluate(prop(playbook=a)).decision == "PROPOSE"
    # Opposite direction, same band: distinct identity must conflict,
    # not silently overwrite a's active slot.
    dec = desk.evaluate(prop(playbook=b, direction=-1, stop=4310.0,
                             tp1=4280.0))
    assert dec.decision == "HOLD"
    assert set(desk._active) == {a}
    desk.close_active(a)
    assert desk._active == {}


def test_playbook_identity_collision_cap():
    desk = ConsolidatedDesk()
    for i in range(3):
        dec = desk.evaluate(prop(
            playbook="a" * 200 + str(i), entry=4300.0 + i * 100,
            stop=4290.0 + i * 100, tp1=4320.0 + i * 100))
        assert dec.decision == "PROPOSE"
    dec = desk.evaluate(prop(playbook="a" * 200 + "9", entry=4700.0,
                             stop=4690.0, tp1=4720.0))
    assert dec.decision == "REJECT"  # cap counts distinct identities


def test_huge_int_label_no_crash():
    led = OpportunityLedger()
    out = led.record_outcome(10 ** 5000, "LOW", 1.0)
    assert out.playbook == "unknown"
    life = TradeLifecycle(DeskDecision(
        "PROPOSE", "x", RiskAssessment("LOW"), prop(playbook=10 ** 5000)))
    assert life.advance("SETUP").playbook == "unknown"
    # Junk confluence shape rejects fail-closed.  Regime junk
    # alone also rejects (b39c): web5's bounded-text rule made
    # regime/session/invalidation/opposing_zone unreadable
    # evidence when not bounded text — a huge-int regime is
    # corrupt evidence, never a clean PROPOSE, and never a
    # crash.  The old PROPOSE pin predated that rule.
    assert ConsolidatedDesk().evaluate(
        prop(regime=10 ** 5000,
             confluence_pieces=[10 ** 5000])).decision == "REJECT"
    dec = ConsolidatedDesk().evaluate(prop(regime=10 ** 5000))
    assert dec.decision == "REJECT"
    assert "regime is not bounded text" in dec.reason
    assert prop(regime=10 ** 5000).degenerate_reason() == \
        "regime is not bounded text"
    # A bounded regime label still proposes: only the junk
    # shape is refused, not the field itself.
    assert ConsolidatedDesk().evaluate(
        prop(regime="trend")).decision == "PROPOSE"


@pytest.mark.parametrize("v", ["false", "yes", 1, 0, None, [], NAN])
def test_junk_lower_tf_measured_holds(v):
    dec = ConsolidatedDesk().evaluate(prop(
        lower_tf_measured=v, lower_tf_confirmed=False))
    assert dec.decision == "HOLD"


def test_assessment_junk_fail_closed(monkeypatch):
    import goldenswing.execution.opportunity_assessment as oa
    monkeypatch.setattr(oa, "assess_opportunity",
                        lambda **kw: (_ for _ in ()).throw(RuntimeError))
    assert ConsolidatedDesk().evaluate(prop()).decision == "HOLD"
    monkeypatch.setattr(oa, "assess_opportunity",
                        lambda **kw: type("A", (), {
                            "entry_decision": "go_go_go"})())
    assert ConsolidatedDesk().evaluate(prop()).decision == "HOLD"


@pytest.mark.parametrize("zone,cls,factor", [
    (" RED ", "HIGH", "opposing_red"), ("RED\x00", "HIGH", "opposing_red"),
    ("\x00yellow ", "MEDIUM", "opposing_yellow"),
    (" GREEN\x00", "LOW", None)])
def test_opposing_zone_strip_nul(zone, cls, factor):
    risk = classify_trade_risk(prop(opposing_zone=zone))
    assert risk.risk_class == cls
    assert (factor in risk.factors) if factor else risk.factors == []


@pytest.mark.parametrize("kw", [
    {"score": NAN}, {"score": INF}, {"score": HUGE}, {"asym_score": NAN},
    {"asym_score": 1e308}, {"invalidation_level": -5.0},
    {"invalidation_level": INF}, {"confluence_pieces": "abc"},
    {"confluence_pieces": [123]}, {"attainable_r": NAN}])
def test_proposal_magnitude_junk_not_low(kw):
    assert classify_trade_risk(prop(**kw)).risk_class == "HIGH"


def test_size_for_trade_positive_bounded_prices():
    ok = {"balance": 10000.0, "risk_pct": 0.01,
          "entry": 4300.0, "stop": 4290.0}
    assert size_for_trade(**ok) == 10.0
    for kw in [dict(ok, entry=-4300.0, stop=-4310.0), dict(ok, entry=0.0),
               dict(ok, stop=0.0), dict(ok, entry=1e16, stop=1e16 - 10),
               dict(ok, entry=HUGE), dict(ok, balance=HUGE)]:
        assert size_for_trade(**kw) == 0.0


# --------------------------------------------------------------- desks.py
def test_cooldown_monotonic_and_junk_clock():
    st = DeskState("scalp")
    st.record_close(-1.0, 1000.0)
    assert st.in_cooldown(1100.0)
    st.record_close(-1.0, 0.0)  # older loss never shortens cooldown
    assert st.in_cooldown(1100.0)
    st2 = DeskState("scalp")
    st2.record_close(-1.0, NAN)  # junk clock: fail closed, stats kept
    assert st2.stats.n == 1 and st2.in_cooldown(10 ** 9)
    st3 = DeskState("scalp")
    st3.record_close(NAN, 1000.0)
    assert st3.stats.n == 0
    assert st3.in_cooldown(NAN)  # unreadable clock never clears/approves
    st4 = DeskState("scalp")
    st4.record_close(-1.0, -50.0)
    assert st4.in_cooldown(0.0)


def test_manage_positions_ticket_canonical_epoch_bounds():
    rows = [{"desk": "scalp", "dir": 1, "opened": 0, "ticket": t}
            for t in (1, "1", " 001 ", 1.0, -3, "", "x1", True, HUGE)]
    actions = manage_positions(rows, anchor_side=0, now=10000)
    assert actions == [{"ticket": 1, "desk": "scalp",
                        "reason": "desk_time_stop"}]
    assert manage_positions(
        [{"desk": "scalp", "dir": 1, "opened": -10, "ticket": 2}],
        anchor_side=0, now=10000) == []
    assert manage_positions(
        [{"desk": "scalp", "dir": 1, "opened": 0, "ticket": 2}],
        anchor_side=0, now=10 ** 15) == []
    assert manage_positions(
        [{"desk": "scalp", "dir": 1, "opened": 0, "ticket": 2}],
        anchor_side=0, now=NAN) == []


# --------------------------------------------------------------- lifecycle
def _setup():
    return SetupLifecycle(
        setup_id="s", playbook="p", direction=1, entry=3658.5,
        invalidation=3645.63, broker_stop=3643.7, target=3690.4,
        ob_top=3660.0, ob_bottom=3645.63)


def test_lifecycle_impossible_bars_are_no_evidence():
    sl = _setup()
    assert sl.on_bar({"low": 3640.0, "high": 3650.0,
                      "close": 3700.0}) == "READY"
    assert sl.trade_outcome(
        [{"low": 3650.0, "high": 3660.0, "close": 3600.0}]) == {
            "reason": "open", "r": 0.0}
    assert sl.on_bar({"low": 3650.0, "high": 3660.0, "close": 3655.0,
                      "open": 3700.0}) == "READY"


def test_reclaim_target_must_be_ahead():
    sl = _setup()
    sl.on_bar({"low": 3640.0, "high": 3650.0, "close": 3644.0})
    assert sl.state == "INVALIDATED"
    assert sl.reclaim_candidate(
        {"low": 3695.0, "high": 3710.0, "close": 3700.0}) is None
    assert sl.reclaim_candidate(
        {"low": 3680.0, "high": 3695.0, "close": 3690.4}) is None
    cand = sl.reclaim_candidate(
        {"low": 3648.0, "high": 3660.0, "close": 3655.0})
    assert cand is not None and cand["target"] > cand["entry"]


# --------------------------------------------------------------- thesis
@pytest.mark.parametrize("flow", [
    {"evaluated_long": "5"}, {"evaluated_long": 2.9},
    {"evaluated_long": -10}, {"evaluated_long": True},
    {"evaluated_long": HUGE}, {"qualified_long": NAN},
    {"qualified_long": -5}, {"evaluated_long": 1e308,
                             "evaluated_short": 1e308}, "junk", 42])
def test_flow_counts_exact_nonnegative(flow):
    a = assess_market(context={}, flow=flow)
    assert a["winner"] == "range" and a["direction"] == 0
    assert all(isinstance(v, int) and v >= 0
               for v in a["inputs"]["flow"].values())


def test_winner_direction_consistent():
    for ctx, flow in [
            ({"regime": "down/range/accumulation"},
             {"qualified_long": 10, "evaluated_long": 10}),
            ({"regime": "up/range/distribution"},
             {"qualified_short": 10, "evaluated_short": 10}),
            ({"regime": "down/clean_trend"}, None),
            ({"regime": "up/clean_trend"}, None), ({}, None)]:
        a = assess_market(context=ctx, flow=flow)
        expect = {"bullish": 1, "bearish": -1, "range": 0}
        if a["winner"] in expect:
            assert a["direction"] == expect[a["winner"]]


def _real_assessment():
    return assess_market(context={"regime": "up/clean_trend"})


@pytest.mark.parametrize("mut", [
    lambda a: a.update(direction=-1),
    lambda a: a.update(direction=True),
    lambda a: a.update(margin=NAN),
    lambda a: a.update(margin=5.0),
    lambda a: a.update(winner_p=5.0),
    lambda a: a.update(winner="moon"),
    lambda a: a.update(scenarios="junk"),
    lambda a: a["scenarios"][0].update(p=0.01),
    lambda a: a.update(invalidation="junk"),
    lambda a: a.update(inputs="junk"),
])
def test_forged_assessment_no_thesis(mut):
    a = _real_assessment()
    mut(a)
    keeper = ThesisKeeper()
    assert keeper.update(a, ts=1000.0) == []
    assert keeper.active is None


@pytest.mark.parametrize("kw", [
    {"min_margin": NAN}, {"min_margin": -1.0}, {"switch_margin": INF},
    {"heartbeat_seconds": -5.0}, {"weaken_drop": -1.0},
    {"recover_band": 5.0}, {"ttl_hours": 0.0},
    {"range_challenge_limit": True}, {"min_margin": "0.1"}])
def test_config_validated(kw):
    with pytest.raises(ValueError):
        ThesisConfig(**kw)


def test_state_validate_forged():
    keeper = ThesisKeeper()
    keeper.update(_real_assessment(), ts=1000.0,
                  candidate={"direction": 1, "entry": 4300.0,
                             "stop": 4290.0, "targets": [4320.0],
                             "playbook": "pb"}, playbook="pb")
    snap = keeper.snapshot()
    assert ThesisKeeper().restore(copy.deepcopy(snap))["active_thesis"]
    muts = [
        lambda s: s.update(seq=HUGE),
        lambda s: s["active"].update(direction=-1),
        lambda s: s["active"].update(direction="x"),
        lambda s: s["active"].update(created_ts=NAN),
        lambda s: s["active"].update(updated_ts=0.0),
        lambda s: s["active"].update(plan="junk"),
        lambda s: s["active"].update(peak_p=5.0),
        lambda s: s["active"]["children"][0].update(entry="y"),
        lambda s: s.update(last_emit=INF),
        lambda s: s.update(range_challenges=True),
        lambda s: s.update(history=[{"id": "t", "status": "invalidated",
                                     "scenario": "bullish",
                                     "direction": -1}]),
        lambda s: s.update(orphan_close={"thesis_id": 123, "ts": "x"}),
    ]
    for mut in muts:
        state = copy.deepcopy(snap)
        mut(state)
        with pytest.raises(ThesisStateError):
            ThesisKeeper().restore(state)


def test_gate_atr_finite_and_price_fact_finite():
    keeper = ThesisKeeper()
    a = _real_assessment()
    keeper.update(a, ts=1000.0,
                  candidate={"direction": 1, "entry": 4300.0,
                             "stop": 4290.0, "targets": [4320.0],
                             "playbook": "pb"}, playbook="pb")
    for atr in (NAN, INF, -5.0, "10", HUGE):
        got = keeper.gate_check(playbook="pb", direction=1,
                                entry=9999.0, atr=atr, ts=1000.0)
        assert got["registered"] is False
    assert keeper.gate_check(playbook="pb", direction="x", entry=4300.0,
                             atr=10.0)["verdict"] == "independent"
    for price in (NAN, INF, -1.0, 0.0, "4200", HUGE, True):
        k2 = ThesisKeeper()
        k2.update(a, ts=1000.0,
                  candidate={"direction": 1, "entry": 4300.0,
                             "stop": 4290.0, "targets": [4320.0],
                             "playbook": "pb"}, playbook="pb")
        k2.update(a, ts=2000.0, price=price)
        assert k2.active is not None, price


def test_build_plan_candidate_geometry_validated():
    a = _real_assessment()
    for cand in [{"direction": True, "entry": 4300.0, "stop": 4290.0,
                  "targets": [4320.0], "playbook": "p"},
                 {"direction": 1, "entry": HUGE, "stop": 4290.0,
                  "targets": [HUGE], "playbook": "p"},
                 {"direction": 1, "entry": 4300.0, "stop": 4400.0,
                  "targets": [4200.0], "playbook": "p"}]:
        plan = build_plan(assessment=a, candidate=cand)
        assert plan["entry"] is None and "scenario only" in plan["basis"]


# --------------------------------------------------------------- validation
def _pair_records(move="omit", realized=226.0, entry=4300.0):
    out = {"type": "judgment_reconciliation", "horizon_h": 4,
           "judged_ts": "2026-01-01", "playbook": "pb",
           "realized_r": realized, "hit": True, "entry": entry}
    if move != "omit":
        out["move"] = move
    return [{"type": "judgment", "ts": "2026-01-01", "playbook": "pb",
             "judgment": {"decision": "take", "expected_r": 1.0,
                          "confidence": 0.8},
             "gate_result": "accepted"}, out]


@pytest.mark.parametrize("move", ["omit", NAN, INF, "30", None, True])
def test_degenerate_guard_unverifiable_move_excluded(move):
    pair = build_pairs(_pair_records(move=move))[0]
    assert pair["realized_r"] is None and pair["r_excluded"]


@pytest.mark.parametrize("entry", ["omit", NAN, -5.0, 0.0, "4300", HUGE])
def test_degenerate_guard_unverifiable_entry_excluded(entry):
    recs = _pair_records(move=30.0)
    if entry == "omit":
        del recs[1]["entry"]
    else:
        recs[1]["entry"] = entry
    pair = build_pairs(recs)[0]
    assert pair["realized_r"] is None and pair["r_excluded"]


@pytest.mark.parametrize("realized", ["2", True, NAN, INF, HUGE, 1e308])
def test_realized_r_junk_excluded_not_crash(realized):
    pair = build_pairs(_pair_records(move=30.0, realized=realized))[0]
    assert pair["realized_r"] is None and pair["r_excluded"]


def test_validation_crashes_fail_closed():
    assert validate(None)["verdict"] == "insufficient_data"
    assert validate("junk", horizon_h=HUGE)["verdict"] == \
        "insufficient_data"
    assert build_pairs(None, horizon_h="4") == []
    assert gate_class({"gate_reason_code": 999}) == "unclassified"
    assert "insufficient" in render_markdown({"verdict": "junk"}).lower()
    good = build_pairs(_pair_records(move=30.0, realized=1.0))[0]
    assert good["realized_r"] == 1.0 and not good["r_excluded"]


# --------------------------------------------------------------- calibration
@pytest.mark.parametrize("priors", [
    {"continuation": 5, "reversal": -1, "chop": NAN},
    {"continuation": 0.5, "reversal": 0.5},
    {"continuation": 0.9, "reversal": 0.9, "chop": 0.9},
    {"continuation": "0.4", "reversal": 0.4, "chop": 0.2},
    "junk"])
def test_priors_validated_probabilities(priors):
    cal = {"cells": {"trend|with_bias": {"priors": priors, "eff_n": 50}},
           "sub_cells": {}}
    got = PriorsProvider(calibration=cal,
                         verdict={"verdict": "measured_wins"},
                         mode="calibrated").for_cell("trend", "with_bias")
    assert got["source"] == "stated"
    assert got["continuation"] == STATED_PRIORS["continuation"]


def test_priors_junk_shapes_no_crash():
    for cal in [{"cells": "junk", "sub_cells": []}, None, "junk",
                {"cells": {"trend|with_bias": "junk"},
                 "sub_cells": {"trend|with_bias@family=pb": {
                     "priors": {"continuation": 2, "reversal": 2,
                                "chop": 2},
                     "eff_n": 100, "cleared": True}}}]:
        got = PriorsProvider(calibration=cal,
                             verdict={"verdict": "measured_wins"},
                             mode="calibrated").for_cell(
                                 "trend", "with_bias", playbook="pb")
        assert got["source"] == "stated"
        assert abs(sum(got[k] for k in
                       ("continuation", "reversal", "chop")) - 1) < 1e-9


@pytest.mark.parametrize("scen,pri", [
    ({"continuation": NAN, "reversal": .3, "chop": .2}, STATED_PRIORS),
    ({"continuation": 5, "reversal": 5, "chop": 5}, STATED_PRIORS),
    ({"continuation": "0.5", "reversal": .3, "chop": .2}, STATED_PRIORS),
    ({"continuation": HUGE, "reversal": .3, "chop": .2}, STATED_PRIORS),
    ({"continuation": True, "reversal": .3, "chop": .2}, STATED_PRIORS),
    ({"continuation": .5, "reversal": .3, "chop": .2},
     {"continuation": INF, "reversal": .3, "chop": .2}),
    ({"continuation": .5, "reversal": .3, "chop": .2},
     {"continuation": -1, "reversal": .3, "chop": .2}),
])
def test_rebase_sane(scen, pri):
    assert _rebase(scen, pri) is None
    ok = _rebase({"continuation": .5, "reversal": .3, "chop": .2},
                 STATED_PRIORS)
    assert ok is not None and abs(sum(ok.values()) - 1) < 1e-9


def test_calibration_crashes_fail_closed():
    junk_pairs = [
        {"outcome": "continuation", "cell": "c", "ts": "2026",
         "scenarios": {"continuation": "x", "reversal": .3, "chop": .2}},
        {"outcome": "continuation", "cell": 123, "ts": None,
         "scenarios": {"continuation": NAN, "reversal": .3, "chop": .2}},
        {"outcome": "continuation", "cell": "c",
         "situation_id": ["unhash"], "playbook": ["x"],
         "intended_tf": {"a": 1}, "scenarios": {}},
    ]
    assert calibrate(junk_pairs)["universe"]["n_judged"] == 3
    assert compare_prior_sets(junk_pairs)["verdict"] == "insufficient_data"
    assert compare_prior_sets(None)["verdict"] == "insufficient_data"
    assert evaluate_records(None)["pairs"] == 0
    assert build_calibration_pairs(None) == []
    assert cycle(None, []) == []
    assert cycle("junk", []) == []
    assert provider_from_state(None, mode="calibrated").in_force == "stated"
    assert classify_outcome(1e308) is None
    assert classify_outcome(HUGE) is None
    assert math.isfinite(calibrate(junk_pairs)["cells"].get(
        "c", {}).get("eff_n", 0))
