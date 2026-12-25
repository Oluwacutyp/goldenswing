"""Judgment round9 slice A audit: degenerate inputs beyond
round8 must fail closed.

Headline shapes: reaction fields stated behind an
"absent" reaction, a TF-agreement aggregate contradicting
the per-TF chart reads it summarises (or an oversized
chart-read container truncating the dissent away), a chart
callback mutating the decision floor after measurement,
SystemExit from a forged frame/chart callback, secret-shaped
text journaling through read notes / SMT / posture, a forged
assessment margin dressed across the creation boundary
within validator tolerance, conviction score rendering
rounded across its bin edge, and restore shapes the keeper
cannot write (extra/secret keys at every level, winner_p
above peak, seq gaps, last_emit before creation, partial
conviction state, orphan children the closed thesis never
had / facing the other way, orphan_close reasons and
pending lineage the keeper never wrote).
"""
import copy
import json

import pytest

from goldenswing.execution import conviction as C
from goldenswing.execution import judgment as J
from goldenswing.execution import judgment_thesis as T

CAND = {"direction": 1, "entry": 3900.0, "stop": 3890.0,
        "targets": [3920.0]}
BULL = {"regime": "up/clean_trend/normal/trend/london"}
TAKE_READS = [("displacement", 1, "x"), ("acceptance", 1, "y")]
SECRET = "SECRET12345"


def _strict(obj):
    return json.dumps(obj, allow_nan=False)


def _verdict(reads, **kw):
    return J.verdict_from_structure(
        J.DecisionStructure(reads=reads, **kw), CAND)


# --------------------------------------- contradictory reaction fields
def test_follow_through_behind_none_displacement_is_honest():
    # Real journal shape (tiebreak lane): the reaction organ
    # measures follow-through on a sub-threshold leg, so
    # "none" displacement + held/failed follow-through is
    # measured evidence, not a contradiction.
    verdict = _verdict(
        [("follow_through", 1, "x"), ("htf_bias", 1, "y")],
        displacement="none", displacement_direction=0,
        follow_through="held", follow_through_direction=1,
        retracement_frac=0.2, bias_d1=1, bias_h4=1)
    assert verdict["decision"] == "take"


@pytest.mark.parametrize("reads,kw", [
    # Acceptance absent but two closes stated.
    (TAKE_READS, {"acceptance": "absent",
                  "acceptance_closes": 2}),
    # Follow-through absent but a retracement stated.
    ([("follow_through", 1, "x"), ("htf_bias", 1, "y")],
     {"follow_through": "absent", "retracement_frac": 0.2,
      "bias_d1": 1, "bias_h4": 1}),
    # Displacement absent but a measured leg stated.
    (TAKE_READS, {"displacement": "absent",
                  "displacement_direction": 1,
                  "displacement_atr": 1.8}),
])
def test_absent_reaction_with_stated_field_never_votes(reads, kw):
    verdict = _verdict(list(reads), **kw)
    assert verdict["decision"] == "abstain"
    _strict(verdict)


def test_absent_reaction_fields_journal_absent():
    struct = J.DecisionStructure(
        reads=list(TAKE_READS), acceptance="absent",
        acceptance_direction=1, acceptance_closes=2,
        follow_through="absent", follow_through_direction=1,
        retracement_frac=0.99)
    record = struct.to_dict()
    assert record["acceptance_closes"] == 0
    assert record["acceptance_direction"] == 0
    assert record["follow_through_direction"] == 0
    assert record["retracement_frac"] is None


# ------------------------------------- TF aggregate vs its chart reads
def test_tf_aggregate_contradicting_chart_reads_never_votes():
    verdict = _verdict(
        [("tf_agreement", 1, "x"), ("displacement", 1, "y")],
        tf_agreement={"majority": 1,
                      "agree": ["D1", "H4", "H1"],
                      "conflict": []},
        chart_reads={"D1": {"bias": -1}, "H4": {"bias": -1},
                     "H1": {"bias": -1}})
    assert verdict["decision"] == "abstain"
    # A dissenting chart read omitted from the aggregate is
    # dissent dropped, not agreement.
    verdict = _verdict(
        [("tf_agreement", 1, "x"), ("displacement", 1, "y")],
        tf_agreement={"majority": 1, "agree": ["H4", "H1"],
                      "conflict": []},
        chart_reads={"D1": {"bias": -1}, "H4": {"bias": 1},
                     "H1": {"bias": 1}})
    assert verdict["decision"] == "abstain"
    # Honest aggregate over honest chart reads still votes.
    verdict = _verdict(
        [("tf_agreement", 1, "x"), ("displacement", 1, "y")],
        tf_agreement={"majority": 1, "agree": ["D1", "H4"],
                      "conflict": ["H1"]},
        chart_reads={"D1": {"bias": 1}, "H4": {"bias": 1},
                     "H1": {"bias": -1}})
    assert verdict["decision"] == "take"


def test_oversized_chart_reads_never_truncate_dissent():
    chart = {f"X{i}": {"bias": 1} for i in range(70)}
    chart["D1"] = {"bias": -1}
    verdict = _verdict(
        [("tf_agreement", 1, "x"), ("displacement", 1, "y")],
        tf_agreement={"majority": 1, "agree": ["D1", "H4"],
                      "conflict": []},
        chart_reads=chart)
    assert verdict["decision"] == "abstain"
    assert verdict["structure"]["chart_reads"] == {}


# ------------------------------------------------ callback TOCTOU
def test_chart_callback_cannot_mutate_decision_floor():
    decision = {"floor_result": {"floor": 10.0, "total": 20.0}}

    class Mutating:
        def to_dict(self):
            decision["floor_result"] = {
                "floor": 999.0, "total": 999.0}
            return {"x": 1}

    reader = {
        "chart_reads": {"D1": Mutating()},
        "tf_agreement": {"majority": 1, "agree": ["D1"],
                         "conflict": []},
        "confluence": {"direction": 1, "score": 2,
                       "pieces": ["ob", "fvg"], "against": []}}
    verdict = J.evaluate_judgment(
        candidate=CAND, decision=decision, evidence={},
        context={}, reader=reader)
    assert verdict["floor_result"] == {
        "floor": 10.0, "total": 20.0}


def test_store_callback_cannot_mutate_adopt_event():
    keeper = T.ThesisKeeper()
    keeper.update(T.assess_market(context=BULL, flow={}),
                  ts=1_000_000.0)

    class EvilStore:
        def save(self, state):
            keeper.active["id"] = "thesis-99"
            keeper.active["children"][0]["entry"] = 3800.0

    keeper.store = EvilStore()
    event = keeper.adopt_child(CAND, "ob", ts=1_000_100.0)
    assert event["thesis_id"] == "thesis-1"
    assert event["child"]["entry"] == 3900.0


# ------------------------------------------------------- BaseException
def test_system_exit_callback_is_absent_evidence():
    class Boom:
        def to_dict(self):
            raise SystemExit("boom")

    struct = J.DecisionStructure(
        reads=list(TAKE_READS), chart_reads={"D1": Boom()})
    assert struct.to_dict()["chart_reads"] == {}

    class Frame:
        def tail(self, _n):
            return self

        def iterrows(self):
            raise SystemExit("boom")

    measured = J.measure_decision_structure(
        candidate=CAND, evidence={}, context={},
        frames={"M15": Frame()}, entry_tf="M15")
    assert measured.bars == []
    assert measured.displacement == "absent"


def test_keyboard_interrupt_still_propagates():
    class Boom:
        def to_dict(self):
            raise KeyboardInterrupt

    struct = J.DecisionStructure(chart_reads={"D1": Boom()})
    with pytest.raises(KeyboardInterrupt):
        struct.to_dict()


# ------------------------------------------------------------ secrets
@pytest.mark.parametrize("text", [
    f"api_key={SECRET}", f"api-key: {SECRET}",
    f"Bearer {SECRET}", f"password={SECRET}",
    f"token: {SECRET}", f"sk-{SECRET}SECRET",
])
def test_secret_text_never_journals(text):
    verdict = _verdict([("displacement", 1, text),
                        ("acceptance", 1, "y")])
    assert SECRET not in _strict(verdict)
    assessment = T.assess_market(
        context={"smt": f"divergence {text}"}, flow={})
    assert SECRET not in _strict(assessment)
    assert T._valid_assessment(assessment)
    result = C.ConvictionResult(
        f"api_key={SECRET}", 90.0, 0.99, 1.9, "Q4", 670,
        f"calibrated token={SECRET}")
    assert SECRET not in _strict(result.as_dict())


# ------------------------------------------------- boundary dressing
def test_forged_margin_cannot_dress_across_creation_boundary():
    # Honest margin 0.0796 < min_margin 0.08: no thesis.
    flow = {"evaluated_long": 1, "evaluated_short": 9,
            "qualified_long": 0, "qualified_short": 0}
    honest = T.assess_market(context={}, flow=flow)
    assert honest["margin"] < 0.08
    forged = copy.deepcopy(honest)
    forged["margin"] = round(honest["margin"] + 0.001, 4)
    keeper = T.ThesisKeeper()
    assert keeper.update(forged, ts=1_000_000.0) == []
    assert keeper.active is None
    # The honest bullish assessment still creates.
    keeper = T.ThesisKeeper()
    events = keeper.update(
        T.assess_market(context=BULL, flow={}),
        ts=1_000_000.0, candidate=CAND, playbook="ob")
    assert events[0]["event"] == "thesis_created"


def test_conviction_rendering_never_rounds_across_bin_edge():
    below = C.calibrated_conviction(
        "inversion", 36.9799999, mode="calibrated")
    assert below.bin_label == "Q1"
    assert below.as_dict()["score"] < 36.98
    at = C.calibrated_conviction(
        "inversion", 36.98, mode="calibrated")
    assert at.bin_label == "Q2"
    assert at.as_dict()["score"] == pytest.approx(36.98)
    top = C.calibrated_conviction(
        "inversion", 99.9999, mode="calibrated")
    assert top.as_dict()["score"] < 100.0


# ------------------------------------------------------------- restore
def _keeper_snapshot():
    keeper = T.ThesisKeeper()
    keeper.update(T.assess_market(context=BULL, flow={}),
                  ts=1_000_000.0, candidate=CAND, playbook="ob")
    return keeper.snapshot()


def _closed_snapshot():
    keeper = T.ThesisKeeper()
    keeper.update(T.assess_market(context=BULL, flow={}),
                  ts=1_000_000.0, candidate=CAND, playbook="ob")
    keeper.update(
        T.assess_market(
            context={"regime": "sideways/range/normal/range/london"},
            flow={}),
        ts=1_000_100.0, price=3880.0)
    assert keeper.active is None
    return keeper.snapshot()


@pytest.mark.parametrize("mutate", [
    lambda b: b.update(api_key=SECRET),
    lambda b: b.update(kind="evil"),
    lambda b: b.update(version=99),
    lambda b: b["active"].update(api_key=SECRET),
    lambda b: b["active"]["children"][0].update(api_key=SECRET),
    lambda b: b["active"]["plan"].update(api_key=SECRET),
    lambda b: b["active"]["standing"].update(api_key=SECRET),
    lambda b: b["active"].update(age_h={"api_key": SECRET}),
    lambda b: b["active"].update(age_h=99999.0),
    lambda b: b["active"].update(winner_p=0.79),
    lambda b: b.update(seq=999),
    lambda b: b.update(seq=1.0),
    lambda b: b.update(last_emit=0.0),
    lambda b: b["active"].update(conviction=0.99),
    lambda b: b["active"].update(direction=1.0),
    lambda b: b["active"].update(range_challenges={"x": SECRET}),
    lambda b: b["active"].update(
        conviction_weights={"weights": {f"api_key={SECRET}": 1.0},
                            "outcomes": 3}),
    lambda b: b["active"].update(revisions=[{
        "version": 1, "ts": 1_000_000.0, "kind": "recovered",
        "api_key": SECRET}]),
])
def test_restore_refuses_unwritable_state(mutate):
    bad = copy.deepcopy(_keeper_snapshot())
    mutate(bad)
    with pytest.raises(T.ThesisStateError) as exc:
        T.ThesisKeeper().restore(bad)
    assert SECRET not in str(exc.value)


@pytest.mark.parametrize("mutate", [
    # Orphan the closed thesis never had.
    lambda b: b["last_orphans"][0].update(
        entry=3800.0, stop=3790.0, targets=[3820.0]),
    # Orphan facing the other way.
    lambda b: b["last_orphans"][0].update(
        direction=-1, stop=3910.0, targets=[3880.0]),
    lambda b: b["orphan_close"].update(
        reason=f"api_key={SECRET}"),
    lambda b: b["orphan_close"].update(api_key=SECRET),
    # Pending lineage only follows a supersede.
    lambda b: b.update(pending_supersedes="thesis-1"),
])
def test_restore_refuses_forged_orphans(mutate):
    bad = copy.deepcopy(_closed_snapshot())
    mutate(bad)
    with pytest.raises(T.ThesisStateError) as exc:
        T.ThesisKeeper().restore(bad)
    assert SECRET not in str(exc.value)


def test_honest_snapshots_still_restore():
    for snapshot in (_keeper_snapshot(), _closed_snapshot()):
        keeper = T.ThesisKeeper()
        summary = keeper.restore(copy.deepcopy(snapshot))
        assert summary["seq"] == 1
    keeper = T.ThesisKeeper()
    keeper.restore(_closed_snapshot())
    gate = keeper.gate_check(
        playbook="ob", direction=1, entry=3900.0, atr=5.0,
        ts=1_000_200.0)
    assert gate["verdict"] == "orphaned"


# ------------------------------------------------- type dress / containers
def test_decimal_fraction_generator_never_mint():
    from decimal import Decimal
    from fractions import Fraction
    for value in (Decimal(1), Fraction(1, 1)):
        verdict = J.verdict_from_structure(
            J.DecisionStructure(reads=list(TAKE_READS)),
            {"direction": value, "entry": 3900.0,
             "stop": 3890.0})
        assert verdict["decision"] == "abstain"
        # judgment14b moved pin: an exact Fraction score
        # calibrates at its exact bin (hair-safe); Decimal
        # dress still never mints.
        result = C.calibrated_conviction(
            "inversion", value * 90, mode="calibrated")
        if isinstance(value, Fraction):
            assert result is not None
            assert result.bin_label == "Q4"
        else:
            assert result is None
    verdict = J.verdict_from_structure(
        J.DecisionStructure(
            reads=(r for r in TAKE_READS)), CAND)
    assert verdict["decision"] == "abstain"
    # Oversized read container: no truncated vote.
    reads = list(TAKE_READS) + [
        ("htf_bias", -1, "d")] * 300
    assert _verdict(reads)["decision"] == "abstain"


# -------------------------------------------------------------- composed
def test_composed_honest_take_and_degenerate_abstains():
    verdict = _verdict(
        [("displacement", 1, "x"), ("acceptance", 1, "y"),
         ("tf_agreement", 1, "z")],
        displacement="strong", displacement_direction=1,
        displacement_atr=1.8, acceptance="accepted",
        acceptance_direction=1, acceptance_closes=2,
        tf_agreement={"majority": 1, "agree": ["D1", "H4"],
                      "conflict": ["H1"]},
        chart_reads={"D1": {"bias": 1}, "H4": {"bias": 1},
                     "H1": {"bias": -1}},
        entry_level=3900.0, stop_level=3890.0,
        target_level=3920.0)
    assert verdict["decision"] == "take"
    assert verdict["expected_r"] == pytest.approx(2.0)
    _strict(verdict)

    degenerate = _verdict(
        [("follow_through", 1, "x"), ("tf_agreement", 1, "y")],
        displacement="weak", displacement_direction=1,
        displacement_atr=1.2, follow_through="held",
        follow_through_direction=1, retracement_frac=0.2,
        tf_agreement={"majority": 1, "agree": ["D1", "H4"],
                      "conflict": []},
        chart_reads={"D1": {"bias": -1}, "H4": {"bias": -1}})
    assert degenerate["decision"] == "abstain"

    keeper = T.ThesisKeeper()
    events = keeper.update(
        T.assess_market(context=BULL, flow={}),
        ts=1_000_000.0, candidate=CAND, playbook="ob")
    assert events[0]["event"] == "thesis_created"
    restored = T.ThesisKeeper()
    restored.restore(keeper.snapshot())
    assert restored.active["id"] == "thesis-1"
    _strict(events)
