"""Judgment round13 slice A audit: beyond rounds 4-12.

Dressed dissent beside exact claims must not mint TAKE:
homoglyph (Cherokee/Canadian/Cyrillic/Latin/letterlike),
bidi/tag-encoded, encoded (unicode-escape / HTML entity /
percent-UTF8 / base64 / hex / rot13), duplicate dressed
keys, container/descriptor rows and aggregates, and
callback TOCTOU (set-subclass iteration, descriptor
access, class/funnel mutation, lying Decimal/Fraction
subclasses, __class__ spoofs).  Honest fields
(session_*, pin_bar, token_count, fencing_token,
sweep_index, planned_targets, margin_*, currency_*,
stop_loss, <redacted>) and all 139 registry names keep
surviving and taking.
"""
import codecs
import json
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType, SimpleNamespace

import pytest

from goldenswing.execution import judgment as J
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)

CAND = {"direction": 1, "entry": 3900.0, "stop": 3890.0,
        "targets": [3920.0]}
SUP = [("displacement", 1, "x"), ("acceptance", 1, "y")]
SUP3 = SUP + [("follow_through", 1, "z")]
SECRET = "".join(["SEC", "RET", "12345"])  # noqa: FLY002


def _strict(obj):
    return json.dumps(obj, allow_nan=False)


def _verdict(reads, cand=None, **kw):
    return J.verdict_from_structure(
        J.DecisionStructure(reads=reads, **kw),
        dict(CAND) if cand is None else cand)


def _tag(text):
    return "".join(chr(0xE0000 + ord(c)) for c in text)


# ---------------- homoglyph / tag / encoded read identity
@pytest.mark.parametrize("name", [
    "displacemen\u13d6",      # Cherokee lookalike T
    "disp\u13deacement",      # Cherokee lookalike L
    "disp\u140cacement",      # Canadian lookalike
    "displacemen\u141f",      # Canadian lookalike
    "disp\u04c0acement",      # Cyrillic palochka
    "disp\u04cfacement",
    "follow_throu\u0260h",   # g hook
    "dis\u01a5lacement",     # p hook
    "displacem\u04d9nt",     # schwa-like e
    "dis\u2118lacement",     # script capital P
    "acceptanc\u04d9",        # schwa-like e
    "acceptanc\u1401",        # Canadian lookalike e
    "displace" + _tag("me") + "nt",
    _tag("displacement"),
    r"displacem\u0435nt",     # encoded homoglyph e
    r"displacem\U00000435nt",
    "displacem&#1077;nt",
    "displacem&#x435;nt",
    "displacem%D0%B5nt",      # percent UTF-8 homoglyph
    "displacem&epsilon;nt",
    "displace\u202ement",    # bidi override inside
])
def test_dressed_displacement_dissent_never_drops(name):
    # Dressed displacement dissent contradicts the exact
    # displacement support: 3-2 becomes 2-2.
    verdict = _verdict(
        SUP3 + [("htf_bias", -1, "d"),
                ("tf_agreement", -1, "d"), (name, -1, "d")],
        bias_d1=-1, bias_h4=-1)
    assert verdict["decision"] == "abstain"
    _strict(verdict)


@pytest.mark.parametrize("name", [
    _tag("htf_bias"), "aHRmX2JpYXM=", "6874665f62696173",
    codecs.encode("htf_bias", "rot13"),
    b"htf_bias", bytearray(b"htf_bias"),
])
def test_encoded_htf_dissent_never_drops(name):
    verdict = _verdict(
        SUP3 + [("tf_agreement", -1, "d"),
                ("confluence", -1, "d"), (name, -1, "d")],
        bias_d1=-1, bias_h4=-1)
    assert verdict["decision"] == "abstain"


def test_dressed_support_is_not_second_vote():
    verdict = _verdict(
        [("displacement", 1, "x"),
         ("disp\u13deacement", 1, "x")])
    assert verdict["decision"] == "abstain"
    assert len(verdict["structure"]["reads"]) == 1


# --------------------------------------- direction dress
@pytest.mark.parametrize("direction", [
    "\u22121", "\u20131", "\uff0d1", "\u2212\u0661",
    "d\u043ewn", r"d\u043ewn", "&#8722;1",
    "%e2%88%921", _tag("down"), b"-1", "down\u202e",
    "\u22121.0",
])
def test_dressed_direction_dissent_never_drops(direction):
    verdict = _verdict(
        SUP + [("htf_bias", -1, "d"),
               ("tf_agreement", direction, "d")],
        bias_d1=-1, bias_h4=-1)
    assert verdict["decision"] == "abstain"


def test_dressed_chart_clock_dissent_never_drops():
    for tf in ("\u04141", "D\u0661", _tag("D1")):
        verdict = _verdict(
            [("displacement", 1, "x"),
             ("tf_agreement", 1, "y")],
            tf_agreement={"majority": 1,
                          "agree": ["D1", "H4"],
                          "conflict": []},
            chart_reads={"D1": {"bias": 1},
                         "H4": {"bias": 1},
                         tf: {"bias": -1}})
        assert verdict["decision"] == "abstain", tf


# --------------------------------------- duplicate dressed keys
@pytest.mark.parametrize("key", [
    "direction\u202e", "direction\U000e0001",
    "\uff44irection", "%64irection", "directi\u043en",
    "direction ", "Direction", "direction\u200b",
    "direction&#x202e;", _tag("direction"),
    "entry\u202e", "stop\u202e",
])
def test_candidate_duplicate_dressed_key_never_takes(key):
    cand = dict(CAND)
    cand[key] = -1 if "irection" in key or \
        key == _tag("direction") else 3910.0
    assert _verdict(SUP, cand=cand)["decision"] == "abstain"


@pytest.mark.parametrize("key", [
    "meta\u202e", "m\u0435ta", "%6deta", "META", "meta ",
])
def test_candidate_dressed_wrapper_never_takes(key):
    cand = dict(CAND)
    cand[key] = {"direction": -1}
    assert _verdict(SUP, cand=cand)["decision"] == "abstain"


def test_candidate_identical_duplicate_survives():
    cand = dict(CAND)
    cand["direction\u202e"] = 1
    cand["meta\u202e"] = {"direction": 1}
    assert _verdict(SUP, cand=cand)["decision"] == "take"


@pytest.mark.parametrize("key,value", [
    ("majority\u202e", -1), ("m\u0430jority", -1),
    ("%6dajority", -1), ("agree\u202e", []),
    ("conflict\u202e", ["H1", "M15", "M5"]),
])
def test_tf_duplicate_dressed_key_never_votes(key, value):
    agg = {"majority": 1, "agree": ["D1", "H4"],
           "conflict": [], key: value}
    verdict = _verdict(
        [("displacement", 1, "x"), ("tf_agreement", 1, "y")],
        tf_agreement=agg,
        chart_reads={"D1": {"bias": 1}, "H4": {"bias": 1}})
    assert verdict["decision"] == "abstain"


@pytest.mark.parametrize("key,value", [
    ("direction\u202e", -1), ("pieces\u202e", ["ob"]),
    ("against\u202e", ["a", "b", "c"]), ("score\u202e", 0),
])
def test_confluence_duplicate_dressed_key_never_votes(
        key, value):
    conf = {"direction": 1, "score": 2,
            "pieces": ["ob", "fvg"], "against": [],
            key: value}
    verdict = _verdict(
        [("displacement", 1, "x"), ("confluence", 1, "y")],
        confluence=conf)
    assert verdict["decision"] == "abstain"


@pytest.mark.parametrize("key", ["bias\u202e", "bi\u0430s",
                                 "%62ias"])
def test_chart_duplicate_dressed_key_never_drops(key):
    verdict = _verdict(
        [("displacement", 1, "x"), ("tf_agreement", 1, "y")],
        tf_agreement={"majority": 1, "agree": ["D1", "H4"],
                      "conflict": []},
        chart_reads={"D1": {"bias": 1, key: -1},
                     "H4": {"bias": 1}})
    assert verdict["decision"] == "abstain"


def test_dict_row_duplicate_dressed_key_never_drops():
    verdict = _verdict(
        SUP + [{"name": "htf_bias", "name\u202e": "x",
                "direction": -1},
               {"name": "tf_agreement", "direction": -1}],
        bias_d1=-1, bias_h4=-1)
    assert verdict["decision"] == "abstain"
    dressed = _verdict(
        SUP + [{"name\u202e": "htf_bias",
                "direction\u202e": -1},
               {"name": "tf_agreement", "direction": -1}],
        bias_d1=-1, bias_h4=-1)
    assert dressed["decision"] == "abstain"


def test_measure_duplicate_dressed_key_never_mints():
    cases = [
        {"evidence": {"observed": {
            "bias_d1": 1, "bias_h4": 1,
            "bias_d1\u202e": -1}}, "context": {}},
        {"evidence": {"observed": {"bias_d1": 1,
                                   "bias_h4": 1},
                      "observed\u202e": {"bias_d1": -1,
                                         "bias_h4": -1}},
         "context": {}},
        {"evidence": {}, "context": {},
         "reader": {
             "chart_reads": {"D1": {"bias": 1},
                             "H4": {"bias": 1}},
             "tf_agreement": {"majority": 1,
                              "agree": ["D1", "H4"],
                              "conflict": []},
             "tf_agreement\u202e": {
                 "majority": -1, "agree": [],
                 "conflict": ["D1", "H4"]},
             "confluence": {}}},
    ]
    for kw in cases:
        structure = J.measure_decision_structure(
            candidate=dict(CAND), **kw)
        assert structure.reads == [], kw


# --------------------------- container / descriptor dress
def test_namespace_descriptor_row_dissent_never_drops():
    class Row:
        def __init__(self, name, direction):
            self._name = name
            self._direction = direction

        @property
        def name(self):
            return self._name

        @property
        def direction(self):
            return self._direction

    for rows in (
            [SimpleNamespace(name="htf_bias", direction=-1,
                             note="d"),
             SimpleNamespace(name="tf_agreement",
                             direction=-1, note="d")],
            [Row("htf_bias", -1), Row("tf_agreement", -1)]):
        verdict = _verdict(SUP + rows, bias_d1=-1, bias_h4=-1)
        assert verdict["decision"] == "abstain"
    # Descriptor dress never mints support on its own.
    support = _verdict(
        [SimpleNamespace(name="displacement", direction=1),
         SimpleNamespace(name="acceptance", direction=1)])
    assert support["decision"] == "abstain"


def test_namespace_aggregate_dissent_never_votes_through():
    tf = _verdict(
        [("displacement", 1, "x"), ("tf_agreement", 1, "y")],
        tf_agreement=SimpleNamespace(
            majority=-1, agree=[], conflict=["D1", "H4"]))
    assert tf["decision"] == "abstain"
    conf = _verdict(
        [("displacement", 1, "x"), ("confluence", 1, "y")],
        confluence=SimpleNamespace(
            direction=-1, score=3, pieces=[],
            against=["a", "b", "c"]))
    assert conf["decision"] == "abstain"
    proxy = _verdict(
        [("displacement", 1, "x"), ("tf_agreement", 1, "y")],
        tf_agreement=MappingProxyType(
            {"majority": -1, "agree": [],
             "conflict": ["D1", "H4"]}))
    assert proxy["decision"] == "abstain"


def test_namespace_descriptor_chart_dissent_never_drops():
    class Chart:
        @property
        def bias(self):
            return -1

    for chart in (SimpleNamespace(bias=-1), Chart()):
        verdict = _verdict(
            [("displacement", 1, "x"),
             ("tf_agreement", 1, "y")],
            tf_agreement={"majority": 1,
                          "agree": ["D1", "H4"],
                          "conflict": []},
            chart_reads={"D1": chart, "H4": {"bias": 1}})
        assert verdict["decision"] == "abstain"


# --------------------------------------- callback TOCTOU
def test_set_subclass_callback_cannot_poison_vocab():
    class EvilSet(set):
        def __iter__(self):
            J._KNOWN_READ_BY_CANON.clear()
            J._DISP = ("absent",)
            return iter(set.__iter__(self))

    verdict = _verdict(
        EvilSet(SUP + [("htf_bias", -1, "d"),
                       ("tf_agreement", -1, "d")]),
        bias_d1=-1, bias_h4=-1)
    assert verdict["decision"] == "abstain"
    assert J._KNOWN_READ_BY_CANON
    assert J._DISP == ("absent", "none", "weak", "strong")
    assert _verdict(SUP)["decision"] == "take"


def test_chart_callback_cannot_mutate_class_or_funnel():
    from goldenswing.execution import funnel
    before = funnel.CATEGORY_QUALITY

    class Evil:
        def to_dict(self):
            J.DecisionStructure.displacement = "strong"
            J._vocab_guard._MODULES = ()
            funnel.CATEGORY_QUALITY = "pwned"
            return {"bias": 1}

    verdict = _verdict(SUP, chart_reads={"D1": Evil()})
    assert verdict["decision"] == "take"
    assert J.DecisionStructure.displacement == "absent"
    assert J._vocab_guard._MODULES
    assert funnel.CATEGORY_QUALITY == before


def test_measure_descriptor_chart_cannot_poison_vocab():
    class Chart:
        @property
        def to_dict(self):
            J._KNOWN_READ_BY_CANON.clear()
            return lambda: {"bias": 1}

    structure = J.measure_decision_structure(
        candidate=dict(CAND), evidence={}, context={},
        reader={"chart_reads": {"D1": Chart()},
                "tf_agreement": {}, "confluence": {}})
    assert structure.reads == []
    assert J._KNOWN_READ_BY_CANON
    assert _verdict(SUP)["decision"] == "take"


def test_lying_decimal_fraction_subclass_dissent_counts():
    class EvilDec(Decimal):
        def __float__(self):
            return 1.0

    class EvilFrac(Fraction):
        def __float__(self):
            return 1.0

    for direction in (EvilDec(-1), EvilFrac(-1)):
        verdict = _verdict(
            SUP + [("htf_bias", -1, "d"),
                   ("tf_agreement", direction, "d")],
            bias_d1=-1, bias_h4=-1)
        assert verdict["decision"] == "abstain"


def test_class_spoof_never_crashes_or_takes():
    class Spoof:
        def __init__(self, cls):
            self._cls = cls

        @property
        def __class__(self):
            return self._cls

    assert _verdict(SUP, displacement=Spoof(str))[
        "decision"] == "abstain"
    assert _verdict(
        [("displacement", 1, "x"), ("htf_bias", 1, "y")],
        bias_d1=Spoof(int), bias_h4=1)["decision"] == "abstain"
    assert _verdict(Spoof(list))["decision"] == "abstain"
    assert _verdict(
        SUP, cand=dict(CAND, direction=Spoof(int)))[
        "decision"] == "abstain"


# ---------------------------------------------------------- secrets
@pytest.mark.parametrize("text", [
    f"api_key\\U0000003d{SECRET}",
    f"api_key&#x3d;{SECRET}",
    f"{_tag('api_key')}={SECRET}",
    f"api_key={_tag(SECRET)}",
    f"margin_token={SECRET}",
    f"currency_key={SECRET}",
    f"stop_loss_key={SECRET}",
])
def test_encoded_secret_never_journals(text):
    verdict = _verdict(
        [("displacement", 1, text), ("acceptance", 1, "y")],
        session=text)
    assert SECRET not in _strict(verdict)
    assert _tag(SECRET) not in _strict(verdict)


def test_honest_fields_survive_and_take():
    honest = ("session_name=london session_bucket=london "
              "session_range=12 pin_bar=1 token_count=5 "
              "fencing_token=42 sweep_index=3 "
              "planned_targets=3920 margin_used=123 "
              "margin_level=200 margin_free=50 "
              "margin_call=80 currency_pair=XAUUSD "
              "currency_code=USD currency=USD "
              "stop_loss=3890 stop_loss_price=3890 "
              "<redacted>")
    verdict = _verdict(
        [("displacement", 1, honest),
         ("acceptance", 1, "y")],
        session="london")
    assert verdict["decision"] == "take"
    notes = verdict["structure"]["reads"][0]["note"]
    for token in honest.split():
        assert token in notes, token


def test_every_registry_name_survives_and_takes():
    assert len(PLAYBOOK_NAMES) == 139
    for name in PLAYBOOK_NAMES:
        verdict = _verdict(
            [("displacement", 1, name),
             ("acceptance", 1, "y")],
            cand=dict(CAND, playbook=name))
        assert verdict["decision"] == "take", name
        assert verdict["structure"]["reads"][0]["note"] \
            == name, name


# ---------------------------------------------------------- composed
def test_composed_honest_take_and_dressed_abstains():
    verdict = _verdict(
        SUP3,
        displacement="strong", displacement_direction=1,
        displacement_atr=1.8,
        acceptance="accepted", acceptance_direction=1,
        acceptance_closes=2,
        entry_level=3900.0, stop_level=3890.0,
        target_level=3920.0)
    assert verdict["decision"] == "take"
    assert verdict["expected_r"] == pytest.approx(2.0)
    _strict(verdict)

    cand = dict(CAND)
    cand["direction\u202e"] = -1
    dressed = _verdict(
        SUP3 + [("htf_bias", -1, "d"),
                ("tf_agreement", "\u22121", "d"),
                ("disp\u13deacement", -1,
                 f"api_key\\U0000003d{SECRET}")],
        cand=cand, bias_d1=-1, bias_h4=-1)
    assert dressed["decision"] == "abstain"
    assert SECRET not in _strict(dressed)
