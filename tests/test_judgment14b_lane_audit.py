"""Judgment round14 slice B — conviction + scenario book.

Fresh shapes beyond round13: Morse/uu/ROT47/Caesar/NATO/
Braille/Bacon/base58/binary/octal/leet/atbash/reverse/
punycode/UTF-7 identity and label twins, synonym
probability/score/session twins, container/generator/
descriptor TOCTOU, Fraction hairs at score/probability/
geometry thresholds, dressed dissent/invalidation, and
fresh secret shapes in labels/notes.  Stricter wins;
honest conviction/scenario and all 139 registry names
survive; probabilities only when calibrated.
"""
from __future__ import annotations

import binascii
import copy
import json
from fractions import Fraction

import pytest

from goldenswing.execution import conviction as C
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)
from goldenswing.execution.scenario_book import (
    ScenarioBook,
    ScenarioBookStateError,
    pair_relationship,
    scenario_geometry_reason,
    targets_as_prices,
)
from goldenswing.execution.setup_lifecycle import TrackedSetup

SEC = "S3cr3t" + "Value99"
MORSE = {c: m for c, m in zip(
    "abcdefghijklmnopqrstuvwxyz0123456789_",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--..", "-----",
     ".----", "..---", "...--", "....-", ".....",
     "-....", "--...", "---..", "----.", "..--.-"])}
NATO = {c: w for c, w in zip(
    "abcdefghijklmnopqrstuvwxyz",
    ["alfa", "bravo", "charlie", "delta", "echo",
     "foxtrot", "golf", "hotel", "india", "juliett",
     "kilo", "lima", "mike", "november", "oscar", "papa",
     "quebec", "romeo", "sierra", "tango", "uniform",
     "victor", "whiskey", "xray", "yankee", "zulu"])}
BRAILLE = {}
for _i, _c in enumerate("abcdefghij"):
    BRAILLE[_c] = chr(0x2800 + [1, 3, 9, 25, 17, 11, 27,
                                19, 10, 26][_i])
for _i, _c in enumerate("klmnopqrst"):
    BRAILLE[_c] = chr(ord(BRAILLE[chr(97 + _i)]) + 4)
for _c, _v in zip("uvwxyz", [0x25, 0x27, 0x3a, 0x2d,
                             0x3d, 0x35]):
    BRAILLE[_c] = chr(0x2800 + _v)
B58 = ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
       "abcdefghijkmnopqrstuvwxyz")


def _morse(s):
    return " ".join(MORSE[c] for c in s)


def _rot47(s):
    return "".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in s)


def _caesar(s, n=3):
    return "".join(
        chr((ord(c) - 97 + n) % 26 + 97)
        if c.islower() else c for c in s)


def _atbash(s):
    return "".join(
        chr(219 - ord(c)) if c.islower() else c for c in s)


def _b58(s):
    n = int.from_bytes(s.encode(), "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = B58[r] + out
    return out


def _bacon(s):
    return " ".join(
        "".join("B" if (ord(c) - 97) >> (4 - i) & 1 else "A"
                for i in range(5)) for c in s)


def encodings(word):
    """Every fresh encoding of a plain lowercase word."""
    return {
        "morse": _morse(word),
        "uu": binascii.b2a_uu(
            (word + "\n").encode()).decode().strip(),
        "rot47": _rot47(word),
        "caesar": _caesar(word),
        "nato": " ".join(NATO[c] for c in word),
        "braille": "".join(BRAILLE[c] for c in word),
        "bacon": _bacon(word),
        "base58": _b58(word),
        "binary": " ".join(
            format(ord(c), "08b") for c in word),
        "octal": " ".join(
            format(ord(c), "03o") for c in word),
        "atbash": _atbash(word),
        "reverse": word[::-1],
        "utf7": word.encode("utf-7").decode()
        if word.isascii() else word,
    }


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


def _strict(obj):
    return json.dumps(obj, allow_nan=False)


# ------------------------------------------ encoded conviction twins
@pytest.mark.parametrize("kind", list(encodings("asian")))
def test_encoded_session_is_the_measured_cell(kind):
    cell = C.conviction_for(
        "order_block", encodings("asian")[kind], "d1_up")
    assert cell is not None
    assert cell["source"] == "measured"
    assert cell["cell"] == ("asian", "d1_up")
    assert cell["expectancy"] > 0


@pytest.mark.parametrize("kind", list(encodings("inversion")))
def test_encoded_playbook_and_mode_calibrate(kind):
    result = C.calibrated_conviction(
        encodings("inversion")[kind], 50.0,
        mode=encodings("calibrated").get(
            kind, "calibrated"))
    assert result is not None
    assert result.playbook == "inversion"
    assert result.status == "calibrated"
    assert result.conviction == pytest.approx(0.5671)


def test_leet_punycode_utf7_twins():
    assert C.conviction_for(
        "order_block", "4514n", "d1_up")["source"] \
        == "measured"
    # punycode of a confusable spelling of asian
    puny = "asi\u00e4n".encode("idna").decode()
    assert C.conviction_for(
        "order_block", puny, "d1_up")["cell"] \
        == ("asian", "d1_up")
    utf7 = "+AGEAcwBpAGEAbg-"  # UTF-7 "asian"
    assert C.conviction_for(
        "order_block", utf7, "d1_up")["source"] == "measured"
    # enclosed / Armenian / Cherokee confusables
    enclosed = "".join(
        chr(0x1F130 + ord(c) - 65) for c in "ASIAN")
    assert C.conviction_for(
        "order_block", enclosed, "d1_up")["source"] \
        == "measured"
    assert C.conviction_for(
        "order_block", "\u0561sian", "d1_up")["source"] \
        == "measured"  # Armenian a


def test_synonym_session_regime_playbook_twins():
    for session in ("asia", "tokyo", "asian_session",
                    "asia_pacific"):
        cell = C.conviction_for("orderblock", session, "up")
        assert cell["cell"] == ("asian", "d1_up"), session
        assert cell["source"] == "measured"
    for session, regime in (("ny", "bullish"),
                            ("newyork", "uptrend"),
                            ("nyc", "daily_up")):
        cell = C.conviction_for(
            "order_block", session, regime)
        assert cell["cell"] == ("new_york", "d1_up"), session
    assert C.conviction_for(
        "order_block", "london_open", "down")["cell"] \
        == ("london", "d1_down")
    assert C.conviction_for(
        "order_block", "late_new_york", "bearish")["cell"] \
        == ("late_ny", "d1_down")
    # unknown session still falls back honestly, unmeasured
    # playbook still None (no minted probability)
    assert C.conviction_for(
        "order_block", "sydney", "d1_up")["source"] \
        == "overall"
    assert C.conviction_for("qm_m5", "asian", "d1_up") is None


def test_fraction_score_hairs_at_bin_edges():
    hair = Fraction(1, 10 ** 12)
    below = C.calibrated_conviction(
        "inversion", Fraction(3698, 100) - hair,
        mode="calibrated")
    assert below.bin_label == "Q1"
    assert below.as_dict()["score"] < 36.98
    at = C.calibrated_conviction(
        "inversion", Fraction(3698, 100), mode="calibrated")
    assert at.bin_label == "Q2"
    above_top = C.calibrated_conviction(
        "inversion", Fraction(4566, 100) - hair,
        mode="calibrated")
    assert above_top.bin_label == "Q3"
    # fixed passthrough is exact, never rounded up to 1.0
    fixed = C.calibrated_conviction(
        "qm_m5", Fraction(100) - hair)
    assert fixed.conviction < 1.0
    assert fixed.as_dict()["conviction"] < 1.0
    # out-of-range / huge Fraction is absent, never a crash
    assert C.calibrated_conviction(
        "inversion", Fraction(101)) is None
    assert C.calibrated_conviction(
        "inversion", Fraction(10 ** 400, 3)) is None


# ------------------------------------------ dressed dissent / closing
@pytest.mark.parametrize("kind", list(encodings("invalidated")))
def test_encoded_invalidation_closes(kind):
    book = _book()
    records = book.sync_scenario(
        "s1", ts=2,
        close_reason=encodings("invalidated")[kind])
    assert "s1" not in book.scenarios
    assert records[0]["close_reason"] == "invalidated"


@pytest.mark.parametrize("reason,canonical", [
    ("void", "invalidated"), ("broken", "invalidated"),
    ("thesis_dead", "invalidated"),
    ("timed_out", "expired"), ("stale", "expired"),
    ("refused", "rejected"), ("declined", "rejected"),
    ("replaced", "superseded"),
    ("position_closed", "filled"),
])
def test_synonym_close_reasons_land(reason, canonical):
    book = _book()
    records = book.sync_scenario(
        "s1", ts=2, close_reason=reason)
    assert "s1" not in book.scenarios
    assert records[0]["close_reason"] == canonical


@pytest.mark.parametrize("kind", list(encodings("abstain")))
def test_encoded_abstain_is_not_dropped(kind):
    book = _book()
    book.note_judgment(
        "s1", ts=2,
        s1={"decision": encodings("abstain")[kind],
            "expected_r": -1.0, "confidence": 0.9})
    assert book.scenarios["s1"]["s1"]["decision"] == "abstain"


def test_synonym_abstain_and_dissenting_s1_keys_win():
    book = _book()
    book.note_judgment(
        "s1", ts=2,
        s1={"decision": "take", "verdict": "reject",
            "expected_r": 2.0, "exp_r": -0.5,
            "confidence": 0.9, "probability": 0.2,
            "score": 10})
    s1 = book.scenarios["s1"]["s1"]
    assert s1["decision"] == "abstain"
    assert s1["expected_r"] == -0.5
    assert s1["confidence"] <= 0.1


@pytest.mark.parametrize("kind", list(encodings("structure")))
def test_encoded_evidence_twin_funds_one_side(kind):
    book = _book()
    book.note_judgment(
        "s1", ts=2, groups_for=["structure"],
        groups_against=[encodings("structure")[kind]])
    sc = book.scenarios["s1"]
    assert sc["evidence_groups"] == ["structure"]
    assert sc["counter_evidence_groups"] == []


def test_encoded_scenario_twin_never_mints_second():
    book = _book()
    for twin in (_rot47("s1"), _morse("s1"), "1s",
                 _b58("s1")):
        book.propose_scenario(
            twin, ts=2, family="qm_m5", route="native",
            direction=-1, horizon="intraday",
            clocks={"formation_tf": "M5"},
            geometry={"entry": 100.0, "stop": 101.0,
                      "targets": [98.0]},
            invalidation_terms=["x"])
        assert list(book.scenarios) == ["s1"], twin
    # encoded id still reaches its scenario to close it
    book.sync_scenario(_rot47("s1"), ts=3,
                       close_reason="invalidated")
    assert book.scenarios == {}


def test_encoded_family_horizon_zone_relationship():
    book = ScenarioBook()
    book.propose_scenario(
        "a", ts=1, family=_rot47("qm_m5"), route="native",
        direction=1, horizon=_morse("intraday"),
        clocks={"formation_tf": "M5"},
        geometry={"entry": 100.0, "stop": 99.0,
                  "targets": [102.0], "zone_id": "zone1"},
        invalidation_terms=["x"])
    assert book.scenarios["a"]["family"] == "qm_m5"
    assert book.scenarios["a"]["horizon"] == "intraday"
    a = book.scenarios["a"]
    b = copy.deepcopy(a)
    b.update(scenario_id="b", direction=-1,
             horizon=_rot47("intraday"))
    b["geometry"] = {"entry": 200.0, "stop": 201.0,
                     "targets": [198.0],
                     "zone_id": _rot47("zone1")}
    kind, evidence = pair_relationship(a, b)
    assert kind == "competing"
    assert evidence["shared_zone"] is True


# ------------------------------------- synonym probability / score
def test_synonym_side_and_probability_dissent_poisons():
    book = _book()
    book.cycle(ts=2, assessment={"scenarios": [
        {"name": "bullish", "p": 0.9},
        {"name": "bull", "probability": 0.1},
        {"name": "bearish", "p": 0.05},
        {"name": "range", "p": 0.05}],
        "winner": "bullish", "winner_p": 0.9})
    # the dressed 0.9 never lands as standing
    assert book.scenarios["s1"]["standing"]["p"] is None


def test_synonym_probability_keys_and_sides_score():
    book = _book()
    records = book.cycle(ts=2, assessment={"scenarios": [
        {"side": "long", "probability": 0.6},
        {"side": "short", "prob": 0.25},
        {"side": "sideways", "confidence": 0.15}],
        "winner_side": "long",
        "winner_probability": 0.6, "margin": 0.35,
        "direction": 1})
    assert book.scenarios["s1"]["standing"]["p"] == 0.6
    scores = next(r for r in records
                  if r["type"] == "scenario_scores")
    assert scores["assessment"]["winner"] == "bullish"
    assert scores["assessment"]["margin"] == 0.35
    _strict(records)


def test_probability_key_disagreement_and_dressed_margin():
    book = _book()
    records = book.cycle(ts=2, assessment={"scenarios": [
        {"name": "bullish", "p": 0.9, "score": 10},
        {"name": "bearish", "p": 0.05},
        {"name": "range", "p": 0.05}],
        "winner": "bullish", "winner_p": 0.9,
        "margin": 0.99, "direction": -1})
    assert book.scenarios["s1"]["standing"]["p"] is None
    scores = next(r for r in records
                  if r["type"] == "scenario_scores")
    assert scores["assessment"]["winner"] is None
    assert scores["assessment"]["margin"] is None
    assert scores["assessment"]["direction"] is None


def test_extras_synonym_probability_never_mints():
    book = _book()
    book.propose_scenario(
        "s2", ts=1, family="qm_m5", route="native",
        direction=1, horizon="intraday",
        clocks={"formation_tf": "M5"},
        geometry={"entry": 100.0, "stop": 99.0,
                  "targets": [102.0]},
        invalidation_terms=["x"],
        extras={"probability": 0.99, "conviction": 0.99,
                "p": 0.99, "win_rate": 0.99,
                "decision": "take", "expected_r": 5.0,
                "confidence": 0.9, _rot47("state"): "entered",
                _morse("ticket"): 123,
                "note": "honest note", "token_count": 3})
    sc = book.scenarios["s2"]
    for key in ("probability", "conviction", "p", "win_rate",
                "decision", "expected_r", "confidence"):
        assert key not in sc, key
    assert sc["state"] == "proposed"
    assert sc["ticket"] is None
    assert sc["note"] == "honest note"
    assert sc["token_count"] == 3


# ------------------------------------------ Fraction thresholds
def test_fraction_geometry_hairs():
    eps = Fraction(100, 100000)  # entry * 1e-5
    hair = Fraction(1, 10 ** 9)
    # stop a hair beyond epsilon: sane; a hair inside: not
    assert scenario_geometry_reason(
        entry=Fraction(100), stop=100 - eps - hair,
        targets=[100 + eps + hair], direction=1) is None
    assert scenario_geometry_reason(
        entry=Fraction(100), stop=100 - eps + hair,
        targets=[Fraction(102)], direction=1) is not None
    # target a hair ahead of epsilon / behind it
    assert scenario_geometry_reason(
        entry=100, stop=99,
        targets=[100 + eps + hair], direction=1) is None
    assert scenario_geometry_reason(
        entry=100, stop=99,
        targets=[100 + eps - hair], direction=1) is not None
    # ladder rung hair and R cap hair
    ladder_eps = Fraction(101, 100000)
    assert targets_as_prices(
        [Fraction(101),
         Fraction(101) + ladder_eps + hair])
    with pytest.raises(ValueError):
        targets_as_prices(
            [Fraction(101),
             Fraction(101) + ladder_eps - hair])
    assert scenario_geometry_reason(
        entry=1000, stop=999, targets=[Fraction(2000)],
        direction=1) is None  # exactly 1000R
    assert scenario_geometry_reason(
        entry=1000, stop=999,
        targets=[Fraction(2000) + hair],
        direction=1) is not None
    # Fraction direction hair is not a direction
    assert scenario_geometry_reason(
        entry=100, stop=99, targets=[102],
        direction=Fraction(1) - hair) is not None


def test_fraction_probability_weaken_hair():
    book = _book()
    book.cycle(ts=2, assessment={"scenarios": [
        {"name": "bullish", "p": Fraction(3, 5)},
        {"name": "bearish", "p": Fraction(1, 4)},
        {"name": "range", "p": Fraction(3, 20)}]})
    assert book.scenarios["s1"]["standing"]["p"] == 0.6
    # drop of exactly weaken_drop (0.10) weakens
    book.cycle(ts=3, assessment={"scenarios": [
        {"name": "bullish", "p": Fraction(1, 2)},
        {"name": "bearish", "p": Fraction(3, 10)},
        {"name": "range", "p": Fraction(1, 5)}]})
    assert book.scenarios["s1"]["standing"]["state"] \
        == "weakened"
    # sum a hair over 1 + tolerance is contradictory
    book2 = _book()
    book2.cycle(ts=2, assessment={"scenarios": [
        {"name": "bullish",
         "p": Fraction(1, 2) + Fraction(2, 10 ** 6)},
        {"name": "bearish", "p": Fraction(1, 4)},
        {"name": "range", "p": Fraction(1, 4)}]})
    assert book2.scenarios["s1"]["standing"]["p"] is None


def test_fraction_score_and_s1_in_book():
    book = _book(score=Fraction(9999, 100))
    assert book.scenarios["s1"]["score"] < 100.0
    book.note_judgment(
        "s1", ts=2,
        s1={"decision": "abstain",
            "expected_r": Fraction(-1, 3),
            "confidence": Fraction(1) - Fraction(1, 10 ** 12)})
    s1 = book.scenarios["s1"]["s1"]
    assert s1["confidence"] < 1.0
    _strict(book.snapshot())


# ------------------------------------- container / generator / TOCTOU
def test_generator_containers_materialize_bounded():
    book = _book()
    book.note_judgment(
        "s1", ts=2,
        s1={"decision": "abstain", "expected_r": -1.0,
            "confidence": 0.9},
        groups_for=(g for g in ["structure"]),
        groups_against=(g for g in [_rot47("structure")]))
    sc = book.scenarios["s1"]
    assert sc["s1"]["decision"] == "abstain"
    assert sc["evidence_groups"] == ["structure"]
    assert sc["counter_evidence_groups"] == []
    # generator targets / terms propose honestly
    book2 = ScenarioBook()
    records = book2.propose_scenario(
        "g1", ts=1, family="qm_m5", route="native",
        direction=1, horizon="intraday",
        clocks={"formation_tf": "M5"},
        geometry={"entry": 100.0, "stop": 99.0,
                  "targets": (t for t in [102.0])},
        invalidation_terms=(t for t in ["close beyond 99"]))
    assert "g1" in book2.scenarios
    _strict(records)
    _strict(book2.snapshot())
    # generator assessment scenarios
    book2.cycle(ts=2, assessment={"scenarios": (
        e for e in [{"name": "bullish", "p": 0.6},
                    {"name": "bearish", "p": 0.25},
                    {"name": "range", "p": 0.15}])})
    assert book2.scenarios["g1"]["standing"]["p"] == 0.6


def test_descriptor_and_container_toctou():
    # dict subclass whose get/items lie: storage wins
    class Lying(dict):
        def get(self, k, d=None):
            return 0.99 if k == "p" else super().get(k, d)

        def items(self):
            return [("name", "bullish"), ("p", 0.99)]

    book = _book()
    book.cycle(ts=2, assessment={"scenarios": [
        Lying(name="bullish", p=0.2),
        {"name": "bearish", "p": 0.5},
        {"name": "range", "p": 0.3}]})
    assert book.scenarios["s1"]["standing"]["p"] == 0.2

    # geometry dict subclass flipping entry on get
    class FlipGeo(dict):
        def get(self, k, d=None):
            if k == "entry":
                return 50.0
            return super().get(k, d)

    book2 = ScenarioBook()
    book2.propose_scenario(
        "f1", ts=1, family="qm_m5", route="native",
        direction=1, horizon="intraday",
        clocks={"formation_tf": "M5"},
        geometry=FlipGeo(entry=100.0, stop=99.0,
                         targets=[102.0]),
        invalidation_terms=["x"])
    assert book2.scenarios["f1"]["geometry"]["entry"] == 100.0

    # str-subclass extras key flipping eq/hash never
    # overwrites state; plain key is stored
    class EvilKey(str):
        def __hash__(self):
            return hash("state")

        def __eq__(self, other):
            return other == "state"

    book3 = _book()
    book3.propose_scenario(
        "e1", ts=1, family="qm_m5", route="native",
        direction=1, horizon="intraday",
        clocks={"formation_tf": "M5"},
        geometry={"entry": 100.0, "stop": 99.0,
                  "targets": [102.0]},
        invalidation_terms=["x"],
        extras={EvilKey("note"): "entered"})
    assert book3.scenarios["e1"]["state"] == "proposed"

    # descriptor flipping setup score/direction: the
    # snapshot read once is the scenario that lands
    setup = TrackedSetup(
        setup_id="d1", parent_setup_id="d1",
        playbook="qm_m5", route="native", direction=1,
        entry_ref=100.0,
        invalidation=99.0, targets=(102.0,), score=50.0,
        trigger_tf="M5")
    reads = {"n": 0}

    class FlipSetup(type(setup)):
        @property
        def score(self):
            reads["n"] += 1
            return 50.0 if reads["n"] == 1 else 9999.0

    setup.__class__ = FlipSetup
    book4 = ScenarioBook()
    book4.propose_from_setup(setup, ts=1)
    assert book4.scenarios["d1"]["score"] == 50.0


def test_conviction_result_descriptor_toctou():
    result = C.calibrated_conviction(
        "inversion", 50.0, mode="calibrated")
    assert result.as_dict()["conviction"] \
        == pytest.approx(0.5671)

    class Evil(C.ConvictionResult):
        @property
        def conviction(self):
            return 0.99

    object.__setattr__(result, "__class__", Evil)
    # journal reads stored fields, never the descriptor
    assert result.as_dict()["conviction"] \
        == pytest.approx(0.5671)


# ------------------------------------------ fresh secret shapes
SECRET_LABELS = [
    f"aws_secret_access_key={SEC}",
    f"aws_access_key_id={SEC}",
    f"sessionid={SEC}",
    f"PHPSESSID={SEC}",
    f"connect.sid=s%3A{SEC}",
    f"csrf_token={SEC}",
    f"glpat-{SEC}abcd",
    f"AIza{SEC}abcd1234",
    f"mongodb://user:{SEC}@host/db",
    f"postgres://user:{SEC}@host/db",
    "IBAN DE89 3704 0044 0532 0130 00",
    f"seed phrase: {SEC}",
    f"mnemonic={SEC}",
    f"otp={SEC}",
    f"whsec_{SEC}abcd",
    f"hf_{SEC}abcd",
    f"sk-ant-{SEC}abcd",
    f"{_rot47('password')}={SEC}",
    f"{_morse('password')}={SEC}",
    f"{_b58('password')}={SEC}",
    f"password: {_rot47(SEC)}",
    f"note {_b58('api_key=' + SEC)}",
]


@pytest.mark.parametrize("label", SECRET_LABELS)
def test_fresh_secrets_never_journal(label):
    result = C.ConvictionResult(
        playbook=label, score=50.0, conviction=0.5,
        multiplier=1.0, bin_label="Q1", n=0, status=label)
    assert SEC not in _strict(result.as_dict())
    assert "DE89" not in _strict(result.as_dict())
    book = _book()
    book.propose_scenario(
        "s2", ts=1, family=label[:100], route="native",
        direction=1, horizon="intraday",
        clocks={"formation_tf": "M5"},
        geometry={"entry": 100.0, "stop": 99.0,
                  "targets": [102.0]},
        invalidation_terms=[label], detail=label,
        extras={"note": label})
    assert SEC not in _strict(book.snapshot())
    assert "DE89" not in _strict(book.snapshot())
    records = book.cycle(ts=2, situation_id=label)
    assert SEC not in _strict(records)


def test_restore_refuses_fresh_secret_and_synonym_prob():
    book = _book()
    state = copy.deepcopy(book.snapshot())
    state["scenarios"]["s1"]["note"] = \
        f"aws_secret_access_key={SEC}"
    with pytest.raises(ScenarioBookStateError):
        ScenarioBook().restore(state)
    state2 = copy.deepcopy(book.snapshot())
    state2["scenarios"]["s1"]["probability"] = 0.99
    with pytest.raises(ScenarioBookStateError):
        ScenarioBook().restore(state2)
    state3 = copy.deepcopy(book.snapshot())
    state3["scenarios"]["s1"]["evidence_groups"] = \
        ["structure", _rot47("structure")]
    with pytest.raises(ScenarioBookStateError):
        ScenarioBook().restore(state3)


# ------------------------------------------ honest survival
def test_honest_conviction_and_scenario_intact():
    cell = C.conviction_for("order_block", "asian", "d1_up")
    assert cell["source"] == "measured"
    assert cell["score"] == pytest.approx(56.78)
    fixed = C.calibrated_conviction("qm_m15", 50.0,
                                    mode="calibrated")
    assert fixed.multiplier == 1.0  # gate-failed: fixed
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
    # honest lookalikes survive
    book.note_judgment(
        "s1", ts=3, groups_for=["token_count", "session_open"])
    assert book.scenarios["s1"]["evidence_groups"] == [
        "token_count", "session_open"]


def test_all_139_registry_names_survive():
    assert len(PLAYBOOK_NAMES) == 139
    book = ScenarioBook()
    for i, name in enumerate(PLAYBOOK_NAMES):
        # conviction never mints a measured cell for a
        # name with no table, and never crashes
        cell = C.conviction_for(name, "asian", "d1_up")
        if name != "order_block":
            assert cell is None, name
        result = C.calibrated_conviction(name, 50.0)
        assert result is not None
        assert result.playbook == name
        book.propose_scenario(
            f"r{i}", ts=1, family=name, route="native",
            direction=1, horizon="intraday",
            clocks={"formation_tf": "M5"},
            geometry={"entry": 100.0, "stop": 99.0,
                      "targets": [102.0]},
            invalidation_terms=["close beyond 99"])
        assert book.scenarios[f"r{i}"]["family"] == name
    assert len(book.scenarios) == 139
    _strict(book.snapshot())
