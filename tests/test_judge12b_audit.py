"""Judge12b lane audit: thesis/brain/book degenerate
fail-closed, beyond round11.

Plain-English phrases, nested/wrapper dicts, affix twins,
huge-int, callback clearing/rebinding vocabularies,
generator/set dissent, duplicate twins and plain secret
phrases (seed/recovery/passcode/iban/cvv) must not hide
dissent, mint a take, crash, or leak.  Honest names
(session_*/pin_bar/token_count/fencing_token/sweep_index/
planned_targets, all 139 registry names) and the honest
thesis/brain/book path still take.
"""
import copy
import json

import pytest

from goldenswing.execution import judgment_book as jb
from goldenswing.execution import judgment_brain as jbr
from goldenswing.execution import judgment_thesis as jt
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES

_SECRET = "".join(map(chr, [
    90, 120, 57, 81, 119, 56, 69, 114, 55, 84, 121, 54,
    85, 105, 53, 79, 112, 52]))


def _bullish():
    return jt.assess_market(
        context={"regime":
                 "up/clean_trend/normal/accumulation/ny"},
        flow={"evaluated_long": 10, "evaluated_short": 0,
              "qualified_long": 5, "qualified_short": 0})


# ------------------------------------------------------------ thesis
@pytest.mark.parametrize("regime", [
    "heading lower/trend", "pointing down/trend",
    "sellers in control/trend", "going down/trend",
    "moving lower/trend", "in decline/trend",
    "offer side/trend", "downhill/trend", "sliding/trend",
    "dropping/trend", "declining/trend", "sinking/trend",
    "southbound/trend", "downwardly/trend",
    "bearishly/trend",
])
def test_thesis_plain_down_phrases_never_bullish(regime):
    assessed = jt.assess_market(context={"regime": regime})
    assert assessed["direction"] == -1
    assert assessed["winner"] != "bullish"
    fired = jt._triggers_fired(
        {"invalidation": [{
            "text": "regime direction turns down",
            "trigger": "regime_direction_down"}]},
        {"inputs": {"regime": regime}})
    assert fired == ["regime direction turns down"]


@pytest.mark.parametrize("regime,structure", [
    ("down/going sideways", "range"),
    ("down/range bound", "range"),
    ("down/rangebound", "range"),
    ("down/boxed in", "range"),
    ("down/turning around", "reversal"),
    ("down/turnaround", "reversal"),
    ("down/breaking out", "breakout"),
    ("down/coiling", "compression"),
    ("down/trend following", "trend"),
])
def test_thesis_plain_structure_phrases(regime, structure):
    assert jt._parse_regime_label(regime)["structure"] \
        == structure


@pytest.mark.parametrize("smt", [
    "divergence nowhere to be seen",
    "divergence is nowhere",
    "divergence is a mirage",
    "divergence is wishful thinking",
    "so-called divergence",
    "alleged divergence",
    "supposed divergence",
    "divergence in name only",
])
def test_thesis_plain_smt_negation_does_not_fund(smt):
    assessed = jt.assess_market(context={"smt": smt})
    assert all(not row["why"]
               for row in assessed["scenarios"])


@pytest.mark.parametrize("posture", [
    "risk is off", "de-risking", "derisking",
    "capital preservation", "protecting capital",
])
def test_thesis_plain_defensive_posture_funds(posture):
    assessed = jt.assess_market(context={"posture": posture})
    assert any(row["why"] for row in assessed["scenarios"])


@pytest.mark.parametrize("regime", [
    {"label": "down/trend"},
    {"direction": "down", "structure": "trend"},
    ["down", "trend"],
    ("down", "trend"),
])
def test_thesis_nested_regime_is_the_regime(regime):
    assessed = jt.assess_market(context={"regime": regime})
    assert assessed["direction"] == -1
    # Journaled inputs reproduce the assessment.
    assert jt._valid_assessment(copy.deepcopy(assessed))


@pytest.mark.parametrize("candidate", [
    {"direction": 1, "geometry": {
        "entry": 4000, "stop": 3990, "targets": [4020]}},
    {"direction": 1, "prices": {
        "entry": 4000, "stop": 3990, "targets": [4020]}},
    {"candidate": {"direction": 1, "entry": 4000,
                   "stop": 3990, "targets": [4020]}},
    {"direction": {"value": 1}, "entry": 4000,
     "stop": 3990, "targets": [4020]},
    {"direction": "net long", "entry": 4000,
     "stop": 3990, "targets": [4020]},
    {"direction": "buy side", "entry": 4000,
     "stop": 3990, "targets": [4020]},
    {"direction": 1, "entry": {"price": 4000},
     "stop": 3990, "targets": [4020]},
    {"direction": 1, "entry": 4000, "stop": 3990,
     "targets": {4020}},
])
def test_thesis_nested_candidate_seeds_plan(candidate):
    plan = jt.build_plan(assessment=_bullish(),
                         candidate=candidate)
    assert plan["entry"] == 4000.0
    assert plan["target"] == 4020.0


@pytest.mark.parametrize("candidate", [
    {"direction": 1, "entry": 4000, "stop": 3990,
     "targets": [4020], "pair": "BTCUSD"},
    {"direction": 1, "entry": 4000, "stop": 3990,
     "targets": [4020], "asset": "bitcoin"},
    {"direction": 1, "entry": 4000, "stop": 3990,
     "targets": [4020], "underlying": "EURUSD"},
    {"direction": 1, "direction2": -1, "entry": 4000,
     "stop": 3990, "targets": [4020]},
    {"direction": 1, "entry": 4000, "stop": 3990,
     "targets": [4020], "symbol": "XAUUSD",
     "symbol2": "BTCUSD"},
    {"direction": 1, "entry": 4000, "entry2": 1.085,
     "stop": 3990, "targets": [4020]},
    {"direction": 1, "entry": 4000, "stop": 3990,
     "targets": (t for t in [4020, 4020])},
    {"direction": 10 ** 400, "entry": 4000,
     "stop": 3990, "targets": [4020]},
])
def test_thesis_affix_foreign_duplicate_never_seeds(candidate):
    plan = jt.build_plan(assessment=_bullish(),
                         candidate=candidate)
    assert plan["entry"] is None


# ------------------------------------------------------------- brain
@pytest.mark.parametrize("text", [
    "Longs make sense here.", "The trade is to buy.",
    "We should be buyers.", "Be a buyer.",
    "Gold is a buy.", "This is a long.",
    "Side with the longs.", "Join the buyers.",
    "The long side is right.",
    "Buyers should step in.",
    "It is time to buy.", "Now is the time to enter.",
    "Get in.", "Jump in.", "Pile in.", "Hold gold.",
    "Go with longs.", "Back the long side.",
    "Favour longs.", "Prefer longs.",
    "Exposure long is right.", "The move is long.",
    "The play is to buy.",
])
def test_brain_plain_take_phrases_contradict_abstain(text):
    assert jbr._contradicts(
        text, {"decision": "abstain", "direction": 1}) is True


@pytest.mark.parametrize("text", [
    "The trade is to wait.", "Waiting makes sense.",
    "Cash is the position.", "Keep cash.",
    "Sidelines are right.", "Be on the sidelines.",
    "Hold back.", "Keep powder dry.",
    "Preserve capital.", "Doing nothing is right.",
])
def test_brain_plain_pass_phrases_contradict_take(text):
    assert jbr._contradicts(
        text, {"decision": "take", "direction": 1}) is True


@pytest.mark.parametrize("decision", [
    "wait", "flat", "stand aside", "no-go", "vetoed",
    "blocked", "rejected", "hold", "sit out",
    "not taking", "no entry",
])
def test_brain_plain_decisions_are_abstain(decision):
    assert jbr._contradicts(
        "Buy.", {"decision": decision, "direction": 1}) is True
    assert jbr._contradicts(
        "The desk passed.",
        {"decision": decision, "direction": 1}) is False


@pytest.mark.parametrize("direction", [
    "net long", "long biased", "buy side",
    "bullish bias", "upside",
])
def test_brain_plain_direction_keeps_opposite_check(direction):
    assert jbr._contradicts(
        "Sell gold.",
        {"decision": "take", "direction": direction}) is True


def test_brain_huge_int_direction_never_crashes():
    assert jbr._contradicts(
        "Sell gold.",
        {"decision": "take", "direction": 10 ** 400}) is True


@pytest.mark.parametrize("verdict", [
    {"decision": {"value": "abstain"}, "direction": 1},
    {"verdict": {"decision": "abstain", "direction": 1}},
])
def test_brain_nested_verdict_is_the_verdict(verdict):
    assert jbr._contradicts("Buy.", verdict) is True
    assert jbr._contradicts("The desk passed.", verdict) is False


def test_brain_affix_decision_twin_fails_closed():
    assert jbr._contradicts(
        "Buy.", {"decision": "take", "decision2": "abstain",
                 "direction": 1}) is True


# -------------------------------------------------------------- book
def _scen(sid, direction, expected=2.0, confidence=0.5,
          decision="take", **kw):
    row = {"scenario_id": sid, "state": "triggered",
           "direction": direction,
           "s1": {"decision": decision,
                  "expected_r": expected,
                  "confidence": confidence, "reason": "x"}}
    row.update(kw)
    return row


class _Book:
    def __init__(self, live, rels):
        self._live = live
        self.relationships = rels

    def live(self):
        return self._live


def _pair_records(rels, live=None):
    records, _extras = jb.evaluate_book(
        _Book(live or [_scen("A", 1), _scen("B", -1, 1.0)],
              rels),
        ts=1, situation_id=1)
    return records


@pytest.mark.parametrize("kind", [
    "opposing sides", "at odds", "cannot both win",
    "one or the other", "clashing", "incompatible",
    "contradicting", "at war", "feuding",
    "opposite sides", "rival scenarios", "either one",
    "only one can win", "face to face",
    "versus each other", "against one another",
    "in competition", "competitive", "contested",
    "disputed",
])
def test_book_plain_pair_kinds_never_two_lone(kind):
    records = _pair_records(
        {"r": {"kind": kind, "a": "A", "b": "B"}})
    assert [r["scope"] for r in records] == ["competing_pair"]
    assert sum(r["verdict"] == "take" for r in records) == 1


@pytest.mark.parametrize("rels", [
    {"r": {"data": {"kind": "competing",
                    "a": "A", "b": "B"}}},
    {"r": {"rel": {"kind": "competing",
                   "a": "A", "b": "B"}}},
    {"r": {"kind": "independent", "kind2": "competing",
           "a": "A", "b": "B"}},
    {"r": {"kind": "independent", "xkind": "competing",
           "a": "A", "b": "B"}},
    {"r": {"kind": "independent", "kind_2": "competing",
           "a": "A", "b": "B"}},
    {"r": {"kind": "competing",
           "a": {"scenario": {"id": "A"}}, "b": "B"}},
    {"r": {"kind": "competing",
           "pair": {"a": "A", "b": "B"}}},
])
def test_book_wrapper_affix_pair_never_two_lone(rels):
    records = _pair_records(rels)
    assert [r["scope"] for r in records] == ["competing_pair"]
    assert sum(r["verdict"] == "take" for r in records) == 1


def test_book_affix_endpoint_twin_marks_dissent():
    live = [_scen("A", 1), _scen("B", -1, 1.0),
            _scen("C", -1, 1.0)]
    records = _pair_records(
        {"r": {"kind": "competing", "a": "A", "b": "B",
               "a2": "C"}}, live=live)
    assert sum(r["verdict"] == "take" for r in records) <= 1
    assert not any(
        r["scope"] == "lone_triggered"
        and r["verdict"] == "take" for r in records)


@pytest.mark.parametrize("row", [
    dict(_scen("A", 1), s1={
        "decision": "take", "decision2": "abstain",
        "expected_r": 2.0, "confidence": 0.5}),
    dict(_scen("A", 1), state2="invalidated"),
    dict(_scen("A", 1), direction2=-1),
    dict(_scen("A", 1), s1_2={
        "decision": "abstain", "expected_r": 2.0,
        "confidence": 0.5}),
    _scen("A", 1, symbol="XAUUSD", symbol2="EURUSD"),
    _scen("A", 1, pair="EURUSD"),
    _scen("A", 1, asset="euro"),
    _scen("A", 1, geometry={"prices": {
        "entry": 1.085, "stop": 1.08, "targets": [1.10]}}),
])
def test_book_affix_foreign_twin_never_takes(row):
    records = _pair_records({}, live=[row])
    assert records[0]["verdict"] == "abstain"


@pytest.mark.parametrize("row", [
    dict(_scen("A", 1), s1={"verdict": {
        "decision": "take", "expected_r": 2.0,
        "confidence": 0.5, "reason": "x"}}),
    _scen("A", 1, decision="approved"),
    _scen("A", "net long"),
    _scen("A", "buy side"),
])
def test_book_nested_plain_honest_still_takes(row):
    records = _pair_records({}, live=[row])
    assert records[0]["verdict"] == "take"


def test_book_callback_vocabulary_cannot_clear_dissent():
    class FlipBook:
        def __init__(self):
            self.flipped = False

        @property
        def relationships(self):
            return {"r": {
                "kind": "independent" if self.flipped
                else "competing", "a": "A", "b": "B"}}

        def live(self):
            self.flipped = True
            return [_scen("A", 1), _scen("B", -1, 1.0)]

    records, _extras = jb.evaluate_book(
        FlipBook(), ts=1, situation_id=1)
    assert sum(r["verdict"] == "take" for r in records) <= 1
    assert not all(r["verdict"] == "take" for r in records)


def test_book_relationship_generator_cannot_rewrite_row():
    row = {"kind": "competing", "a": "A", "b": "B"}

    def rels():
        yield row
        row["kind"] = "independent"

    records = _pair_records(rels())
    assert [r["scope"] for r in records] == ["competing_pair"]


def test_book_generator_evidence_group_is_shared():
    live = [
        _scen("A", 1,
              evidence_groups=(g for g in ["g1"])),
        _scen("B", -1, 1.0, evidence_groups=["g1"])]
    records = _pair_records(
        {"r": {"kind": "competing", "a": "A", "b": "B"}},
        live=live)
    assert any("shared evidence groups" in reason
               for reason in records[0]["reasons"])


@pytest.mark.parametrize("phase,canon", [
    ("trending up", "trend"), ("range bound", "range"),
    ("turning around", "reversal"),
    ("breaking out", "breakout"), ("boxed in", "range"),
])
def test_book_plain_phase_is_one_configuration(phase, canon):
    configs = jb.configurations_of({"per_tf": {"H1": {
        "readiness": "ready", "bias": 1,
        "structure_phase": phase}}, "relationships": []})
    assert [c["phase"] for c in configs] == [canon]


@pytest.mark.parametrize("readiness", [
    "set up", "all set", "good to go",
])
def test_book_plain_readiness_presents(readiness):
    configs = jb.configurations_of({"per_tf": {"H1": {
        "readiness": readiness, "bias": "net long",
        "structure_phase": "trend"}}, "relationships": []})
    assert [c["key"] for c in configs] == [
        "tf:H1:bias=+1:phase=trend"]


def test_book_nested_situation_presents():
    configs = jb.configurations_of({"situation": {
        "per_tf": {"H1": {"state": {
            "readiness": "ready", "bias": 1,
            "structure_phase": "trend"}}},
        "relationships": []}})
    assert [c["key"] for c in configs] == [
        "tf:H1:bias=+1:phase=trend"]


# ------------------------------------------------------------ secrets
@pytest.mark.parametrize("text", [
    f"seed phrase is {_SECRET}",
    f"seed: {_SECRET}",
    f"recovery phrase is {_SECRET}",
    f"recovery words are {_SECRET}",
    f"mnemonic is {_SECRET}",
    f"passcode is {_SECRET}",
    f"passcode: {_SECRET}",
    f"iban is {_SECRET}",
    f"cvv is {_SECRET}",
    "cvv: 987",
    f"pin is {_SECRET}",
    f"otp is {_SECRET}",
    f"one time code is {_SECRET}",
    f"card number is {_SECRET}",
    f"wallet seed {_SECRET}",
    f"backup phrase is {_SECRET}",
])
def test_plain_secret_phrases_never_ride(text):
    assert _SECRET not in (jt._word(text, 256) or "")
    assert _SECRET not in jb._redact(text)
    assert jbr._SECRET_TEXT.search(
        jbr._decode_encoded(text)), text
    if "987" in text:
        assert "987" not in (jt._word(text, 256) or "")
        assert "987" not in jb._redact(text)


@pytest.mark.parametrize("name", [
    "session_high", "session_low", "pin_bar",
    "token_count", "fencing_token", "sweep_index",
    "planned_targets",
])
def test_honest_names_survive(name):
    assert jt._word(name, 256) == name
    assert jb._redact(name) == name
    assert not jbr._SECRET_TEXT.search(
        jbr._decode_encoded(name))


@pytest.mark.parametrize("text", [
    "pin bar at the session high",
    "seed candle then recovery rally",
    "token count rose in the overlap session",
])
def test_honest_phrases_survive(text):
    assert jt._word(text, 256) == text
    assert jb._redact(text) == text
    assert not jbr._SECRET_TEXT.search(
        jbr._decode_encoded(text))


def test_all_registry_names_survive():
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        assert jt._word(name, 256) == name
        assert jb._redact(name) == name
        assert not jbr._SECRET_TEXT.search(
            jbr._decode_encoded(name)), name


# ------------------------------------------------------- honest path
def test_honest_thesis_brain_book_path_still_takes():
    keeper = jt.ThesisKeeper()
    events = keeper.update(
        _bullish(), ts=1000,
        candidate={"direction": 1, "entry": 4000,
                   "stop": 3990, "targets": [4020],
                   "playbook": "pin_bar"},
        playbook="pin_bar")
    assert keeper.status()["active"] is True
    assert keeper.status()["plan"]["entry"] == 4000.0
    assert any(e["event"] == "thesis_created"
               for e in events)
    assert jbr._contradicts(
        "Buyers stepped in and the long bias agreed.",
        {"decision": "take", "direction": 1}) is False
    assert jbr._contradicts(
        "Buying was heavy before the desk passed.",
        {"decision": "abstain", "direction": 1}) is False
    records = _pair_records({}, live=[_scen("A", 1)])
    assert records[0]["verdict"] == "take"
    assert _SECRET not in json.dumps(records)


def test_composed_degenerate_never_takes_or_leaks():
    records = _pair_records(
        {"r": {"data": {"kind": "at odds",
                        "a": "A", "b": "B"}}})
    assert sum(r["verdict"] == "take" for r in records) == 1
    assert jt.assess_market(
        context={"regime": "heading lower/trend"})[
            "direction"] == -1
    assert jbr._contradicts(
        "Longs make sense here.",
        {"decision": "wait", "direction": "net long"}) is True
    assert _SECRET not in jb._redact(
        f"seed phrase is {_SECRET}")
