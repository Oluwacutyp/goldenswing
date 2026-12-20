"""Judgment round10 slice A audit: encoded twins and the
remaining degenerate shapes must fail closed.

Headline shapes: percent/HTML/unicode-escape (incl. double)
encoded read, piece, TF, regime and conviction identities
dropping dissent or minting a second vote; a duplicate TF
chart read contradicting itself; secret spellings beyond
``api_key=`` (compound/camel/leet/homoglyph/encoded keys,
quoted and ``is`` values, bearer/basic, known token formats,
base64/hex blobs); callback TOCTOU through ``to_dict``
scalars, the evaluate candidate, and the keeper store;
expected-R rounded across its cap; and restore shapes the
keeper cannot write (secret standing regime, junk revision
evidence, partial standing/winner state, range-challenge
counts the active thesis never recorded, an encoded
duplicate child).
"""
import base64
import copy
import json

import pytest

from goldenswing.execution import conviction as C
from goldenswing.execution import judgment as J
from goldenswing.execution import judgment_thesis as T

CAND = {"direction": 1, "entry": 3900.0, "stop": 3890.0,
        "targets": [3920.0]}
BULL = {"regime": "up/clean_trend/normal/trend/london"}
SECRET = "".join(["SEC", "RET", "12345"])  # noqa: FLY002


def _strict(obj):
    return json.dumps(obj, allow_nan=False)


def _verdict(reads, **kw):
    return J.verdict_from_structure(
        J.DecisionStructure(reads=reads, **kw), dict(CAND))


# ------------------------------------------------- encoded identities
@pytest.mark.parametrize("name", [
    "tf%5fagreement", "tf&#95;agreement", "tf\\u005fagreement",
    "tf%255fagreement", "tf_agreemen7",
])
def test_encoded_dissent_read_never_drops(name):
    # 2 support vs 2 dissent is a conflict; the encoded
    # dissent dropping out took the trade 2-1.
    verdict = _verdict(
        [("displacement", 1, "x"), ("acceptance", 1, "y"),
         ("htf_bias", -1, "d"), (name, -1, "d")],
        bias_d1=-1, bias_h4=-1)
    assert verdict["decision"] == "abstain"
    _strict(verdict)


def test_encoded_support_read_is_the_same_read():
    verdict = _verdict([("%64isplacement", 1, "x"),
                        ("acceptance", 1, "y")])
    assert verdict["decision"] == "take"


@pytest.mark.parametrize("pieces", [
    ["ob", "%6fb"], ["ob", "&#111;b"], ["ob", "\\u006fb"],
    ["ob", "%256fb"],
])
def test_encoded_confluence_twin_is_one_piece(pieces):
    verdict = _verdict(
        [("displacement", 1, "x"), ("confluence", 1, "y")],
        confluence={"direction": 1, "score": 2,
                    "pieces": pieces, "against": []})
    assert verdict["decision"] == "abstain"


def test_encoded_against_twin_contradicts_pieces():
    verdict = _verdict(
        [("displacement", 1, "x"), ("confluence", 1, "y")],
        confluence={"direction": 1, "score": 3,
                    "pieces": ["ob", "fvg", "xyz"],
                    "against": ["%6fb", "qqq"]})
    assert verdict["decision"] == "abstain"


@pytest.mark.parametrize("chart", [
    {"D1": {"bias": 1}, " d1 ": {"bias": -1}},
    {"D1": {"bias": 1}, "%441": {"bias": -1}},
    {"%441": {"bias": -1}, "H4": {"bias": 1}},
])
def test_duplicate_or_encoded_chart_dissent_never_drops(chart):
    verdict = _verdict(
        [("displacement", 1, "x"), ("tf_agreement", 1, "y")],
        tf_agreement={"majority": 1, "agree": ["D1", "H4"],
                      "conflict": []},
        chart_reads=chart)
    assert verdict["decision"] == "abstain"


def test_encoded_regime_and_negation_are_the_words_seen():
    down = T.assess_market(
        context={"regime":
                 "%64own/clean_trend/normal/trend/london"},
        flow={})
    assert down["winner"] == "bearish"
    assert T._valid_assessment(down)
    negated = T.assess_market(
        context={"smt": "%6eo divergence"}, flow={})
    plain = T.assess_market(context={}, flow={})
    assert negated["winner_p"] == plain["winner_p"]


def test_encoded_conviction_identity_and_mode_resolve():
    cell = C.conviction_for(
        "order%5fblock", "asi%61n", "d1%5fup")
    assert cell is not None
    assert cell["source"] == "measured"
    assert cell["expectancy"] > 0
    result = C.calibrated_conviction(
        "inversi%6fn", 50.0, mode="calibr%61ted")
    assert result.bin_label == "Q4"
    assert result.conviction == pytest.approx(0.5671)


# ------------------------------------------------------------ secrets
def _secret_texts():
    blob = base64.b64encode(
        f"api_key={SECRET}".encode()).decode()
    hexed = f"api_key={SECRET}".encode().hex()
    return [
        f"secret_key={SECRET}", f"client_secret={SECRET}",
        f"private_key={SECRET}", f"refresh_token={SECRET}",
        f"api key = {SECRET}", f"\u0430pi_key={SECRET}",
        f"ap1_key={SECRET}", f"api\u200b_key={SECRET}",
        f"api%5Fkey%3D{SECRET}", f"api&#95;key={SECRET}",
        f"Authorization: Basic {SECRET}",
        f"bearer: {SECRET}", f"password is {SECRET}",
        f'"password": "{SECRET}"',
        f"password='{SECRET} extra words'",
        f"AKIA{SECRET}ABCD", f"ghp_{SECRET}",
        f"eyJ{SECRET}.eyJ{SECRET}.sig{SECRET}",
        blob, hexed,
    ]


@pytest.mark.parametrize("text", _secret_texts())
def test_secret_spellings_never_journal(text):
    verdict = _verdict([("displacement", 1, text),
                        ("acceptance", 1, "y")])
    assert SECRET not in _strict(verdict)
    assessment = T.assess_market(
        context={"smt": f"divergence {text}"}, flow={})
    assert SECRET not in _strict(assessment)
    result = C.ConvictionResult(
        text, 90.0, 0.99, 1.9, "Q4", 670, text)
    assert SECRET not in _strict(result.as_dict())


# ------------------------------------------------------ callback TOCTOU
def test_chart_callback_cannot_mutate_journaled_scalars():
    struct = J.DecisionStructure(
        reads=[("displacement", 1, "x"),
               ("acceptance", 1, "y")],
        bias_d1=1, displacement="strong",
        displacement_direction=1, displacement_atr=1.8,
        session="london")

    class Mutating:
        def to_dict(self):
            struct.bias_d1 = -1
            struct.displacement = "none"
            struct.session = "evil"
            return {"bias": 1}

    struct.chart_reads = {"D1": Mutating()}
    record = struct.to_dict()
    assert record["bias_d1"] == 1
    assert record["displacement"] == "strong"
    assert record["session"] == "london"


def test_evaluate_callback_cannot_flip_the_candidate():
    cand = {"direction": -1, "entry": 3900.0,
            "stop": 3910.0, "targets": [3880.0]}

    class Mutating:
        def to_dict(self):
            cand.update(direction=1, entry=3800.0,
                        stop=3790.0, targets=[3920.0])
            return {"bias": 1}

    reader = {
        "chart_reads": {"D1": Mutating()},
        "tf_agreement": {"majority": 1,
                         "agree": ["D1", "H4"],
                         "conflict": []},
        "confluence": {"direction": 1, "score": 2,
                       "pieces": ["ob", "fvg"],
                       "against": []}}
    # Reaction reads come from the structure the reader
    # aggregates join; with no frame there is no reaction,
    # so assert on the judged geometry/direction instead:
    # the verdict must price the candidate as presented.
    verdict = J.evaluate_judgment(
        candidate=cand, decision={},
        evidence={"observed": {"bias_d1": 1, "bias_h4": 1}},
        context={}, reader=reader)
    assert verdict["decision"] == "abstain"
    # Directional disagreement (5), not quality (4): the
    # candidate judged is the short as presented, never
    # the long the callback flipped it to.
    assert verdict["reason_category"] == 5
    assert verdict["structure"]["entry_level"] == 3900.0
    assert verdict["structure"]["stop_level"] == 3910.0


def test_store_callback_cannot_mutate_the_keeper():
    keeper = T.ThesisKeeper()

    class EvilStore:
        def save(self, state):
            if keeper.active:
                keeper.active["id"] = "thesis-99"
                keeper.active["scenario"] = "range"
                keeper.active["direction"] = -1

    keeper.store = EvilStore()
    events = keeper.update(
        T.assess_market(context=BULL, flow={}),
        ts=1_000_000.0, candidate=dict(CAND), playbook="ob")
    assert events[0]["event"] == "thesis_created"
    assert keeper.active["id"] == "thesis-1"
    assert keeper.active["scenario"] == "bullish"
    assert keeper.active["direction"] == 1
    restored = T.ThesisKeeper()
    restored.restore(keeper.snapshot())
    assert restored.active["id"] == "thesis-1"


# --------------------------------------------------- boundary dressing
def test_expected_r_never_rounds_across_cap_or_integer():
    verdict = _verdict(
        [("displacement", 1, "x"), ("acceptance", 1, "y")],
        entry_level=3900.0, stop_level=3890.0,
        target_level=3900.0 + 199.9996)
    assert verdict["decision"] == "take"
    assert verdict["expected_r"] < 20.0
    verdict = _verdict(
        [("displacement", 1, "x"), ("acceptance", 1, "y")],
        entry_level=3900.0, stop_level=3890.0,
        target_level=3900.0 + 19.9996)
    assert verdict["expected_r"] < 2.0


# ------------------------------------------------------------- restore
def _keeper_snapshot():
    keeper = T.ThesisKeeper()
    keeper.update(T.assess_market(context=BULL, flow={}),
                  ts=1_000_000.0, candidate=dict(CAND),
                  playbook="ob")
    return keeper.snapshot()


@pytest.mark.parametrize("mutate", [
    lambda b: b["active"]["standing"].update(
        regime=f"api_key={SECRET}"),
    lambda b: b["active"]["standing"].update(
        regime=f"secret_key={SECRET}"),
    lambda b: b["active"]["standing"].update(winner=None),
    lambda b: b["active"]["standing"].update(margin=None),
    lambda b: b["active"]["standing"].update(scenarios=None),
    lambda b: b["active"].update(winner_p=None),
    lambda b: b["active"].update(peak_p=None),
    lambda b: b["active"].update(standing_p=None),
    lambda b: b["active"].update(against_direction=None),
    lambda b: b.update(range_challenges=5),
    lambda b: b["active"]["children"].append(
        {**b["active"]["children"][0], "playbook": "%6fb"}),
])
def test_restore_refuses_unwritable_state(mutate):
    bad = copy.deepcopy(_keeper_snapshot())
    mutate(bad)
    with pytest.raises(T.ThesisStateError) as exc:
        T.ThesisKeeper().restore(bad)
    assert SECRET not in str(exc.value)


def test_restore_refuses_junk_revision_evidence():
    bad = copy.deepcopy(_keeper_snapshot())
    bad["active"]["version"] = 2
    bad["active"]["state"] = "weakened"
    bad["active"]["revisions"] = [{
        "version": 2, "ts": 1_000_000.0, "kind": "weakened",
        "evidence": {"winner": f"api_key={SECRET}",
                     "p_before": 99,
                     "inputs": {"x": SECRET}}}]
    with pytest.raises(T.ThesisStateError) as exc:
        T.ThesisKeeper().restore(bad)
    assert SECRET not in str(exc.value)


# -------------------------------------------------------------- composed
def test_composed_honest_take_thesis_and_restore():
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

    keeper = T.ThesisKeeper(
        config=T.ThesisConfig(weaken_drop=0.01,
                              recover_band=0.005))
    events = keeper.update(
        T.assess_market(context=BULL, flow={}),
        ts=1_000_000.0, candidate=dict(CAND), playbook="ob")
    assert events[0]["event"] == "thesis_created"
    # A milder bullish read weakens (peak erosion) without
    # invalidating; the honest weakened snapshot restores.
    keeper.update(
        T.assess_market(
            context={"regime":
                     "up/range/normal/range/london"},
            flow={}),
        ts=1_000_100.0)
    restored = T.ThesisKeeper()
    restored.restore(keeper.snapshot())
    assert restored.active["id"] == "thesis-1"
    _strict(events)
