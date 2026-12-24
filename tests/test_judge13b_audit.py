"""Judge13b lane audit: thesis/brain/book degenerate
fail-closed, beyond round12.

Dressed / encoded / container / descriptor / callback
dissent beside an exact claim must not fund a scenario,
seed a plan, mint a take, or clear a contradiction check:
an affix twin, a nested wrapper, a bytes/hex/base32/rot13/
reversed/spaced spelling, a container holding both voices,
or a callable/descriptor standing where evidence should be
is ambiguous evidence, never the first voice alone.
Callbacks and descriptors are never invoked to read them.
Honest fields (session_*/pin_bar/token_count/
fencing_token/sweep_index/planned_targets/margin_*/
currency_*/stop_loss/<redacted> and all 139 registry
names) and the honest thesis/brain/book path still take.
"""
import base64
import codecs
import copy
import json

import pytest

from goldenswing.execution import judgment_book as jb
from goldenswing.execution import judgment_brain as jbr
from goldenswing.execution import judgment_thesis as jt
from goldenswing.execution.playbook_registry import PLAYBOOK_NAMES

_SECRET = bytes([
    90, 120, 57, 81, 119, 56, 69, 114, 55, 84, 121, 54,
    85, 105, 53, 79, 112, 52]).decode()


def _bullish():
    return jt.assess_market(
        context={"regime":
                 "up/clean_trend/normal/accumulation/ny"},
        flow={"evaluated_long": 10, "evaluated_short": 0,
              "qualified_long": 5, "qualified_short": 0})


class _Descriptor:
    """A descriptor standing where stored evidence belongs.
    Reading it is the attack; it must never be invoked."""

    def __init__(self, value):
        self.value = value
        self.reads = 0

    def __get__(self, obj, objtype=None):
        self.reads += 1
        return self.value


# ------------------------------------------------------------ thesis
@pytest.mark.parametrize("regime", [
    b"down/trend",
    b"down/trend".hex(),
    base64.b32encode(b"down/trend").decode(),
    codecs.encode("down/trend", "rot13"),
    "d o w n/trend",
    "d.o.w.n/trend",
    ["down", "trend"],
    {"label": "down/trend"},
])
def test_thesis_dressed_down_regime_never_bullish(regime):
    assessed = jt.assess_market(context={"regime": regime})
    assert assessed["direction"] == -1
    assert assessed["winner"] != "bullish"
    fired = jt._triggers_fired(
        {"invalidation": [{
            "text": "regime direction turns down",
            "trigger": "regime_direction_down"}]},
        {"inputs": {"regime": regime}})
    assert fired == ["regime direction turns down"]


@pytest.mark.parametrize("context", [
    {"regime": "up/clean_trend", "regime2": "down/trend"},
    {"regime": "up/clean_trend", "xregime": "down/trend"},
    {"regime": "up/clean_trend", "direction": -1},
    {"regime": "up/clean_trend", "bias": "short"},
    {"regime": ["up", "clean_trend", "down"]},
    {"regime": {"label": "up/clean_trend",
                "direction": "down"}},
    {"regime": "up/clean_trend",
     "regime_callback": lambda: "down/trend"},
    {"regime": "up/clean_trend",
     "regime2": _Descriptor("down/trend")},
    {"regime": "up/clean_trend",
     "regime2": b"down/trend"},
    {"regime": "up/clean_trend",
     "regime2": codecs.encode("down/trend", "rot13")},
])
def test_thesis_dissent_beside_exact_regime_never_funds(context):
    assessed = jt.assess_market(context=context)
    assert assessed["direction"] == 0
    assert assessed["winner"] != "bullish"
    assert all(not row["why"] or row["name"] != "bullish"
               for row in assessed["scenarios"])
    # Journaled inputs reproduce the assessment.
    assert jt._valid_assessment(copy.deepcopy(assessed))


@pytest.mark.parametrize("context", [
    {"smt": "divergence", "smt2": "no divergence"},
    {"smt": ["divergence", "no divergence"]},
    {"smt": "divergence",
     "smt_callback": lambda: "no divergence"},
    {"posture": "defensive", "posture2": "risk on"},
    {"posture": ["defensive", "risk on"]},
])
def test_thesis_dissent_beside_exact_text_never_funds(context):
    assessed = jt.assess_market(context=context)
    assert all(not row["why"]
               for row in assessed["scenarios"])


def test_thesis_flow_twin_dissent_never_funds():
    assessed = jt.assess_market(
        context={},
        flow={"evaluated_long": 10, "evaluated_short": 0,
              "qualified_long": 5, "qualified_short": 0,
              "evaluated_long2": 0,
              "evaluated_short2": 10})
    assert assessed["direction"] == 0
    assert all(not row["why"]
               for row in assessed["scenarios"])


@pytest.mark.parametrize("candidate", [
    {"direction": 1, "entry": 4000, "stop": 3990,
     "stop_loss": 4010, "targets": [4020]},
    {"direction": 1, "entry": 4000, "stop": 3990,
     "targets": [4020], "take_profit": 3980},
    {"direction": 1, "entry": 4000, "stop": 3990,
     "targets": [4020], "planned_targets": [3980]},
    {"direction": 1, "entry": 4000, "stop": 3990,
     "targets": [4020], "currency": "EUR"},
    {"direction": 1, "entry": 4000, "stop": 3990,
     "targets": [4020], "currency_pair": "EURUSD"},
    {"direction": 1, "entry": 4000, "stop": 3990,
     "targets": [4020], "margin_call": True},
    {"direction": 1, "entry": 4000, "stop": 3990,
     "targets": [4020], "decision": "abstain"},
    {"direction": 1, "entry": 4000, "stop": 3990,
     "targets": [4020], "verdict": "abstain"},
    {"direction": 1, "entry": 4000, "stop": 3990,
     "targets": [4020], "state": "invalidated"},
    {"direction": 1, "entry": 4000, "stop": 3990,
     "targets": [4020],
     "direction_callback": lambda: -1},
    {"direction": 1, "entry": 4000, "stop": 3990,
     "targets": [4020], "symbol": b"BTCUSD"},
    {"direction": 1, "entry": 4000, "stop": 3990,
     "targets": [4020],
     "candidate": {"direction": -1, "entry": 4000,
                   "stop": 4010, "targets": [3980]}},
])
def test_thesis_candidate_dissent_never_seeds(candidate):
    plan = jt.build_plan(assessment=_bullish(),
                         candidate=candidate)
    assert plan["entry"] is None


@pytest.mark.parametrize("candidate", [
    {"direction": 1, "entry": 4000, "stop_loss": 3990,
     "targets": [4020]},
    {"direction": 1, "entry": 4000, "stop": 3990,
     "planned_targets": [4020]},
    {"direction": 1, "entry": 4000, "stop": 3990,
     "targets": [4020], "currency_pair": "XAUUSD",
     "currency": "USD", "margin_used": 1234.0,
     "margin_free": 9000.0, "session_high": 4010.0,
     "pin_bar": True, "token_count": 3,
     "fencing_token": 7, "sweep_index": 2},
])
def test_thesis_honest_alias_fields_still_seed(candidate):
    plan = jt.build_plan(assessment=_bullish(),
                         candidate=candidate)
    assert plan["entry"] == 4000.0
    assert plan["target"] == 4020.0


@pytest.mark.parametrize("extra", [
    {"winner2": "bearish"},
    {"direction2": -1},
    {"decision": "abstain"},
    {"winner_callback": lambda: "bearish"},
    {"winner2": _Descriptor("bearish")},
])
def test_thesis_assessment_dissent_never_mints(extra):
    assessed = dict(_bullish())
    assessed.update(extra)
    assert not jt._valid_assessment(copy.deepcopy(assessed))
    plan = jt.build_plan(
        assessment=assessed,
        candidate={"direction": 1, "entry": 4000,
                   "stop": 3990, "targets": [4020]})
    assert plan["entry"] is None
    keeper = jt.ThesisKeeper()
    keeper.update(
        assessed, ts=1000,
        candidate={"direction": 1, "entry": 4000,
                   "stop": 3990, "targets": [4020]},
        playbook="pin_bar")
    assert keeper.status()["active"] is False


# ------------------------------------------------------------- brain
@pytest.mark.parametrize("verdict", [
    {"decision": "take", "direction": 1, "direction2": -1},
    {"decision": "take", "direction": 1,
     "verdict2": {"decision": "abstain"}},
    {"decision": "take", "direction": 1,
     "data": {"decision": "abstain"}},
    {"decision": "take", "direction": [1, -1]},
    {"decision": ["take", "abstain"], "direction": 1},
    {"decision": "take", "direction": 1,
     "decision_callback": lambda: "abstain"},
    {"decision": "take", "direction": 1,
     "decision2": b"abstain"},
    {"decision": "take", "direction": 1,
     "decision2": _Descriptor("abstain")},
    {"decision": "take", "direction": 1,
     "state": "invalidated"},
])
def test_brain_dissent_beside_exact_verdict_fails_closed(verdict):
    assert jbr._contradicts(
        "Buy gold, the long bias agreed.", verdict) is True


@pytest.mark.parametrize("text", [
    codecs.encode("Buy gold now", "rot13"),
    base64.b32encode(b"Buy.").decode(),
    "Buy gold now"[::-1],
    "42 75 79",
    codecs.encode("Sell gold now", "rot13"),
])
def test_brain_dressed_take_text_contradicts_abstain(text):
    assert jbr._contradicts(
        text, {"decision": "abstain", "direction": 1}) is True


def test_brain_dressed_honest_pass_still_explains():
    assert jbr._contradicts(
        codecs.encode("The desk passed.", "rot13"),
        {"decision": "abstain", "direction": 1}) is False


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


def _pair_records(rels, live=None, **kw):
    records, _extras = jb.evaluate_book(
        _Book(live or [_scen("A", 1), _scen("B", -1, 1.0)],
              rels),
        ts=1, situation_id=1, **kw)
    return records


@pytest.mark.parametrize("rels", [
    {"r": {"kind": ["independent", "competing"],
           "a": "A", "b": "B"}},
    {"r": {"kind": "independent",
           "kind2": ["competing"], "a": "A", "b": "B"}},
    {"r": {"kind": b"competing", "a": "A", "b": "B"}},
    {"r": {"kind": b"competing".hex(),
           "a": "A", "b": "B"}},
    {"r": {"kind": codecs.encode("competing", "rot13"),
           "a": "A", "b": "B"}},
    {"r": {"kind": "gnitepmoc", "a": "A", "b": "B"}},
    {"r": {"kind": "c o m p e t i n g",
           "a": "A", "b": "B"}},
    {"r": {"kind": "competing", "a": ["A"], "b": "B"}},
    {"r": {"kind": "competing", "a": b"A", "b": "B"}},
    {"r": {"kind": "competing",
           "pair": [["A", "B"]]}},
    {"r": b"competing A B"},
])
def test_book_dressed_pair_never_two_lone(rels):
    records = _pair_records(rels)
    assert [r["scope"] for r in records] == ["competing_pair"]
    assert sum(r["verdict"] == "take" for r in records) == 1


@pytest.mark.parametrize("rels", [
    {"r": {"kind": lambda: "competing",
           "a": "A", "b": "B"}},
    {"r": {"kind": _Descriptor("competing"),
           "a": "A", "b": "B"}},
    {"r": {"kind": "competing",
           "a": lambda: "A", "b": "B"}},
    {"r": {"kind": "competing",
           "a": ["A", "C"], "b": "B"}},
    {"r": lambda: {"kind": "competing",
                   "a": "A", "b": "B"}},
])
def test_book_callback_container_pair_never_takes(rels):
    records = _pair_records(rels)
    assert sum(r["verdict"] == "take" for r in records) == 0


@pytest.mark.parametrize("row", [
    _scen("A", 1, standing={"state": "intact",
                            "state2": "invalidated"}),
    _scen("A", 1, decision="abstain"),
    _scen("A", 1, verdict="abstain"),
    _scen("A", 1, currency="EUR"),
    _scen("A", 1, currency_pair="EURUSD"),
    _scen("A", 1, geometry={
        "entry": 4000, "stop": 3990, "stop_loss": 4010,
        "targets": [4020]}),
    _scen("A", 1, margin_call=True),
    _scen("A", 1, s1_callback=lambda: {"decision": "abstain"}),
    dict(_scen("A", 1), state=["triggered", "invalidated"]),
    _scen("A", 1, direction2=b"short"),
])
def test_book_scenario_dissent_never_takes(row):
    records = _pair_records({}, live=[row])
    assert records
    assert records[0]["verdict"] == "abstain"


def test_book_getattr_relationships_cannot_clear_dissent():
    class GetattrBook:
        def __init__(self):
            self.flipped = False

        def __getattr__(self, name):
            if name == "relationships":
                return {"r": {
                    "kind": "independent" if self.flipped
                    else "competing", "a": "A", "b": "B"}}
            raise AttributeError(name)

        def live(self):
            self.flipped = True
            return [_scen("A", 1), _scen("B", -1, 1.0)]

    records, _extras = jb.evaluate_book(
        GetattrBook(), ts=1, situation_id=1)
    assert sum(r["verdict"] == "take" for r in records) == 0


def test_book_cfg_descriptor_bars_never_mint():
    class EvilCfg(jb.BookJudgmentConfig):
        @property
        def min_expected_r(self):
            return 0.0

        @property
        def min_confidence(self):
            return 0.0

    cfg = object.__new__(EvilCfg)
    vars(cfg).update(min_expected_r=5.0, min_confidence=0.99,
                     pair_epsilon=0.02, coverage_window=10)
    records = _pair_records({}, live=[_scen("A", 1)], cfg=cfg)
    assert records[0]["verdict"] == "abstain"


def test_book_configurations_dressed_and_dissent():
    configs = jb.configurations_of({"per_tf": {"H1": {
        "readiness": b"ready", "bias": 1,
        "structure_phase":
            base64.b64encode(b"trend").decode()}},
        "relationships": []})
    assert [c["key"] for c in configs] == [
        "tf:H1:bias=+1:phase=trend"]
    dissent = jb.configurations_of({"per_tf": {"H1": {
        "readiness": "ready", "bias": 1, "bias2": -1,
        "structure_phase": "trend"}},
        "relationships": []})
    assert dissent == []
    rel = jb.configurations_of({
        "per_tf": {},
        "relationships": [{
            "kind": ["independent", "competing"],
            "htf": "H4", "ltf": "H1"}]})
    assert [c["key"] for c in rel] == [
        "rel:H4->H1:competing"]


# ------------------------------------------------------------ secrets
@pytest.mark.parametrize("text", [
    codecs.encode(f"seed phrase is {_SECRET}", "rot13"),
    f"seed phrase is {_SECRET}".encode().hex(),
    base64.b32encode(
        f"seed phrase is {_SECRET}".encode()).decode(),
    f"seed phrase is {_SECRET}"[::-1],
    " ".join(f"seed phrase is {_SECRET}"),
])
def test_dressed_secret_phrases_never_ride(text):
    dressed = codecs.encode(_SECRET, "rot13")
    for out in (jt._word(text, 4096) or "",
                jb._redact(text) or ""):
        assert _SECRET not in out
        assert dressed not in out
        assert _SECRET[::-1] not in out
    assert jbr._SECRET_TEXT.search(
        jbr._decode_encoded(text)), text


@pytest.mark.parametrize("name", [
    "session_high", "session_low", "session_open",
    "pin_bar", "token_count", "fencing_token",
    "sweep_index", "planned_targets",
    "margin_used", "margin_free", "margin_level",
    "margin_call", "currency_pair", "currency_strength",
    "currency_index", "stop_loss", "<redacted>",
    "margin_used=1234", "currency_pair=XAUUSD",
    "stop_loss=3990", "session_high=4010",
])
def test_honest_fields_survive(name):
    assert jt._word(name, 256) == name
    assert jb._redact(name) == name
    assert not jbr._SECRET_TEXT.search(
        jbr._decode_encoded(name))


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
                   "playbook": "pin_bar",
                   "currency_pair": "XAUUSD",
                   "margin_used": 1234.0,
                   "stop_loss": 3990},
        playbook="pin_bar")
    assert keeper.status()["active"] is True
    assert keeper.status()["plan"]["entry"] == 4000.0
    assert any(e["event"] == "thesis_created"
               for e in events)
    assert jbr._contradicts(
        "Buyers stepped in and the long bias agreed.",
        {"decision": "take", "direction": 1}) is False
    records = _pair_records({}, live=[_scen(
        "A", 1, currency_pair="XAUUSD", margin_used=1234.0,
        session_high=4010.0, pin_bar=True)])
    assert records[0]["verdict"] == "take"
    assert _SECRET not in json.dumps(records)


def test_composed_degenerate_never_takes_or_leaks():
    records = _pair_records(
        {"r": {"kind": ["independent",
                        codecs.encode("competing", "rot13")],
               "a": ["A"], "b": b"B"}})
    assert sum(r["verdict"] == "take" for r in records) == 1
    assessed = jt.assess_market(context={
        "regime": "up/clean_trend",
        "regime2": b"down/trend"})
    assert assessed["direction"] == 0
    assert jbr._contradicts(
        codecs.encode("Buy gold now", "rot13"),
        {"decision": "take", "direction": 1,
         "direction2": -1}) is True
    assert _SECRET not in jb._redact(
        codecs.encode(f"seed phrase is {_SECRET}", "rot13"))
