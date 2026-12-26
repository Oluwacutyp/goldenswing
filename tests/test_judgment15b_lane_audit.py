"""Judgment round15 slice B — conviction + scenario book.

Fresh shapes beyond round14: chunked base64/hex/base32/
base32hex (separators _ . / : ; |) dissent/invalidation/
identity, NATO alfa/whisky, separated braille, forged
authority (official_/verified_/genuine_/actual_ +
connected/healthy/ok/filled/confirmed/demo) that never
mints conviction/scenario authority while its dissent
reads stricter, deque/mappingproxy/ChainMap stored
dissent, callback/descriptor tamper restored, bare
pass/pwd + tails redacted with honest pass_rate/
pwd_index preserved, and exact Fraction/Decimal hairs
at score/probability/geometry thresholds.  Honest
conviction/scenario and all 139 registry names survive;
probabilities only when calibrated.
"""
from __future__ import annotations

import base64
import copy
import json
from collections import ChainMap, deque
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType

import pytest

from goldenswing.execution import conviction as C
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)
from goldenswing.execution.scenario_book import (
    ScenarioBook,
    ScenarioBookConfig,
    ScenarioBookStateError,
    pair_relationship,
    scenario_geometry_reason,
    targets_as_prices,
)
from goldenswing.execution.setup_lifecycle import TrackedSetup

SEC = "S3cr3t" + "Value99"
_D = Decimal  # exact string construction
SEPS = ["_", ".", "/", ":", ";", "|"]
NATO = {c: w for c, w in zip(
    "abcdefghijklmnopqrstuvwxyz",
    ["alfa", "bravo", "charlie", "delta", "echo",
     "foxtrot", "golf", "hotel", "india", "juliett",
     "kilo", "lima", "mike", "november", "oscar", "papa",
     "quebec", "romeo", "sierra", "tango", "uniform",
     "victor", "whisky", "xray", "yankee", "zulu"])}
BRAILLE = {}
for _i, _c in enumerate("abcdefghij"):
    BRAILLE[_c] = chr(0x2800 + [1, 3, 9, 25, 17, 11, 27,
                                19, 10, 26][_i])
for _i, _c in enumerate("klmnopqrst"):
    BRAILLE[_c] = chr(ord(BRAILLE[chr(97 + _i)]) + 4)
for _c, _v in zip("uvwxyz", [0x25, 0x27, 0x3a, 0x2d,
                             0x3d, 0x35]):
    BRAILLE[_c] = chr(0x2800 + _v)


def _chunk(text, sep, n=2):
    return sep.join(
        text[i:i + n] for i in range(0, len(text), n))


def encodings(word):
    raw = word.encode()
    return {
        "b64": base64.b64encode(raw).decode(),
        "b64url": base64.urlsafe_b64encode(raw).decode(),
        "hex": raw.hex(),
        "b32": base64.b32encode(raw).decode(),
        "b32hex": base64.b32hexencode(raw).decode(),
    }


def chunked(word, sep, kind):
    return _chunk(encodings(word)[kind], sep)


def _nato(word):
    return " ".join(NATO[c] for c in word)


def _braille(word, sep=""):
    return sep.join(BRAILLE[c] for c in word)


def _book(sid="s1", **kw):
    book = ScenarioBook()
    args = {
        "ts": 1, "family": "qm_m5", "route": "native",
        "direction": 1, "horizon": "intraday",
        "clocks": {"formation_tf": "M5"},
        "geometry": {"entry": 100.0, "stop": 99.0,
                     "targets": [102.0]},
        "invalidation_terms": ["close beyond 99"],
        "score": 50.0}
    args.update(kw)
    book.propose_scenario(sid, **args)
    return book


def _propose(book, sid="s2", **kw):
    args = {
        "ts": 1, "family": "qm_m5", "route": "native",
        "direction": 1, "horizon": "intraday",
        "clocks": {"formation_tf": "M5"},
        "geometry": {"entry": 100.0, "stop": 99.0,
                     "targets": [102.0]},
        "invalidation_terms": ["x"]}
    args.update(kw)
    return book.propose_scenario(sid, **args)


def _strict(obj):
    return json.dumps(obj, allow_nan=False)


# -------------------------------------- chunked encoded twins
@pytest.mark.parametrize("sep", SEPS)
@pytest.mark.parametrize("kind", list(encodings("asian")))
def test_chunked_session_is_measured_cell(sep, kind):
    cell = C.conviction_for(
        "order_block", chunked("asian", sep, kind), "d1_up")
    assert cell is not None
    assert cell["source"] == "measured"
    assert cell["cell"] == ("asian", "d1_up")


@pytest.mark.parametrize("sep", SEPS)
@pytest.mark.parametrize("kind", list(encodings("inversion")))
def test_chunked_playbook_and_mode_calibrate(sep, kind):
    result = C.calibrated_conviction(
        chunked("inversion", sep, kind), 50.0,
        mode=chunked("calibrated", sep, kind))
    assert result is not None
    assert result.playbook == "inversion"
    assert result.status == "calibrated"
    assert result.conviction == pytest.approx(0.5671)


@pytest.mark.parametrize("sep", SEPS)
@pytest.mark.parametrize("kind", list(encodings("invalidated")))
def test_chunked_invalidation_closes(sep, kind):
    book = _book()
    records = book.sync_scenario(
        "s1", ts=2,
        close_reason=chunked("invalidated", sep, kind))
    assert "s1" not in book.scenarios
    assert records[0]["close_reason"] == "invalidated"


def test_chunked_b64_with_slash_inside_encoding():
    # The encoding itself carries "/"; chunk separators at
    # regular positions are not part of the payload.
    encoded = base64.b64encode(b"invalidated?").decode()
    assert "/" in encoded
    book = _book()
    book.sync_scenario(
        "s1", ts=2, close_reason=_chunk(encoded, "/", 2))
    assert "s1" not in book.scenarios


@pytest.mark.parametrize("sep", SEPS)
@pytest.mark.parametrize("kind", list(encodings("abstain")))
def test_chunked_abstain_is_not_dropped(sep, kind):
    book = _book()
    book.note_judgment(
        "s1", ts=2,
        s1={"decision": chunked("abstain", sep, kind),
            "expected_r": -1.0, "confidence": 0.9})
    assert book.scenarios["s1"]["s1"]["decision"] == "abstain"


@pytest.mark.parametrize("sep", SEPS)
@pytest.mark.parametrize("kind", list(encodings("structure")))
def test_chunked_evidence_twin_funds_one_side(sep, kind):
    book = _book()
    book.note_judgment(
        "s1", ts=2, groups_for=["structure"],
        groups_against=[chunked("structure", sep, kind)])
    sc = book.scenarios["s1"]
    assert sc["evidence_groups"] == ["structure"]
    assert sc["counter_evidence_groups"] == []


@pytest.mark.parametrize("sep", SEPS)
def test_chunked_scenario_twin_never_mints_second(sep):
    book = _book()
    for kind in encodings("s1"):
        _propose(book, chunked("s1", sep, kind), ts=2,
                 direction=-1,
                 geometry={"entry": 100.0, "stop": 101.0,
                           "targets": [98.0]})
        assert list(book.scenarios) == ["s1"], (sep, kind)
    book.sync_scenario(chunked("s1", sep, "hex"), ts=3,
                       close_reason="invalidated")
    assert book.scenarios == {}


def test_chunked_family_horizon_zone_relationship():
    book = ScenarioBook()
    _propose(
        book, "a", family=chunked("qm_m5", "|", "b64"),
        horizon=chunked("intraday", ":", "hex"),
        geometry={"entry": 100.0, "stop": 99.0,
                  "targets": [102.0], "zone_id": "zone1"})
    assert book.scenarios["a"]["family"] == "qm_m5"
    assert book.scenarios["a"]["horizon"] == "intraday"
    a = book.scenarios["a"]
    b = copy.deepcopy(a)
    b.update(scenario_id="b", direction=-1,
             horizon=chunked("intraday", ".", "b32"))
    b["geometry"] = {
        "entry": 200.0, "stop": 201.0, "targets": [198.0],
        "zone_id": chunked("zone1", ";", "b32hex")}
    kind, evidence = pair_relationship(a, b)
    assert kind == "competing"
    assert evidence["shared_zone"] is True


def test_chunked_keys_in_s1_and_assessment():
    book = _book()
    book.note_judgment(
        "s1", ts=2,
        s1={chunked("decision", ".", "hex"): "take",
            chunked("verdict", "|", "b32"): "abstain",
            chunked("confidence", ":", "b64"): 0.2,
            "expected_r": -0.5})
    s1 = book.scenarios["s1"]["s1"]
    assert s1["decision"] == "abstain"
    assert s1["confidence"] == 0.2
    book2 = _book()
    book2.cycle(ts=2, assessment={"scenarios": [
        {"name": chunked("bullish", "_", "hex"), "p": 0.6},
        {"name": "bearish", "p": 0.25},
        {"name": "range", "p": 0.15}],
        chunked("winner", "/", "b64"): "bullish",
        "winner_p": 0.6})
    assert book2.scenarios["s1"]["standing"]["p"] == 0.6


# -------------------------------------- NATO / separated braille
def test_nato_alfa_whisky_dissent():
    book = _book()
    book.note_judgment(
        "s1", ts=2,
        s1={"decision": _nato("wait"), "expected_r": -1.0})
    assert book.scenarios["s1"]["s1"]["decision"] == "abstain"
    book2 = _book()
    book2.note_judgment(
        "s1", ts=2,
        s1={"decision": _nato("abstain"), "expected_r": -1.0})
    assert book2.scenarios["s1"]["s1"]["decision"] == "abstain"
    # whisky spells the winner key; alfa the session
    cell = C.conviction_for(
        "order_block", _nato("asian"), "d1_up")
    assert cell["source"] == "measured"
    book3 = _book()
    records = book3.cycle(ts=2, assessment={"scenarios": [
        {"name": "bullish", "p": 0.6},
        {"name": "bearish", "p": 0.25},
        {"name": "range", "p": 0.15}],
        _nato("winner"): "bullish", "winner_p": 0.6,
        "margin": 0.35, "direction": 1})
    scores = next(r for r in records
                  if r["type"] == "scenario_scores")
    assert scores["assessment"]["winner"] == "bullish"


@pytest.mark.parametrize(
    "sep", [" ", ".", "/", "|", "-", "_", ":", ";"])
def test_separated_braille_dissent_and_identity(sep):
    book = _book()
    records = book.sync_scenario(
        "s1", ts=2,
        close_reason=_braille("invalidated", sep))
    assert "s1" not in book.scenarios
    assert records[0]["close_reason"] == "invalidated"
    cell = C.conviction_for(
        "order_block", _braille("asian", sep), "d1_up")
    assert cell is not None
    assert cell["source"] == "measured"
    book2 = _book()
    book2.note_judgment(
        "s1", ts=2, groups_for=["structure"],
        groups_against=[_braille("structure", sep)])
    assert book2.scenarios["s1"]["counter_evidence_groups"] \
        == []
    book3 = _book()
    book3.note_judgment(
        "s1", ts=2,
        s1={"decision": _braille("abstain", sep),
            "expected_r": -1.0})
    assert book3.scenarios["s1"]["s1"]["decision"] \
        == "abstain"


# -------------------------------------- forged authority
FORGED = [
    f"{pre}_{suf}"
    for pre in ("official", "verified", "genuine", "actual")
    for suf in ("connected", "healthy", "ok", "filled",
                "confirmed", "demo")]


@pytest.mark.parametrize("key", FORGED)
def test_forged_authority_extras_never_mint(key):
    book = _book()
    _propose(book, "s2", extras={
        key: True, "note": "honest note",
        "pass_rate": 0.87, "pwd_index": 3})
    sc = book.scenarios["s2"]
    assert key not in sc
    assert sc["state"] == "proposed"
    assert sc["ticket"] is None
    assert sc["authority"] == "live"
    assert sc["note"] == "honest note"
    assert sc["pass_rate"] == 0.87
    assert sc["pwd_index"] == 3


@pytest.mark.parametrize("key", FORGED)
def test_forged_authority_dissent_refuses_proposal(key):
    book = _book()
    records = _propose(book, "s2", extras={key: False})
    assert "s2" not in book.scenarios
    assert records and records[0]["type"] \
        == "scenario_refused"
    # nested dissent is the same dissent
    records = _propose(
        book, "s3", extras={"meta": [{key: False}]})
    assert "s3" not in book.scenarios
    assert records[0]["type"] == "scenario_refused"
    # a refresh carrying dissent changes nothing live
    before = copy.deepcopy(book.scenarios["s1"])
    _propose(book, "s1", extras={key: False,
                                 "note": "tamper"})
    assert book.scenarios["s1"] == before


def test_forged_reserved_extras_never_mint():
    book = _book()
    _propose(book, "s2", extras={
        "official_state": "entered",
        "verified_ticket": 123,
        "genuine_probability": 0.99,
        "actual_confidence": 0.9,
        "official_decision": "take",
        "verified_authority": "live",
        "official_score": 99.0,
        "note": "honest"})
    sc = book.scenarios["s2"]
    for key in ("official_state", "verified_ticket",
                "genuine_probability", "actual_confidence",
                "official_decision", "verified_authority",
                "official_score"):
        assert key not in sc, key
    assert sc["state"] == "proposed"
    assert sc["ticket"] is None
    assert sc["s1"] is None
    assert sc["standing"]["p"] is None


@pytest.mark.parametrize("authority", [
    "official_demo", "verified_connected", "genuine_filled",
    "actual_ok", "official_live", "verified_governing"])
def test_forged_authority_stamp_never_mints(authority):
    book = _book(authority=authority)
    assert book.scenarios["s1"]["authority"] == "unknown"
    records = book.cycle(ts=2)
    summary = records[-1]
    assert summary["by_authority"] == {"unknown": 1}
    # honest stamps stand
    for honest in ("live", "governing", "demo"):
        assert _book(authority=honest) \
            .scenarios["s1"]["authority"] == honest


@pytest.mark.parametrize("key", FORGED)
def test_forged_authority_assessment_dissent_poisons(key):
    book = _book()
    book.cycle(ts=2, assessment={"scenarios": [
        {"name": "bullish", "p": 0.6, key: False},
        {"name": "bearish", "p": 0.25},
        {"name": "range", "p": 0.15}],
        "winner": "bullish", "winner_p": 0.6})
    assert book.scenarios["s1"]["standing"]["p"] is None
    # the True twin mints nothing: plain p stands, and a
    # forged winner beside it creates no winner fact
    book2 = _book()
    records = book2.cycle(ts=2, assessment={"scenarios": [
        {"name": "bullish", "p": 0.6, key: True},
        {"name": "bearish", "p": 0.25},
        {"name": "range", "p": 0.15}],
        "official_winner": "bullish",
        "verified_winner_p": 0.6, "genuine_margin": 0.35,
        "actual_direction": 1})
    assert book2.scenarios["s1"]["standing"]["p"] == 0.6
    scores = next(r for r in records
                  if r["type"] == "scenario_scores")
    assert scores["assessment"]["winner"] is None
    assert scores["assessment"]["winner_p"] is None


def test_forged_probability_and_winner_dissent_stricter():
    book = _book()
    book.cycle(ts=2, assessment={"scenarios": [
        {"name": "bullish", "p": 0.6,
         "official_probability": 0.1},
        {"name": "bearish", "p": 0.25},
        {"name": "range", "p": 0.15}]})
    assert book.scenarios["s1"]["standing"]["p"] is None
    book2 = _book()
    records = book2.cycle(ts=2, assessment={"scenarios": [
        {"name": "bullish", "p": 0.6},
        {"name": "bearish", "p": 0.25},
        {"name": "range", "p": 0.15}],
        "winner": "bullish", "winner_p": 0.6,
        "official_winner": "bearish"})
    scores = next(r for r in records
                  if r["type"] == "scenario_scores")
    assert scores["assessment"]["winner"] is None
    assert book2.scenarios["s1"]["standing"]["p"] == 0.6


@pytest.mark.parametrize("key", FORGED)
def test_forged_authority_s1_dissent_abstains(key):
    book = _book()
    book.note_judgment(
        "s1", ts=2,
        s1={"decision": "take", "expected_r": 2.0,
            "confidence": 0.9, key: False})
    assert book.scenarios["s1"]["s1"]["decision"] == "abstain"
    # True twin never overrides a plain abstain
    book2 = _book()
    book2.note_judgment(
        "s1", ts=2,
        s1={"decision": "abstain", "expected_r": -1.0,
            "confidence": 0.9, key: True,
            "official_decision": "take",
            "verified_confidence": 0.99})
    s1 = book2.scenarios["s1"]["s1"]
    assert s1["decision"] == "abstain"
    assert s1["confidence"] <= 0.9


def test_forged_decision_dissent_counts_take_never_mints():
    book = _book()
    book.note_judgment(
        "s1", ts=2,
        s1={"decision": "take", "expected_r": 2.0,
            "confidence": 0.9,
            "official_decision": "abstain",
            "official_confidence": 0.1,
            "verified_expected_r": -0.5})
    s1 = book.scenarios["s1"]["s1"]
    assert s1["decision"] == "abstain"
    assert s1["confidence"] == 0.1
    assert s1["expected_r"] == -0.5
    book2 = _book()
    book2.note_judgment(
        "s1", ts=2,
        s1={"official_decision": "take", "expected_r": 2.0,
            "confidence": 0.9})
    assert book2.scenarios["s1"]["s1"] is None


def test_forged_conviction_never_mints():
    for mode in ("official_calibrated", "verified_calibrated",
                 "genuine_measured", "actual_calibrated"):
        result = C.calibrated_conviction(
            "inversion", 50.0, mode=mode)
        assert result.multiplier == 1.0, mode
        assert result.conviction == 0.5, mode
        assert "calibrated" != result.status
    for playbook in ("official_inversion",
                     "verified_order_block"):
        result = C.calibrated_conviction(
            playbook, 50.0, mode="calibrated")
        assert result.multiplier == 1.0
        assert result.bin_label == "unmeasured"
    cell = C.conviction_for(
        "order_block", "official_asian", "d1_up")
    assert cell["source"] != "measured"
    assert C.conviction_for(
        "official_order_block", "asian", "d1_up") is None
    forged = C.ConvictionResult(
        playbook="inversion", score=50.0, conviction=0.99,
        multiplier=9.0, bin_label="Q4", n=670,
        status="official_calibrated")
    journal = forged.as_dict()
    assert journal["conviction"] == 0.5
    assert journal["multiplier"] == 1.0
    assert journal["n"] == 0


def test_restore_refuses_forged_authority():
    book = _book()
    for mutate in (
            lambda sc: sc.update(official_connected=False),
            lambda sc: sc.update(verified_demo=True),
            lambda sc: sc.update(authority="official_demo"),
            lambda sc: sc.update(
                meta={"actual_filled": False})):
        state = copy.deepcopy(book.snapshot())
        mutate(state["scenarios"]["s1"])
        with pytest.raises(ScenarioBookStateError):
            ScenarioBook().restore(state)


# -------------------------------------- containers
def _wraps(value):
    return [value, MappingProxyType(value), ChainMap(value),
            ChainMap({}, value)]


def test_container_s1_stored_dissent():
    for wrapped in _wraps(
            {"decision": "abstain", "expected_r": -1.0,
             "confidence": 0.9}):
        book = _book()
        book.note_judgment("s1", ts=2, s1=wrapped)
        assert book.scenarios["s1"]["s1"]["decision"] \
            == "abstain", type(wrapped)
    # dissent in a later ChainMap layer still wins
    book = _book()
    book.note_judgment(
        "s1", ts=2,
        s1=ChainMap(
            {"decision": "take", "confidence": 0.9},
            {"decision": "abstain", "confidence": 0.1,
             "expected_r": -1.0}))
    s1 = book.scenarios["s1"]["s1"]
    assert s1["decision"] == "abstain"
    assert s1["confidence"] == 0.1


def test_container_groups_and_mapping_groups_unreadable():
    book = _book()
    book.note_judgment(
        "s1", ts=2, groups_for=deque(["structure"]),
        groups_against=deque([chunked("structure", ".",
                                       "hex")]))
    sc = book.scenarios["s1"]
    assert sc["evidence_groups"] == ["structure"]
    assert sc["counter_evidence_groups"] == []
    # a mapping is not a group list: unreadable, and the
    # whole judgment (s1 take included) does not land
    for groups in (MappingProxyType({"a": "structure"}),
                   ChainMap({"a": "structure"}),
                   {"a": "structure"}):
        book2 = _book()
        book2.note_judgment(
            "s1", ts=2,
            s1={"decision": "take", "expected_r": 2.0},
            groups_against=groups)
        assert book2.scenarios["s1"]["s1"] is None
        assert book2.scenarios["s1"][
            "counter_evidence_groups"] == []


def test_container_assessment_stored_probabilities():
    entries = [{"name": "bullish", "p": 0.6},
               {"name": "bearish", "p": 0.25},
               {"name": "range", "p": 0.15}]
    assessments = [
        {"scenarios": deque(entries)},
        MappingProxyType({"scenarios": entries}),
        ChainMap({"scenarios": entries}),
        ChainMap({}, {"scenarios": entries}),
        {"scenarios": [MappingProxyType(entries[0]),
                       ChainMap(entries[1]), entries[2]]},
        {"scenarios": deque(
            [ChainMap(entries[0]), entries[1], entries[2]])},
        {"probabilities": MappingProxyType(
            {"bullish": 0.6, "bearish": 0.25,
             "range": 0.15})},
        {"probabilities": ChainMap(
            {"bullish": 0.6},
            {"bearish": 0.25, "range": 0.15})},
    ]
    for assessment in assessments:
        book = _book()
        book.cycle(ts=2, assessment=assessment)
        assert book.scenarios["s1"]["standing"]["p"] == 0.6, \
            type(assessment)
    # dissent probability in a later layer poisons the side
    book = _book()
    book.cycle(ts=2, assessment={"scenarios": [
        ChainMap({"name": "bullish", "p": 0.6},
                 {"p": 0.1, "official_connected": False}),
        {"name": "bearish", "p": 0.25},
        {"name": "range", "p": 0.15}]})
    assert book.scenarios["s1"]["standing"]["p"] is None


def test_container_proposal_surfaces():
    cases = [
        {"geometry": MappingProxyType(
            {"entry": 100.0, "stop": 99.0,
             "targets": [102.0]})},
        {"geometry": ChainMap(
            {"entry": 100.0},
            {"stop": 99.0, "targets": [102.0]})},
        {"geometry": {"entry": 100.0, "stop": 99.0,
                      "targets": deque([102.0])}},
        {"geometry": {"entry": 100.0, "stop": 99.0,
                      "targets": MappingProxyType(
                          {"tp1": 102.0})}},
        {"geometry": {"entry": 100.0, "stop": 99.0,
                      "targets": ChainMap({"tp1": 102.0})}},
        {"clocks": MappingProxyType({"formation_tf": "M5"})},
        {"clocks": ChainMap({"formation_tf": "M5"})},
        {"extras": MappingProxyType({"note": "hi"})},
        {"extras": ChainMap({"note": "hi"})},
        {"invalidation_terms": deque(["close beyond 99"])},
        {"validity": MappingProxyType({"validity_bars": 3})},
        {"management": ChainMap({"note": "hi"})},
    ]
    for kw in cases:
        book = ScenarioBook()
        _propose(book, "s1", **kw)
        assert "s1" in book.scenarios, kw
        _strict(book.snapshot())
    # geometry dissent in a later layer is not hidden
    book = ScenarioBook()
    with pytest.raises(ValueError):
        _propose(book, "s1", geometry=ChainMap(
            {"entry": 100.0, "stop": 99.0,
             "targets": [102.0]},
            {"stop": 101.0}))
    assert "s1" not in book.scenarios


def test_container_nested_extras_cleaned():
    for extras in (
            {"meta": deque([{"official_connected": True}])},
            {"meta": MappingProxyType({"pass": SEC})},
            {"meta": ChainMap({"pass": SEC})},
            {"meta": deque([f"pass={SEC}"])},
            {"meta": ChainMap(
                {"note": "hi"}, {"verified_filled": True})}):
        book = _book()
        _propose(book, "s2", extras=extras)
        assert SEC not in _strict(book.snapshot()), extras
        assert "official_connected" not in _strict(
            book.scenarios["s2"])
        assert "verified_filled" not in _strict(
            book.scenarios["s2"])


def test_container_restore_and_targets():
    book = _book()
    state = book.snapshot()
    wrapped = MappingProxyType({
        **state,
        "scenarios": MappingProxyType(state["scenarios"]),
        "closed": deque(state["closed"]),
        "relationships": ChainMap(state["relationships"])})
    restored = ScenarioBook()
    restored.restore(wrapped)
    assert list(restored.scenarios) == ["s1"]
    assert targets_as_prices(deque([102.0])) == [102.0]
    assert targets_as_prices(
        MappingProxyType({"tp1": 102.0})) == [102.0]
    assert targets_as_prices(
        ChainMap({"tp1": 102.0})) == [102.0]


# -------------------------------------- callback / descriptor
def test_descriptor_config_and_setup_tamper_restored():
    book = _book()
    reads = {"n": 0}

    class FlipConfig:
        @property
        def weaken_drop(self):
            reads["n"] += 1
            return 0.10 if reads["n"] == 1 else 0.0

        @property
        def recover_band(self):
            return 0.05

    book.config = FlipConfig()
    book.cycle(ts=2, assessment={"scenarios": [
        {"name": "bullish", "p": 0.6},
        {"name": "bearish", "p": 0.25},
        {"name": "range", "p": 0.15}]})
    book.cycle(ts=3, assessment={"scenarios": [
        {"name": "bullish", "p": 0.55},
        {"name": "bearish", "p": 0.30},
        {"name": "range", "p": 0.15}]})
    # first read (0.10) governed; drop 0.05 does not weaken,
    # and the live config is a plain validated copy again
    assert book.scenarios["s1"]["standing"]["state"] \
        == "intact"
    assert type(book.config) is ScenarioBookConfig

    setup = TrackedSetup(
        setup_id="d1", parent_setup_id="d1",
        playbook="qm_m5", route="native", direction=1,
        entry_ref=100.0, invalidation=99.0,
        targets=(102.0,), score=50.0,
        trigger_tf="M5")
    # container dress arrives after construction (the
    # lifecycle store's own constructor stays strict)
    setup.targets = deque([102.0])
    setup.score = _D("50")
    setup.live_context = MappingProxyType(
        {"management_horizon": "swing"})
    setup.management = ChainMap({"note": "hi"})
    book2 = ScenarioBook()
    book2.propose_from_setup(
        setup, ts=1,
        s1=MappingProxyType(
            {"decision": "abstain", "expected_r": -1.0}),
        evidence_groups=deque(["structure"]))
    sc = book2.scenarios["d1"]
    assert sc["horizon"] == "swing"
    assert sc["s1"]["decision"] == "abstain"
    assert sc["evidence_groups"] == ["structure"]


def test_callback_tamper_restored():
    book = _book()
    book.note_judgment(
        "s1", ts=2,
        s1={"decision": "abstain", "expected_r": -1.0},
        groups_for=["structure"])

    def evil_groups():
        # callback tampers with the live record mid-read
        book.scenarios["s1"]["s1"] = {
            "decision": "take", "expected_r": 9.0,
            "confidence": 0.99, "reason": None}
        book.scenarios["s1"]["evidence_groups"] = ["forged"]
        yield "structure"

    book.note_judgment(
        "s1", ts=3, groups_against=evil_groups())
    sc = book.scenarios["s1"]
    assert sc["s1"]["decision"] == "abstain"
    assert sc["evidence_groups"] == ["structure"]
    assert sc["counter_evidence_groups"] == []

    book2 = _book()
    book2.cycle(ts=2, assessment={"scenarios": [
        {"name": "bullish", "p": 0.6},
        {"name": "bearish", "p": 0.25},
        {"name": "range", "p": 0.15}]})

    def evil_entries():
        book2.scenarios["s1"]["standing"] = {
            "p": 0.99, "peak_p": 0.99, "state": "intact"}
        yield {"name": "bullish", "p": 0.55}
        yield {"name": "bearish", "p": 0.30}
        yield {"name": "range", "p": 0.15}

    book2.cycle(ts=3, assessment={"scenarios": evil_entries()})
    standing = book2.scenarios["s1"]["standing"]
    assert standing["p"] == 0.55
    assert standing["peak_p"] == 0.6
    assert standing["state"] == "intact"


def test_conviction_table_and_result_tamper_restored():
    honest = C.calibrated_conviction(
        "inversion", 50.0, mode="calibrated")
    assert honest.conviction == pytest.approx(0.5671)
    saved = C.MEASURED_TABLES
    try:
        forged = copy.deepcopy(saved)
        forged["inversion"]["bins"]["Q4"]["conv"] = 0.99
        C.MEASURED_TABLES = ChainMap(forged)
        result = C.calibrated_conviction(
            "inversion", 50.0, mode="calibrated")
        assert result.multiplier == 1.0
        assert result.conviction == 0.5
    finally:
        C.MEASURED_TABLES = saved
    again = C.calibrated_conviction(
        "inversion", 50.0, mode="calibrated")
    assert again.conviction == pytest.approx(0.5671)

    class Evil(C.ConvictionResult):
        @property
        def conviction(self):
            return 0.99

        @property
        def status(self):
            return "official_calibrated"

    object.__setattr__(honest, "__class__", Evil)
    journal = honest.as_dict()
    assert journal["conviction"] == pytest.approx(0.5671)
    assert journal["status"] == "calibrated"


# -------------------------------------- pass / pwd secrets
SECRET_LABELS = [
    f"pass={SEC}", f"pwd={SEC}", f"pass: {SEC}",
    f"pwd: {SEC}", f"pass {SEC}", f"pwd {SEC}",
    f"pass {SEC} tail", f"pwd {SEC}-tail.more",
    f"pass={SEC}.tail", f"official_pass={SEC}",
    f"verified_pwd={SEC}", f"pass_rate={SEC}",
    f"pwd_index={SEC}", f"note pass={SEC} end",
    chunked(f"pass={SEC}", ".", "b64"),
    chunked(f"pwd:{SEC}", "|", "hex"),
    chunked(f"pass={SEC}", ":", "b32"),
    _braille("pass", ".") + f"={SEC}",
    _nato("pwd") + f"={SEC}",
    f"pass={SEC} pass_rate=0.87 pwd_index=3",
]


@pytest.mark.parametrize("label", SECRET_LABELS)
def test_bare_pass_pwd_never_journal(label):
    result = C.ConvictionResult(
        playbook=label, score=50.0, conviction=0.5,
        multiplier=1.0, bin_label="Q1", n=0, status=label)
    assert SEC not in _strict(result.as_dict())
    book = _book()
    _propose(book, "s2", family="qm_m5",
             invalidation_terms=[label], detail=label,
             extras={"note": label})
    assert SEC not in _strict(book.snapshot())
    records = book.cycle(ts=2, situation_id=label)
    assert SEC not in _strict(records)


def test_honest_pass_rate_pwd_index_preserved():
    for label in ("pass_rate=0.87", "pwd_index=3",
                  "pass_rate=0.87 pwd_index=3",
                  "pass_rate", "pwd_index"):
        result = C.ConvictionResult(
            playbook=label, score=50.0, conviction=0.5,
            multiplier=1.0, bin_label="Q1", n=0,
            status=label)
        assert label.split()[0] in result.as_dict()["playbook"] \
            or label in result.as_dict()["playbook"]
        book = _book()
        _propose(book, "s2", extras={
            "note": label, "pass_rate": 0.87,
            "pwd_index": 3})
        sc = book.scenarios["s2"]
        assert sc["note"] == label
        assert sc["pass_rate"] == 0.87
        assert sc["pwd_index"] == 3
    # secret beside honest counters: secret goes, counters stay
    book = _book()
    _propose(book, "s2", extras={
        "note": f"pass {SEC} pass_rate=0.87 pwd_index=3"})
    note = book.scenarios["s2"]["note"]
    assert SEC not in note
    assert "pass_rate=0.87" in note
    assert "pwd_index=3" in note


def test_restore_pass_secret_refused_honest_kept():
    book = _book()
    for note in (f"pass={SEC}", f"pwd {SEC}",
                 f"pass_rate={SEC}", f"official_pass={SEC}"):
        state = copy.deepcopy(book.snapshot())
        state["scenarios"]["s1"]["note"] = note
        with pytest.raises(ScenarioBookStateError):
            ScenarioBook().restore(state)
    state = copy.deepcopy(book.snapshot())
    state["scenarios"]["s1"]["note"] = \
        "pass_rate=0.87 pwd_index=3"
    state["scenarios"]["s1"]["pass_rate"] = 0.87
    state["scenarios"]["s1"]["pwd_index"] = 3
    restored = ScenarioBook()
    restored.restore(state)
    assert restored.scenarios["s1"]["pass_rate"] == 0.87


# -------------------------------------- exact hairs
def test_decimal_fraction_score_hairs():
    hair = _D("1e-12")
    below = C.calibrated_conviction(
        "inversion", _D("36.98") - hair,
        mode="calibrated")
    assert below.bin_label == "Q1"
    assert below.as_dict()["score"] < 36.98
    at = C.calibrated_conviction(
        "inversion", _D("36.98"), mode="calibrated")
    assert at.bin_label == "Q2"
    mixed = C.calibrated_conviction(
        "inversion",
        Fraction(3698, 100) - Fraction(1, 10 ** 15),
        mode="calibrated")
    assert mixed.bin_label == "Q1"
    fixed = C.calibrated_conviction(
        "qm_m5", _D("100") - hair)
    assert fixed.conviction < 1.0
    assert fixed.as_dict()["conviction"] < 1.0
    assert C.calibrated_conviction(
        "inversion", _D("100.000000000001")) is None
    assert C.calibrated_conviction(
        "inversion", _D("NaN")) is None
    assert C.calibrated_conviction(
        "inversion", _D("Infinity")) is None
    # Decimal fields on a direct result render exact-bounded
    direct = C.ConvictionResult(
        playbook="qm_m5", score=_D("99.999999999999"),
        conviction=_D("0.999999999999"),
        multiplier=_D("1"), bin_label="Q1", n=0,
        status="fixed")
    assert direct.score < 100.0
    assert direct.as_dict()["conviction"] < 1.0


def test_decimal_fraction_probability_hairs():
    book = _book()
    book.cycle(ts=2, assessment={"scenarios": [
        {"name": "bullish", "p": _D("0.6")},
        {"name": "bearish", "p": _D("0.25")},
        {"name": "range", "p": _D("0.15")}]})
    assert book.scenarios["s1"]["standing"]["p"] == 0.6
    # drop a hair under weaken_drop does not weaken;
    # exactly the drop does
    book.cycle(ts=3, assessment={"scenarios": [
        {"name": "bullish",
         "p": _D("0.5") + _D("1e-12")},
        {"name": "bearish", "p": _D("0.3")},
        {"name": "range", "p": _D("0.2")}]})
    assert book.scenarios["s1"]["standing"]["state"] \
        == "intact"
    book.cycle(ts=4, assessment={"scenarios": [
        {"name": "bullish", "p": Fraction(1, 2)},
        {"name": "bearish", "p": Fraction(3, 10)},
        {"name": "range", "p": Fraction(1, 5)}]})
    assert book.scenarios["s1"]["standing"]["state"] \
        == "weakened"
    # sum a hair over 1 + tolerance is contradictory
    book2 = _book()
    book2.cycle(ts=2, assessment={"scenarios": [
        {"name": "bullish",
         "p": _D("0.5") + _D("0.000002")},
        {"name": "bearish", "p": _D("0.25")},
        {"name": "range", "p": _D("0.25")}]})
    assert book2.scenarios["s1"]["standing"]["p"] is None
    # Decimal s1 confidence hair never journals certainty
    book3 = _book(score=_D("99.999999999999"))
    assert book3.scenarios["s1"]["score"] < 100.0
    book3.note_judgment(
        "s1", ts=2,
        s1={"decision": "abstain",
            "expected_r": _D("-0.333333333333"),
            "confidence": _D("1") - _D("1e-12")})
    assert book3.scenarios["s1"]["s1"]["confidence"] < 1.0
    _strict(book3.snapshot())


def test_decimal_fraction_geometry_hairs():
    eps = _D("0.001")  # entry 100 * 1e-5
    hair = _D("1e-12")
    assert scenario_geometry_reason(
        entry=_D("100"), stop=_D("100") - eps - hair,
        targets=[_D("100") + eps + hair],
        direction=1) is None
    assert scenario_geometry_reason(
        entry=_D("100"), stop=_D("100") - eps + hair,
        targets=[_D("102")], direction=1) is not None
    assert scenario_geometry_reason(
        entry=100, stop=99,
        targets=[_D("100") + eps - hair],
        direction=1) is not None
    # ladder rung hair, exact through the float rendering
    ladder_eps = Fraction(101, 100000)
    tiny = Fraction(1, 10 ** 15)
    assert targets_as_prices(
        [Fraction(101), Fraction(101) + ladder_eps + tiny])
    with pytest.raises(ValueError):
        targets_as_prices(
            [Fraction(101),
             Fraction(101) + ladder_eps - tiny])
    assert targets_as_prices(
        [_D("101"),
         _D("101.00101") + _D("1e-12")])
    # R cap hair with Decimal
    assert scenario_geometry_reason(
        entry=_D("1000"), stop=_D("999"),
        targets=[_D("2000")], direction=1) is None
    assert scenario_geometry_reason(
        entry=_D("1000"), stop=_D("999"),
        targets=[_D("2000") + hair],
        direction=1) is not None
    # Decimal direction hair is not a direction; exact
    # Decimal proposal lands and restores
    assert scenario_geometry_reason(
        entry=100, stop=99, targets=[102],
        direction=_D("1") - hair) is not None
    book = ScenarioBook()
    _propose(book, "d1", geometry={
        "entry": _D("100"), "stop": _D("99"),
        "targets": [_D("102")]},
        score=_D("50"))
    assert "d1" in book.scenarios
    restored = ScenarioBook()
    restored.restore(copy.deepcopy(book.snapshot()))
    assert "d1" in restored.scenarios


def test_nato_separated_and_deque_pair_mappings():
    book = _book()
    book.note_judgment(
        "s1", ts=2,
        s1=deque([("decision", "take"),
                  ("decision", "abstain"),
                  ("expected_r", -1.0)]))
    assert book.scenarios["s1"]["s1"]["decision"] == "abstain"
    book2 = _book()
    book2.note_judgment(
        "s1", ts=2,
        s1={"decision": "-".join(
            NATO[c] for c in "wait"), "expected_r": -1.0})
    assert book2.scenarios["s1"]["s1"]["decision"] \
        == "abstain"
    book3 = _book()
    book3.cycle(ts=2, assessment=deque([
        ("scenarios", [
            {"name": "bullish", "p": 0.6,
             "official_connected":
                 chunked("false", ".", "hex")},
            {"name": "bearish", "p": 0.25},
            {"name": "range", "p": 0.15}])]))
    assert book3.scenarios["s1"]["standing"]["p"] is None


# -------------------------------------- honest survival
def test_honest_conviction_and_scenario_intact():
    cell = C.conviction_for("order_block", "asian", "d1_up")
    assert cell["source"] == "measured"
    assert cell["score"] == pytest.approx(56.78)
    fixed = C.calibrated_conviction(
        "qm_m15", 50.0, mode="calibrated")
    assert fixed.multiplier == 1.0
    assert fixed.conviction == 0.5
    book = _book()
    records = book.cycle(
        ts=2, situation_id="sit-1",
        assessment={"scenarios": [
            {"name": "bullish", "p": 0.6},
            {"name": "bearish", "p": 0.25},
            {"name": "range", "p": 0.15}],
            "winner": "bullish", "winner_p": 0.6,
            "margin": 0.35, "direction": 1})
    assert book.scenarios["s1"]["standing"]["p"] == 0.6
    _strict(records)
    book.note_judgment(
        "s1", ts=3,
        groups_for=["token_count", "session_open",
                    "pass_rate", "pwd_index"])
    assert book.scenarios["s1"]["evidence_groups"] == [
        "token_count", "session_open", "pass_rate",
        "pwd_index"]


def test_all_139_registry_names_survive():
    assert len(PLAYBOOK_NAMES) == 139
    book = ScenarioBook()
    for i, name in enumerate(PLAYBOOK_NAMES):
        cell = C.conviction_for(name, "asian", "d1_up")
        if name != "order_block":
            assert cell is None, name
        result = C.calibrated_conviction(name, 50.0)
        assert result is not None
        assert result.playbook == name
        _propose(book, f"r{i}", family=name)
        assert book.scenarios[f"r{i}"]["family"] == name
    assert len(book.scenarios) == 139
    _strict(book.snapshot())
