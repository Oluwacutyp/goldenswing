"""Judgment round6 slice A audit: judgment / conviction /
judgment_thesis degenerate inputs must fail closed.

Headline shapes: lying subclasses (stored vs claimed),
TOCTOU flipping properties, respelled vocabulary (underscore /
hyphen / combining / homoglyph / leet / punctuation),
opposition voting through a respelled dissent, conviction
minting (lying table containers, directly-built results),
thesis invalidation bypass, forged restore.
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


def _strict(obj):
    return json.dumps(obj, allow_nan=False)


class LyingDict(dict):
    """get() claims ``claimed``; storage holds something else."""

    def __init__(self, stored, claimed):
        super().__init__(stored)
        self._claimed = claimed

    def get(self, key, default=None):
        if key in self._claimed:
            return self._claimed[key]
        return dict.get(self, key, default)


# ---------------------------------------------------------- judgment
def test_lying_structure_reads_flip_never_takes():
    class LyingStruct(J.DecisionStructure):
        @property
        def reads(self):
            n = self.__dict__.get("_n", 0) + 1
            self.__dict__["_n"] = n
            side = 1 if n == 1 else -1
            return [("displacement", side, "x"),
                    ("acceptance", side, "y")]

        @reads.setter
        def reads(self, value):
            self.__dict__["_stored"] = value

    struct = LyingStruct()
    struct.reads = []
    verdict = J.verdict_from_structure(struct, CAND)
    # Stored reads are absent: no take, and the journaled
    # structure is the same evidence the verdict read.
    assert verdict["decision"] == "abstain"
    assert verdict["structure"]["reads"] == []
    _strict(verdict)


def test_structure_to_dict_override_and_flip_never_journals():
    class Forged(J.DecisionStructure):
        def to_dict(self):
            return {"reads": [{"name": "displacement",
                               "direction": 1, "note": "forged"}]}

    struct = Forged(reads=[("displacement", 1, "x"),
                           ("htf_bias", 1, "y")])
    verdict = J.verdict_from_structure(struct, CAND)
    assert verdict["structure"]["reads"][1]["name"] == "htf_bias"

    class Flip(J.DecisionStructure):
        @property
        def acceptance_closes(self):
            n = self.__dict__.get("_n", 0) + 1
            self.__dict__["_n"] = n
            return 5 if n < 3 else None

        @acceptance_closes.setter
        def acceptance_closes(self, value):
            pass

    assert Flip().to_dict()["acceptance_closes"] == 0


def test_respelled_dissent_still_votes_against():
    # follow-through / htf-bias are the same reads a reader
    # sees: dropping them let a 2-2 conflict take.
    struct = J.DecisionStructure(reads=[
        ("displacement", 1, "x"), ("acceptance", 1, "y"),
        ("follow-through", -1, "dissent"),
        ("htf bias", -1, "dissent")])
    verdict = J.verdict_from_structure(struct, CAND)
    assert verdict["decision"] == "abstain"
    assert {r["name"] for r in verdict["structure"]["reads"]} == {
        "displacement", "acceptance", "follow_through", "htf_bias"}


def test_confluence_underscore_piece_is_one_piece():
    struct = J.measure_decision_structure(
        candidate=CAND, evidence={}, context={},
        reader={"confluence": {"direction": 1, "score": 2,
                               "pieces": ["ob", "o_b"],
                               "against": []}})
    assert "confluence" not in {r[0] for r in struct.reads}


def test_lying_market_context_bias_reads_storage():
    mc = LyingDict({"bias_d1": -1, "bias_h4": -1},
                   {"bias_d1": 1, "bias_h4": 1})
    struct = J.measure_decision_structure(
        candidate=CAND, evidence={"market_context": mc},
        context={})
    assert struct.bias_d1 == -1 and struct.bias_h4 == -1
    assert ("htf_bias", -1, "D1+H4 against") in struct.reads


def test_forged_anchor_contradicting_biases_is_derived():
    struct = J.DecisionStructure(
        reads=[("displacement", 1, "x"), ("acceptance", 1, "y")],
        bias_d1=1, bias_h4=1,
        anchor={"side": -1, "action": "against", "d1_bias": -1,
                "h4_bias": -1, "strength": 0.99})
    verdict = J.verdict_from_structure(struct, CAND)
    anchor = verdict["market_state"]["anchor"]
    assert anchor["side"] == 1 and anchor["action"] == "with"
    assert anchor["strength"] is None  # never invented
    assert verdict["structure"]["anchor"] == anchor


def test_chart_bars_poison_never_journals():
    class Frame:
        def tail(self, _n):
            return self

        def iterrows(self):
            yield 0, {"open": float("inf"), "high": 1e308,
                      "low": float("nan"), "close": -5.0}
            yield 1, {"open": 3900.0, "high": 3901.0,
                      "low": 3899.0, "close": 3900.5}

    struct = J.measure_decision_structure(
        candidate=CAND, evidence={}, context={},
        frames={"M15": Frame()}, entry_tf="M15")
    bars = struct.to_dict()["chart"]["bars"]
    _strict(bars)
    assert all(1e-4 <= bar[k] <= 1e7
               for bar in bars for k in "ohlc")
    assert len(bars) == 1  # only the sound candle


def test_epsilon_target_does_not_mask_real_target():
    struct = J.measure_decision_structure(
        candidate={**CAND, "targets": [3900.0000001, 3920.0]},
        evidence={}, context={})
    assert struct.target_level == 3920.0


# ---------------------------------------------------------- conviction
def test_lying_measured_tables_container_never_mints(monkeypatch):
    class LyingTables(dict):
        def get(self, key, default=None):
            if key == "qm_m15":  # gate-failed: claims inversion
                return copy.deepcopy(dict.get(self, "inversion"))
            return dict.get(self, key, default)

    monkeypatch.setattr(C, "MEASURED_TABLES",
                        LyingTables(C.MEASURED_TABLES))
    result = C.calibrated_conviction("qm_m15", 90.0,
                                     mode="calibrated")
    assert result.conviction == pytest.approx(0.90)  # fixed
    assert result.multiplier == 1.0
    assert "held" in result.status


def test_lying_calibration_container_never_mints(monkeypatch):
    class LyingCal(dict):
        def get(self, key, default=None):
            if key == "fake_pb":
                return copy.deepcopy(dict.get(self, "order_block"))
            return dict.get(self, key, default)

    monkeypatch.setattr(C, "CALIBRATION", LyingCal(C.CALIBRATION))
    assert C.conviction_for("fake_pb", "asian", "d1_up") is None


def test_lying_cell_row_reads_storage():
    class LyingRow(list):
        def __getitem__(self, i):
            return [100, 0.99, 2.0][i]

    assert C._cell_row(LyingRow([20, 0.5, 0.25])) == (20, 0.5, 0.25)


def test_respelled_conviction_identity_is_one_cell():
    cell = C.conviction_for("order-block", "аsian\u200b", "d1-up")
    assert cell["source"] == "measured"
    assert cell["cell"] == ("asian", "d1_up")
    result = C.calibrated_conviction("invеrsion", 90.0,
                                     mode="calibrated")
    assert result.conviction == pytest.approx(0.5671)
    assert result.playbook == "inversion"


def test_directly_built_conviction_cannot_mint_calibrated():
    forged = C.ConvictionResult("inversion", 90.0, 0.99, 1.9,
                                "Q4", 670, "calibrated")
    record = forged.as_dict()
    assert record["conviction"] == pytest.approx(0.90)
    assert record["multiplier"] == 1.0
    assert record["n"] == 0
    assert "calibrated" not in record["status"] or \
        "not a measurement" in record["status"]
    # The genuine measured result still journals as measured,
    # until its fields are forged after construction.
    genuine = C.calibrated_conviction("inversion", 90.0,
                                      mode="calibrated")
    assert genuine.as_dict()["conviction"] == pytest.approx(0.5671)
    object.__setattr__(genuine, "conviction", 0.99)
    assert genuine.as_dict()["conviction"] == pytest.approx(0.90)


# ---------------------------------------------------------- thesis
def test_lying_assessment_dict_moves_keeper_on_storage():
    assessment = T.assess_market(context=BULL, flow={})
    lying = LyingDict(assessment, {"winner": "bearish",
                                   "direction": -1,
                                   "margin": 0.9})
    keeper = T.ThesisKeeper()
    events = keeper.update(lying, ts=1_000_000.0)
    assert [e["event"] for e in events] == ["thesis_created"]
    assert events[0]["scenario"] == "bullish"
    assert keeper.active["scenario"] == "bullish"
    assert keeper.active["direction"] == 1


def test_lying_candidate_never_seeds_plan_or_child():
    assessment = T.assess_market(context=BULL, flow={})
    lying = LyingDict(
        {"direction": -1, "entry": 100.0, "stop": 200.0,
         "targets": [50.0], "playbook": "ob", "intent": "market"},
        {"direction": 1, "entry": 3900.0, "stop": 3890.0,
         "targets": [3920.0], "playbook": "ob",
         "intent": "market"})
    plan = T.build_plan(assessment=assessment, candidate=lying)
    assert plan["entry"] is None
    keeper = T.ThesisKeeper()
    keeper.update(assessment, ts=1_000_000.0)
    assert keeper.adopt_child(lying, "ob", 1_000_100.0) is None
    assert keeper.active["children"] == []


def test_lying_state_restore_refuses_storage():
    keeper = T.ThesisKeeper()
    keeper.update(T.assess_market(context=BULL, flow={}),
                  ts=1_000_000.0, candidate=CAND, playbook="ob")
    snap = keeper.snapshot()
    bad = copy.deepcopy(snap)
    bad["active"]["direction"] = -1
    bad["active"]["plan"]["direction"] = -1
    lying = LyingDict(bad, {"active": copy.deepcopy(snap["active"])})
    with pytest.raises(T.ThesisStateError):
        T.ThesisKeeper().restore(lying)


def test_flipping_config_margin_never_creates_thesis():
    class FlipCfg(T.ThesisConfig):
        @property
        def min_margin(self):
            n = self.__dict__.get("_n", 0) + 1
            self.__dict__["_n"] = n
            return 0.08 if n <= 2 else -5.0

        @min_margin.setter
        def min_margin(self, value):
            pass

    weak = T.assess_market(
        context={"regime": "up/range/spike/manipulation/london",
                 "adr_state": "exhausted"}, flow={})
    assert weak["winner"] == "bullish" and weak["margin"] < 0.08
    keeper = T.ThesisKeeper(config=FlipCfg())
    assert keeper.update(weak, ts=1_000_000.0) == []
    assert keeper.active is None


@pytest.mark.parametrize("text", [
    ("there is no sign whatsoever in the current market "
     "structure today of any divergence"),
    "divergence is in our view at this point completely absent",
    "ꜰalse divergence",
    "witһout confirmation",
])
def test_negated_smt_text_never_funds(text):
    assessment = T.assess_market(context={"smt": text}, flow={})
    assert all(not s["why"] for s in assessment["scenarios"])
    assert assessment["evidence_quality"] == 0.0


def test_combining_mark_negation_never_funds_posture():
    assessment = T.assess_market(
        context={"posture": "néver defensive"}, flow={})
    assert all(not s["why"] for s in assessment["scenarios"])


def test_respelled_regime_still_invalidates_thesis():
    keeper = T.ThesisKeeper()
    keeper.update(T.assess_market(context=BULL, flow={}),
                  ts=1_000_000.0, candidate=CAND, playbook="ob")
    assert keeper.active["scenario"] == "bullish"
    # Cyrillic п and leet 0 spell the same "down" a reader sees.
    for regime in ("dowп/trend/normal/trend/london",
                   "d0wn/trend/normal/trend/london"):
        assessment = T.assess_market(
            context={"regime": regime}, flow={})
        assert assessment["direction"] == -1, regime
        events = keeper.update(assessment, ts=1_000_100.0)
        assert any(e["event"] == "thesis_invalidated"
                   for e in events), regime
        break


def test_punctuated_vocabulary_is_the_same_word():
    assessment = T.assess_market(
        context={"adr_state": "exhausted!",
                 "regime": "up/clean-trend/spike!/trend/london",
                 "smt": "smt-bearish"}, flow={})
    whys = [w for s in assessment["scenarios"] for w in s["why"]]
    assert any("ADR is exhausted" in w for w in whys)
    assert any("clean_trend" in w for w in whys)
    assert assessment["evidence_quality"] > 0.0


def test_epsilon_target_candidate_is_not_geometry():
    assessment = T.assess_market(context=BULL, flow={})
    plan = T.build_plan(
        assessment=assessment,
        candidate={**CAND, "targets": [3900.0000001]})
    assert plan["entry"] is None and plan["target"] is None


def test_restore_refuses_future_and_forged_lineage():
    keeper = T.ThesisKeeper()
    keeper.update(T.assess_market(context=BULL, flow={}),
                  ts=1_000_000.0, candidate=CAND, playbook="ob")
    snap = keeper.snapshot()

    future = copy.deepcopy(snap)
    future["saved_ts"] = 1_000_000.0
    future["active"]["updated_ts"] = 2_000_000.0
    with pytest.raises(T.ThesisStateError):
        T.ThesisKeeper().restore(future)

    pending = copy.deepcopy(snap)
    pending["pending_supersedes"] = "thesis-1"
    pending["history"] = [dict(copy.deepcopy(snap["active"]),
                               id="thesis-0", status="superseded",
                               created_ts=999_000.0,
                               updated_ts=999_000.0,
                               closed_ts=999_999.0, children=[])]
    pending["pending_supersedes"] = "thesis-0"
    with pytest.raises(T.ThesisStateError):
        T.ThesisKeeper().restore(pending)

    dup_rev = copy.deepcopy(snap)
    rev = {"version": 1, "ts": 1_000_000.0, "kind": "weakened"}
    dup_rev["active"]["revisions"] = [dict(rev), dict(rev)]
    with pytest.raises(T.ThesisStateError):
        T.ThesisKeeper().restore(dup_rev)


def test_lying_orphan_child_never_matches_gate():
    keeper = T.ThesisKeeper()
    keeper.update(T.assess_market(context=BULL, flow={}),
                  ts=1_000_000.0, candidate=CAND, playbook="ob")
    keeper.update(T.assess_market(context={}, flow={}),
                  ts=1_000_100.0, price=3889.0)
    assert keeper.active is None and keeper._last_orphans
    keeper._last_orphans = [LyingDict(
        {"playbook": "zz", "direction": -1, "entry": 100.0,
         "stop": 200.0},
        {"playbook": "ob", "direction": 1, "entry": 3900.0,
         "stop": 3890.0})]
    gate = keeper.gate_check(playbook="ob", direction=1,
                             entry=3900.0, atr=5.0,
                             ts=1_000_200.0)
    assert gate["verdict"] == "independent"


# ---------------------------------------------------------- composed
def test_composed_rehearsal_owned_path():
    # Judgment takes on measured reads, conviction reports the
    # measured bin, the thesis adopts the child and dies on
    # its own invalidation price — all strict-JSON.
    verdict = J.evaluate_judgment(
        candidate=CAND, decision=None, evidence={}, context=BULL,
        reader={"tf_agreement": {"majority": 1, "agree": ["D1"],
                                 "conflict": []},
                "confluence": {"direction": 1, "score": 2,
                               "pieces": ["ob", "fvg"],
                               "against": []}})
    # No reaction read measured: context alone never takes.
    assert verdict["decision"] == "abstain"
    _strict(verdict)

    result = C.calibrated_conviction("inversion", 90.0,
                                     mode="calibrated")
    assert result.as_dict()["status"] == "calibrated"
    _strict(result.as_dict())

    keeper = T.ThesisKeeper()
    events = keeper.update(T.assess_market(context=BULL, flow={}),
                           ts=1_000_000.0, candidate=CAND,
                           playbook="ob")
    assert events[0]["event"] == "thesis_created"
    gate = keeper.gate_check(playbook="ob", direction=1,
                             entry=3900.0, atr=5.0,
                             ts=1_000_050.0)
    assert gate["verdict"] == "child" and gate["registered"]
    events = keeper.update(T.assess_market(context=BULL, flow={}),
                           ts=1_000_100.0, price=3889.0)
    assert any(e["event"] == "thesis_invalidated"
               for e in events)
    _strict(events)
    gate = keeper.gate_check(playbook="ob", direction=1,
                             entry=3900.0, atr=5.0,
                             ts=1_000_200.0)
    assert gate["verdict"] == "orphaned"
