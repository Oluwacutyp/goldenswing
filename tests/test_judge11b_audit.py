"""Judge11b lane audit: thesis/brain/book degenerate
fail-closed, beyond round10.

Plain-English synonym/plural/compound/reversed and
double-encoded vocabulary must not hide dissent or mint a
thesis/book verdict; a set-subclass or live() callback
must not erase a competing pair; Decimal/Fraction hair
below a bar must not round up over it; foreign-scale or
foreign-symbol geometry beside gold must not seed/take;
session/cookie/Basic/compound/double-encoded secrets
must not ride thesis text or book records.  Honest
vocabulary and exact Decimal/Fraction geometry keep
working.
"""
import base64
import copy
import json
from decimal import Decimal
from fractions import Fraction

import pytest

from goldenswing.execution import judgment_book as jb
from goldenswing.execution import judgment_brain as jbr
from goldenswing.execution import judgment_thesis as jt

_SECRET = "a" * 12


def _b64(text):
    return base64.b64encode(text.encode()).decode()


# ------------------------------------------------------------ thesis
@pytest.mark.parametrize("regime", [
    "downtrend/trend/normal/late/ny", "falling/trend",
    "bears/trend", "shorts/trend", "south/trend",
    "lower/trend", "down-trend/trend", "trend-down/trend",
    "nwod/trend", _b64("down/trend"),
    _b64(_b64("down/trend")),
])
def test_thesis_down_synonyms_never_bullish(regime):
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
    ("down/trending", "trend"), ("down/ranging", "range"),
    ("down/sideways", "range"),
    ("down/consolidation", "range"),
    ("down/reversing", "reversal"),
    ("down/break-out", "breakout"),
])
def test_thesis_structure_synonyms(regime, structure):
    assert jt._parse_regime_label(regime)["structure"] \
        == structure


@pytest.mark.parametrize("smt", [
    "nope divergence", "divergence: nope",
    "pseudo-divergence", "un-divergence",
    "divergence is fictional", "divergence is a myth",
    "divergence hallucinated", "divergence? nah",
])
def test_thesis_smt_negation_synonyms_do_not_fund(smt):
    assessed = jt.assess_market(context={"smt": smt})
    assert all(not row["why"]
               for row in assessed["scenarios"])


@pytest.mark.parametrize("text", [
    f"session={_SECRET}", f"Cookie: session={_SECRET}",
    f"csrfToken={_SECRET}", f"password: is {_SECRET}",
    f"password is: {_SECRET}",
    _b64(_b64("Bearer " + _SECRET)),
])
def test_thesis_next_secret_dress_redacted(text):
    assert _SECRET not in (jt._word(text, 256) or "")


def _bullish():
    return jt.assess_market(
        context={"regime":
                 "up/clean_trend/normal/accumulation/ny"},
        flow={"evaluated_long": 10, "evaluated_short": 0,
              "qualified_long": 5, "qualified_short": 0})


def test_thesis_foreign_symbol_never_seeds_plan():
    plan = jt.build_plan(
        assessment=_bullish(),
        candidate={"direction": 1, "entry": 65000,
                   "stop": 64000, "targets": [67000],
                   "symbol": "BTCUSD", "playbook": "btc"})
    assert plan["entry"] is None
    plan = jt.build_plan(
        assessment=_bullish(),
        candidate={"direction": "long",
                   "entry": Decimal(4000),
                   "stop": Fraction(3990, 1),
                   "targets": [Decimal(4020)],
                   "symbol": "XAU/USD", "playbook": "pb"})
    assert plan["entry"] == 4000.0


def test_thesis_foreign_price_never_invalidates():
    keeper = jt.ThesisKeeper()
    keeper.update(
        _bullish(), ts=1000,
        candidate={"direction": 1, "entry": 4000,
                   "stop": 3990, "targets": [4020],
                   "playbook": "pb"}, playbook="pb")
    assert keeper.status()["active"] is True
    events = keeper.update(_bullish(), ts=2000, price=1.07)
    assert keeper.status()["active"] is True
    assert not any(e["event"] == "thesis_invalidated"
                   for e in events)
    # A gold-scale cross still invalidates (a fresh
    # thesis may form in the same cycle).
    events = keeper.update(_bullish(), ts=3000, price=3980)
    assert any(e["event"] == "thesis_invalidated"
               for e in events)


def test_thesis_restore_scale_incoherence_refused():
    keeper = jt.ThesisKeeper()
    keeper.update(
        _bullish(), ts=1000,
        candidate={"direction": 1, "entry": 4000,
                   "stop": 3990, "targets": [4020],
                   "playbook": "pb"}, playbook="pb")
    snap = keeper.snapshot()
    forged = copy.deepcopy(snap)
    forged["active"]["plan"].update(
        {"entry": 1.085, "invalidation_price": 1.08,
         "target": 1.10})
    with pytest.raises(jt.ThesisStateError):
        jt.ThesisKeeper().restore(forged)
    forged = copy.deepcopy(snap)
    forged["active"]["children"][0]["playbook"] = \
        f"session={_SECRET}"
    with pytest.raises(jt.ThesisStateError):
        jt.ThesisKeeper().restore(forged)
    # Honest snapshot still restores.
    assert jt.ThesisKeeper().restore(
        copy.deepcopy(snap))["active_thesis"] is not None


# ------------------------------------------------------------- brain
@pytest.mark.parametrize("text", [
    "Purchases gold.", "Buying gold is the move.",
    "Longs are the trade.", "Position long.", "gold buy",
    "buygold.", "longgold.", "yuB.",
    "Entries are warranted.", "Stacking longs is right.",
    "Lift the offer.", "Hit the bid.", "Get positioned.",
    "Gold should be bought.", "Buying is warranted.",
    "A long is warranted.", _b64(_b64("Buy.")),
    _b64(_b64("Take it.")),
])
def test_brain_synonym_plural_compound_imperatives(text):
    assert jbr._contradicts(
        text, {"decision": "abstain", "direction": 1}) is True


@pytest.mark.parametrize("direction", [
    "long", "bullish", "up", "+1", Fraction(1, 1),
])
def test_brain_direction_dress_keeps_opposite_check(direction):
    assert jbr._contradicts(
        "Sell gold.",
        {"decision": "take", "direction": direction}) is True
    assert jbr._contradicts(
        "Direction is short.",
        {"decision": "take", "direction": direction}) is True


@pytest.mark.parametrize("decision", [
    "pass", "skip", "no_trade", "abstains", "passed",
])
def test_brain_decision_synonyms_are_abstain(decision):
    assert jbr._contradicts(
        "Buy.", {"decision": decision, "direction": 1}) is True
    assert jbr._contradicts(
        "The desk passed.",
        {"decision": decision, "direction": 1}) is False


@pytest.mark.parametrize("text", [
    "The desk passed.", "Passing was right.",
    "Skipping was right.",
])
def test_brain_pass_synonyms_contradict_take(text):
    assert jbr._contradicts(
        text, {"decision": "take", "direction": 1}) is True


@pytest.mark.parametrize("text", [
    f"session={_SECRET}", f"Cookie: session={_SECRET}",
    f"Basic {_SECRET}", f"accessToken={_SECRET}",
    f"clientSecret={_SECRET}", f"sessionId={_SECRET}",
    f"privateKey={_SECRET}", f"csrfToken={_SECRET}",
    f"auth={_SECRET}", _b64(_b64("Bearer " + _SECRET)),
])
def test_brain_next_secret_dress(text):
    assert jbr._SECRET_TEXT.search(jbr._decode_encoded(text))


@pytest.mark.parametrize("text", [
    # Producer structure vocabulary (battery74): the
    # structure always carries "session": "overlap" --
    # a bare session/auth keyword refused every honest
    # draft.  Trading prose and glued longer words are
    # not secret clauses.
    '{"session": "overlap"}',
    '{"session_bucket": "overlap"}',
    "the overlap session held and bias was with",
    "session overlap, closes accepted above the level",
    "an authentic displacement, the author of the move",
    "the secretary of the session high held",
])
def test_brain_session_vocabulary_not_secret(text):
    assert not jbr._SECRET_TEXT.search(
        jbr._decode_encoded(text)), text


@pytest.mark.parametrize("text", [
    # The same keywords carrying a secret-shaped value
    # still refuse, JSON dress included.
    '{"session": "' + _SECRET + '"}',
    "session is " + _SECRET,
    "auth " + _SECRET,
    "cookie " + _SECRET,
    "tokens=" + _SECRET,
])
def test_brain_session_secret_value_still_refused(text):
    assert jbr._SECRET_TEXT.search(
        jbr._decode_encoded(text)), text


def test_brain_descriptive_still_allowed():
    assert jbr._contradicts(
        "Buyers stepped in and the long bias agreed.",
        {"decision": "take", "direction": 1}) is False
    assert jbr._contradicts(
        "Buying was heavy before the desk passed.",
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


class _EvilSet(set):
    def __iter__(self):
        return iter([])

    def __len__(self):
        return 0


def test_book_set_subclass_cannot_hide_pair():
    records, _extras = jb.evaluate_book(
        _Book([_scen("A", 1), _scen("B", -1, 1.0)],
              _EvilSet({("competing", "A", "B")})),
        ts=1, situation_id=1)
    assert [r["scope"] for r in records] == ["competing_pair"]
    records, _extras = jb.evaluate_book(
        _Book([_scen("A", 1), _scen("B", -1, 1.0)],
              {"r": {"kind": "competing",
                     "pair": _EvilSet({"A", "B"})}}),
        ts=1, situation_id=1)
    assert [r["scope"] for r in records] == ["competing_pair"]


def test_book_live_callback_cannot_erase_pair():
    class EraseBook:
        def __init__(self):
            self.relationships = {
                "r": {"kind": "competing", "a": "A", "b": "B"}}

        def live(self):
            self.relationships = {}
            return [_scen("A", 1), _scen("B", -1, 1.0)]

    records, _extras = jb.evaluate_book(
        EraseBook(), ts=1, situation_id=1)
    assert [r["scope"] for r in records] == ["competing_pair"]
    assert sum(r["verdict"] == "take" for r in records) == 1


@pytest.mark.parametrize("kind", [
    "competing pairs", "competes", "opposites", "rivals",
    "versus_pair", "head-to-heads", "duels", "faceoffs",
    "counterparties", "either/or", "against_each_other",
    "in_conflict", "conflicts", "opposition_pair",
    _b64(_b64("competing")),
])
def test_book_pair_kind_synonyms_never_two_lone(kind):
    records, _extras = jb.evaluate_book(
        _Book([_scen("A", 1), _scen("B", -1, 1.0)],
              {"r": {"kind": kind, "a": "A", "b": "B"}}),
        ts=1, situation_id=1)
    assert [r["scope"] for r in records] == ["competing_pair"]
    assert sum(r["verdict"] == "take" for r in records) == 1


def test_book_decimal_fraction_hair_below_bar_abstains():
    records, _extras = jb.evaluate_book(
        _Book([_scen("A", 1, 2.0,
                     Decimal("0.14999999999999999"))], {}),
        ts=1, situation_id=1)
    assert records[0]["verdict"] == "abstain"
    records, _extras = jb.evaluate_book(
        _Book([_scen("A", 1, Fraction(499, 10000), 0.5)], {}),
        ts=1, situation_id=1)
    assert records[0]["verdict"] == "abstain"
    # Exact Decimal/Fraction evidence still takes.
    records, _extras = jb.evaluate_book(
        _Book([_scen("A", "long", Fraction(2, 1),
                     Decimal("0.5"))], {}),
        ts=1, situation_id=1)
    assert records[0]["verdict"] == "take"
    cfg = jb.BookJudgmentConfig(
        min_expected_r=Decimal("0.05000000000000001"))
    records, _extras = jb.evaluate_book(
        _Book([_scen("A", 1, 0.05)], {}),
        ts=1, situation_id=1, cfg=cfg)
    assert records[0]["verdict"] == "abstain"


def test_book_foreign_symbol_and_pair_scale_abstain():
    records, _extras = jb.evaluate_book(
        _Book([_scen(
            "A", 1, symbol="EURUSD",
            geometry={"entry": 1.085, "stop": 1.08,
                      "targets": [1.10]})], {}),
        ts=1, situation_id=1)
    assert records[0]["verdict"] == "abstain"
    records, _extras = jb.evaluate_book(
        _Book([_scen(
            "A", 1,
            geometry={"entry": 4000, "stop": 3990,
                      "targets": [4020]}),
               _scen(
            "B", -1, 1.0,
            geometry={"entry": 1.085, "stop": 1.09,
                      "targets": [1.07]})],
              {"r": {"kind": "competing", "a": "A", "b": "B"}}),
        ts=1, situation_id=1)
    assert records[0]["verdict"] == "abstain"


@pytest.mark.parametrize("text", [
    f"session={_SECRET}", f"Cookie: session={_SECRET}",
    f"Basic {_SECRET}", f"accessToken={_SECRET}",
    f"session_id={_SECRET}", f"private_key={_SECRET}",
    f"password: is {_SECRET}", f"auth={_SECRET}",
    _b64("Bearer " + _SECRET),
    _b64(_b64("Bearer " + _SECRET)),
])
def test_book_next_secret_dress_redacted(text):
    assert _SECRET not in jb._redact(text)
    row = _scen("A", 1)
    row["s1"]["reason"] = text
    records, _extras = jb.evaluate_book(
        _Book([row], {}), ts=1, situation_id=1)
    assert _SECRET not in json.dumps(records)


def test_book_truncation_never_leaks_secret_fragment():
    row = _scen("A", 1, family="x" * 118
                + f" Bearer {_SECRET}")
    records, _extras = jb.evaluate_book(
        _Book([row], {}), ts=1, situation_id=1)
    assert _SECRET[:6] not in json.dumps(records)


def test_book_double_encoded_cycle_is_one_cycle():
    situation = {"per_tf": {"H1": {
        "readiness": "ready", "bias": 1,
        "structure_phase": "trend"}}, "relationships": []}
    tracker = jb.CoverageTracker()
    for sid in (1, _b64("1"), _b64(_b64("1")),
                _b64(_b64(_b64("1")))):
        records, strongest = tracker.observe(
            situation, [], ts=sid, situation_id=sid,
            cfg=jb.BookJudgmentConfig())
    assert records == [] and strongest is None


def test_book_configuration_synonyms_present():
    configs = jb.configurations_of({"per_tf": {"hourly": {
        "readiness": "prepared", "bias": "long",
        "structure_phase": "trending"}}, "relationships": []})
    assert [c["key"] for c in configs] == [
        "tf:H1:bias=+1:phase=trend"]


def test_composed_degenerate_never_takes_or_leaks():
    records, _extras = jb.evaluate_book(
        _Book([_scen("A", 1), _scen("B", -1, 1.0)],
              _EvilSet({("rivals", "A", "B")})),
        ts=1, situation_id=1)
    assert sum(r["verdict"] == "take" for r in records) == 1
    assert jt.assess_market(
        context={"regime": "downtrend/trend"})[
            "direction"] == -1
    assert jbr._contradicts(
        _b64(_b64("Buy.")),
        {"decision": "pass", "direction": "long"}) is True
    assert _SECRET not in jb._redact(f"session={_SECRET}")
