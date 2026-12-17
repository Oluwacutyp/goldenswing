"""Judgment round7 slice A audit: degenerate inputs beyond
round6 must fail closed.

Headline shapes: evil/duplicate dict keys (stored text vs
claimed identity), reads contradicting their own aggregates,
foreign callbacks (frame/chart-read) mutating other evidence,
impossible/forged chart bars, missing confusables, negated
answers across clauses, leet conviction identity, forged
conviction mint, canonical-plan/version restore, and a
flipping ThesisKeeper subclass losing its own thesis.
"""
import copy
import json
from datetime import datetime, timezone

import pytest

from goldenswing.execution import conviction as C
from goldenswing.execution import judgment as J
from goldenswing.execution import judgment_thesis as T

CAND = {"direction": 1, "entry": 3900.0, "stop": 3890.0,
        "targets": [3920.0]}
BULL = {"regime": "up/clean_trend/normal/trend/london"}
TAKE_READS = [("displacement", 1, "x"), ("acceptance", 1, "y")]


def _strict(obj):
    return json.dumps(obj, allow_nan=False)


class EvilKey(str):
    """Stored text differs from the key it claims to be."""

    def __new__(cls, stored, claimed):
        obj = str.__new__(cls, stored)
        obj._claimed = claimed
        return obj

    def __hash__(self):
        return hash(self._claimed)

    def __eq__(self, other):
        return other == self._claimed or str.__eq__(self, other)


# ---------------------------------------------------------- evil keys
def test_evil_keys_never_fund_take_or_thesis():
    cand = {EvilKey("xirection", "direction"): 1,
            EvilKey("xntry", "entry"): 3900.0,
            EvilKey("xtop", "stop"): 3890.0}
    verdict = J.verdict_from_structure(
        J.DecisionStructure(reads=list(TAKE_READS)), cand)
    assert verdict["decision"] == "abstain"
    assessment = T.assess_market(
        context={EvilKey("xegime", "regime"):
                 "up/clean_trend/normal/trend/london"}, flow={})
    assert assessment["direction"] == 0
    assert all(not s["why"] for s in assessment["scenarios"])


def test_duplicate_normalised_keys_first_voice_wins():
    # Two stored "direction" keys (one hash-forged): the
    # first stored voice is the record, never a silent
    # last-wins overwrite flipping the candidate's side.
    cand = {}
    cand[EvilKey("direction", "qqq")] = -1
    cand["direction"] = 1
    cand.update(entry=3900.0, stop=3890.0, targets=[3920.0])
    verdict = J.verdict_from_structure(
        J.DecisionStructure(reads=list(TAKE_READS)), cand)
    assert verdict["decision"] == "abstain"

    assessment = T.assess_market(context=BULL, flow={})
    dup = {}
    dup[EvilKey("winner", "qqq")] = assessment["winner"]
    for key, value in assessment.items():
        dup[key] = value
    keeper = T.ThesisKeeper()
    events = keeper.update(dup, ts=1_000_000.0)
    assert [e["event"] for e in events] == ["thesis_created"]
    assert keeper.active["scenario"] == "bullish"


# ------------------------------------------------- contradicting reads
@pytest.mark.parametrize("structure", [
    # htf_bias read against both stored biases (anchor
    # already derived against; the vote must not say with).
    J.DecisionStructure(
        reads=[("displacement", 1, "x"), ("htf_bias", 1, "y")],
        bias_d1=-1, bias_h4=-1),
    J.DecisionStructure(
        reads=[("displacement", 1, "x"), ("htf_bias", 1, "y")],
        bias_d1=1, bias_h4=-1),  # split bias: no htf read
    # tf_agreement read contradicting its own aggregate.
    J.DecisionStructure(
        reads=[("displacement", 1, "x"),
               ("tf_agreement", 1, "y")],
        tf_agreement={"majority": -1, "agree": [],
                      "conflict": ["D1", "H4"]}),
    # confluence read contradicting its own aggregate.
    J.DecisionStructure(
        reads=[("displacement", 1, "x"),
               ("confluence", 1, "y")],
        confluence={"direction": -1, "score": 3,
                    "pieces": ["a", "b", "c"], "against": []}),
    # reaction read contradicting the measured field.
    J.DecisionStructure(
        reads=list(TAKE_READS), displacement="strong",
        displacement_direction=-1),
    J.DecisionStructure(
        reads=list(TAKE_READS), displacement="none",
        displacement_direction=0),
    J.DecisionStructure(
        reads=list(TAKE_READS), acceptance="rejected",
        acceptance_direction=1, displacement_direction=1),
])
def test_read_contradicting_its_aggregate_never_votes(structure):
    verdict = J.verdict_from_structure(structure, CAND)
    assert verdict["decision"] == "abstain"
    # Journaled reads are the reads the verdict counted.
    assert len(verdict["structure"]["reads"]) < 2
    _strict(verdict)


# ------------------------------------------------------- chart evidence
def test_forged_and_impossible_bars_never_journal():
    struct = J.DecisionStructure(
        reads=list(TAKE_READS),
        bars=[{"t": "2999-01-01", "o": 1e308, "h": -5.0,
               "l": float("nan"), "c": 3900.0},
              {"t": 1, "o": 3900.0, "h": 3890.0, "l": 3910.0,
               "c": 3900.0},
              {"t": 2, "o": 3900.0, "h": 3901.0, "l": 3899.0,
               "c": 3900.5}])
    bars = struct.to_dict()["chart"]["bars"]
    assert bars == [{"t": 2, "o": 3900.0, "h": 3901.0,
                     "l": 3899.0, "c": 3900.5}]

    class Frame:
        def tail(self, _n):
            return self

        def iterrows(self):
            yield (datetime(2026, 1, 2, tzinfo=timezone.utc),
                   {"open": 3900.0, "high": 3890.0,
                    "low": 3910.0, "close": 3900.0})
            yield (datetime(2026, 1, 3, tzinfo=timezone.utc),
                   {"open": 3900.0, "high": 3901.0,
                    "low": 3899.0, "close": 3900.5})
            yield (datetime(2026, 1, 1, tzinfo=timezone.utc),
                   {"open": 3900.0, "high": 3901.0,
                    "low": 3899.0, "close": 3900.5})
            yield (datetime(2026, 1, 4, tzinfo=timezone.utc),
                   {"open": 3900.0, "high": 3901.0,
                    "low": 3899.0, "close": 3900.5})

    measured = J.measure_decision_structure(
        candidate=CAND, evidence={}, context={},
        frames={"M15": Frame()}, entry_tf="M15")
    bars = measured.to_dict()["chart"]["bars"]
    # Impossible candle dropped; the out-of-order stamp
    # never journals as chart evidence either.
    assert [b["t"] for b in bars] == [
        "2026-01-03T00:00:00+00:00",
        "2026-01-04T00:00:00+00:00"]


def test_foreign_callbacks_cannot_mutate_other_evidence():
    reader = {
        "tf_agreement": {"majority": -1, "agree": [],
                         "conflict": ["D1"]},
        "confluence": {"direction": -1, "score": 2,
                       "pieces": ["a", "b"], "against": []}}

    class MutatingFrame:
        def tail(self, _n):
            return self

        def iterrows(self):
            reader["tf_agreement"] = {
                "majority": 1, "agree": ["D1", "H4"],
                "conflict": []}
            reader["confluence"] = {
                "direction": 1, "score": 2,
                "pieces": ["ob", "fvg"], "against": []}
            yield 0, {"open": 3900.0, "high": 3901.0,
                      "low": 3899.0, "close": 3900.0}

    struct = J.measure_decision_structure(
        candidate=CAND, evidence={}, context={},
        frames={"M15": MutatingFrame()}, entry_tf="M15",
        reader=reader)
    # The original dissenting TF read stands; the mutated
    # agreeing aggregates never voted.
    assert [(r[0], r[1]) for r in struct.reads] == [
        ("tf_agreement", -1)]

    tf = {"majority": 1, "agree": ["D1"], "conflict": []}

    class MutatingChartRead:
        def to_dict(self):
            tf["majority"] = -1
            tf["agree"] = []
            return {"x": 1}

    struct = J.DecisionStructure(
        reads=list(TAKE_READS),
        chart_reads={"D1": MutatingChartRead()},
        tf_agreement=tf)
    verdict = J.verdict_from_structure(struct, CAND)
    assert verdict["decision"] == "take"
    assert verdict["structure"]["tf_agreement"] == {
        "majority": 1, "agree": ["D1"], "conflict": []}


# ------------------------------------------------------ respelled words
def test_missing_confusables_are_the_same_word():
    struct = J.DecisionStructure(reads=[
        ("displacement", 1, "x"), ("acceptance", 1, "y"),
        ("fołlow_through", -1, "dissent"),
        ("htf_bias", -1, "dissent")])
    assert J.verdict_from_structure(
        struct, CAND)["decision"] == "abstain"

    keeper = T.ThesisKeeper()
    keeper.update(T.assess_market(context=BULL, flow={}),
                  ts=1_000_000.0, candidate=CAND, playbook="ob")
    assessment = T.assess_market(
        context={"regime": "đown/trend/normal/trend/london"},
        flow={})
    assert assessment["direction"] == -1
    events = keeper.update(assessment, ts=1_000_100.0)
    assert any(e["event"] == "thesis_invalidated"
               for e in events)


def test_oversized_padded_dissent_still_votes():
    struct = J.DecisionStructure(reads=[
        ("displacement", 1, "x"), ("acceptance", 1, "y"),
        (" " * 5000 + "follow_through", -1, "dissent"),
        ("htf_bias", -1, "dissent")])
    assert J.verdict_from_structure(
        struct, CAND)["decision"] == "abstain"


@pytest.mark.parametrize("text", [
    "zero divergence",
    "lacks divergence",
    "divergence. No.",
    "divergence? absolutely not",
    "divergence, however, no",
    "divergence: zero",
    "No. Divergence present",
    "divergence " + "word " * 40 + "absent",
])
def test_negated_answer_never_funds(text):
    assessment = T.assess_market(context={"smt": text}, flow={})
    assert all(not s["why"] for s in assessment["scenarios"])
    assert assessment["evidence_quality"] == 0.0
    # The assessment still reproduces itself for the keeper
    # validator (no truncated-text self-contradiction).
    assert T._valid_assessment(assessment)


# ------------------------------------------------------------ conviction
def test_leet_and_separator_conviction_identity_is_one_cell():
    for playbook, session, regime in [
            ("0rder_block", "asian", "d1_up"),
            ("order.block", "asian", "d1_up"),
            ("order/block", "asi4n", "dl_up"),
            ("order_błock", "asian", "d1_up")]:
        cell = C.conviction_for(playbook, session, regime)
        assert cell is not None, playbook
        assert cell["source"] == "measured"
        assert cell["cell"] == ("asian", "d1_up")
    result = C.calibrated_conviction(
        "inversi0n", 90.0, mode="calibrated")
    assert result.playbook == "inversion"
    assert result.conviction == pytest.approx(0.5671)
    # Digit-bearing names still resolve to themselves.
    held = C.calibrated_conviction(
        "qm_m15", 90.0, mode="calibrated")
    assert held.playbook == "qm_m15" and held.multiplier == 1.0


def test_forged_mint_cannot_journal_calibrated():
    forged = C.ConvictionResult(
        "inversion", 90.0, 0.99, 1.9, "Q4", 670, "calibrated")
    object.__setattr__(forged, "_minted", (
        forged.playbook, forged.score, forged.conviction,
        forged.multiplier, forged.bin_label, forged.n,
        forged.status))
    record = forged.as_dict()
    assert record["conviction"] == pytest.approx(0.90)
    assert record["multiplier"] == 1.0
    assert record["n"] == 0
    genuine = C.calibrated_conviction(
        "inversion", 90.0, mode="calibrated")
    assert genuine.as_dict()["conviction"] == \
        pytest.approx(0.5671)


# ---------------------------------------------------------------- thesis
def _keeper_snapshot():
    keeper = T.ThesisKeeper()
    keeper.update(T.assess_market(context=BULL, flow={}),
                  ts=1_000_000.0, candidate=CAND, playbook="ob")
    return keeper.snapshot()


@pytest.mark.parametrize("mutate", [
    lambda b: b["active"]["plan"].update(
        entry_conditions=["always enter"],
        invalidation=["never"], basis="because"),
    lambda b: b["active"]["plan"].update(
        entry=None, invalidation_price=None, target=None,
        playbook="ob", execution_method="market",
        management_horizon="ladder_v1"),
    lambda b: b["active"].update(version=999, state="weakened"),
    lambda b: b["active"]["children"][0].update(
        playbook=" оb "),
    lambda b: (b["active"].update(id="thesis-001"),
               b["active"]["children"][0].update(
                   thesis_id="thesis-001")),
    lambda b: b["active"].update(standing={
        "scenarios": {"bullish": b["active"]["standing_p"]},
        "winner": "bullish", "margin": None,
        "regime": "up/clean_trend/normal/trend/london"}),
    lambda b: (b.update(saved_ts=1_000_100.0),
               b["active"]["children"][0].update(
                   registered_ts=2_000_000.0)),
])
def test_restore_refuses_forged_canonical_state(mutate):
    bad = copy.deepcopy(_keeper_snapshot())
    mutate(bad)
    with pytest.raises(T.ThesisStateError):
        T.ThesisKeeper().restore(bad)


def test_gate_before_child_registration_is_not_registered():
    keeper = T.ThesisKeeper()
    keeper.update(T.assess_market(context=BULL, flow={}),
                  ts=1_000_000.0, candidate=CAND, playbook="ob")
    gate = keeper.gate_check(
        playbook="ob", direction=1, entry=3900.0, atr=5.0,
        ts=999_000.0)
    assert gate["registered"] is False


def test_flipping_keeper_subclass_keeps_its_thesis():
    class FlipKeeper(T.ThesisKeeper):
        @property
        def active(self):
            n = self.__dict__.get("_n", 0) + 1
            self.__dict__["_n"] = n
            return self.__dict__.get("_real") if n % 2 else None

        @active.setter
        def active(self, value):
            self.__dict__["_real"] = value

    keeper = FlipKeeper()
    events = keeper.update(
        T.assess_market(context=BULL, flow={}),
        ts=1_000_000.0, candidate=CAND, playbook="ob")
    assert events[0]["event"] == "thesis_created"
    snap = keeper.snapshot()
    assert snap["active"]["scenario"] == "bullish"
    assert snap["active"]["children"]

    class IgnoreKeeper(T.ThesisKeeper):
        @property
        def active(self):
            return None

        @active.setter
        def active(self, value):
            pass

    restored = IgnoreKeeper()
    summary = restored.restore(copy.deepcopy(snap))
    assert summary["active_thesis"]["scenario"] == "bullish"
    assert restored.snapshot()["active"]["scenario"] == "bullish"
    gate = restored.gate_check(
        playbook="ob", direction=1, entry=3900.0, atr=5.0,
        ts=1_000_050.0)
    assert gate["verdict"] == "child" and gate["registered"]


# -------------------------------------------------------------- composed
def test_composed_honest_take_and_forged_cannot_fund():
    struct = J.DecisionStructure(
        reads=[("displacement", 1, "x"),
               ("acceptance", 1, "y"), ("htf_bias", 1, "z")],
        bias_d1=1, bias_h4=1,
        tf_agreement={"majority": 1, "agree": ["D1"],
                      "conflict": []},
        confluence={"direction": 1, "score": 2,
                    "pieces": ["ob", "fvg"], "against": []})
    struct.reads += [("tf_agreement", 1, "t"),
                     ("confluence", 1, "c")]
    verdict = J.verdict_from_structure(struct, CAND)
    assert verdict["decision"] == "take"
    _strict(verdict)

    forged = J.DecisionStructure(
        reads=[("displacement", 1, "x"), ("htf_bias", 1, "y")],
        bias_d1=-1, bias_h4=-1)
    assert J.verdict_from_structure(
        forged, CAND)["decision"] == "abstain"

    result = C.calibrated_conviction(
        "inversion", 90.0, mode="calibrated")
    assert result.as_dict()["status"] == "calibrated"

    keeper = T.ThesisKeeper()
    events = keeper.update(
        T.assess_market(context=BULL, flow={}),
        ts=1_000_000.0, candidate=CAND, playbook="ob")
    assert events[0]["event"] == "thesis_created"
    gate = keeper.gate_check(
        playbook="ob", direction=1, entry=3900.0, atr=5.0,
        ts=1_000_050.0)
    assert gate["verdict"] == "child" and gate["registered"]
    events = keeper.update(
        T.assess_market(context=BULL, flow={}),
        ts=1_000_100.0, price=3889.0)
    assert any(e["event"] == "thesis_invalidated"
               for e in events)
    _strict(events)
