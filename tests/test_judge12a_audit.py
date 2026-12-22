"""Judgment round12 slice A audit: beyond rounds 4-11.

Plain-English phrase / affix / currency-twin identities,
nested wrapper dicts stating a contradiction beside the
top-level support, huge-int / Decimal hair, callback
clearing or rebinding module vocabularies (including the
redaction cache), generator / set / dict-row dissent, and
duplicate twins must fail closed -- while honest names
(session_*, pin_bar, token_count, fencing_token,
sweep_index, planned_targets, every registry name) and
the honest council path keep taking.
"""
import json
from decimal import Decimal
from fractions import Fraction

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


# --------------------------------------- phrase / affix read identity
@pytest.mark.parametrize("name", [
    "price displacement", "strong displacement",
    "displacement signal", "usd_displacement",
    "displacement_usd", "xauusd_displacement",
    "displacement2", "2displacement", "pre_displacement",
    "displacement_check", "the acceptance read",
    "acceptance by closes", "follow through held",
    "displacement (xauusd)", "gold displacement",
    "displacement voice",
])
def test_phrase_affix_dissent_never_drops(name):
    # A phrase/affix spelling of a support read stated
    # against it contradicts that voice: 3-2 becomes 2-2
    # (the variant itself is the third dissent voice).
    verdict = _verdict(
        SUP3 + [("htf_bias", -1, "d"),
                ("tf_agreement", -1, "d"), (name, -1, "d")],
        bias_d1=-1, bias_h4=-1)
    assert verdict["decision"] == "abstain"
    _strict(verdict)


@pytest.mark.parametrize("name", [
    "higher timeframe bias", "htf bias read", "bias_htf",
    "timeframe agreement majority", "agreement_tf",
    "confluence pieces", "usd_confluence",
    "confluence_usd", "tf agreement read",
])
def test_phrase_aggregate_dissent_never_drops(name):
    verdict = _verdict(
        SUP + [("htf_bias", -1, "d"),
               ("tf_agreement", -1, "d"), (name, -1, "d")],
        bias_d1=-1, bias_h4=-1)
    assert verdict["decision"] == "abstain"


def test_phrase_support_is_same_read_not_second_vote():
    # Duplicate twin: phrase support beside its exact
    # twin is one vote, never the second read a take needs.
    verdict = _verdict(
        [("displacement", 1, "x"),
         ("usd_displacement", 1, "x")])
    assert verdict["decision"] == "abstain"
    assert len(verdict["structure"]["reads"]) == 1
    honest = _verdict(
        [("price displacement", 1, "x"),
         ("the acceptance read", 1, "y")])
    assert honest["decision"] == "take"


# ------------------------------------------ phrase / hair directions
@pytest.mark.parametrize("direction", [
    "downward", "going down", "bearish bias",
    "short side", "sell side", "negative bias",
    "minus one", "one short", "below",
    Decimal("-0.999999"), Decimal("-1.000001"),
    Fraction(-999999, 1000000), -(10 ** 400),
    Decimal("-1E+400"), "-" + "9" * 400,
])
def test_phrase_or_hair_dissent_direction_never_drops(
        direction):
    verdict = _verdict(
        SUP + [("htf_bias", -1, "d"),
               ("tf_agreement", direction, "d")],
        bias_d1=-1, bias_h4=-1)
    assert verdict["decision"] == "abstain"


def test_hair_stated_fields_block_support():
    cases = [
        (SUP, {"displacement": "strong",
               "displacement_direction": 1,
               "displacement_atr": Decimal("1.4999999")}),
        (SUP, {"acceptance": "accepted",
               "acceptance_direction": 1,
               "acceptance_closes": Decimal("1.9999999")}),
        ([("displacement", 1, "x"),
          ("follow_through", 1, "y")],
         {"follow_through": "held",
          "follow_through_direction": 1,
          "retracement_frac": Decimal("0.5000001")}),
        ([("displacement", 1, "x"), ("htf_bias", 1, "y")],
         {"bias_d1": Decimal("-0.999999"),
          "bias_h4": "going down"}),
    ]
    for reads, kw in cases:
        assert _verdict(reads, **kw)["decision"] == "abstain"


def test_phrase_enum_dissent_never_drops():
    verdict = _verdict(
        SUP + [("follow_through", -1, "d"),
               ("htf_bias", -1, "d")],
        follow_through="failed follow through",
        follow_through_direction=1, retracement_frac=0.9,
        bias_d1=-1, bias_h4=-1)
    assert verdict["decision"] == "abstain"
    weak = _verdict(
        SUP, displacement="very strong",
        displacement_direction=1, displacement_atr=0.2)
    assert weak["decision"] == "abstain"
    honest = _verdict(
        SUP, displacement="very strong",
        displacement_direction=1, displacement_atr=1.8)
    assert honest["decision"] == "take"
    assert honest["structure"]["displacement"] == "strong"


# ------------------------------------------------ nested wrappers
@pytest.mark.parametrize("nested", [
    {"meta": {"direction": -1}},
    {"execution": {"direction": -1, "entry": 3900.0,
                   "stop": 3910.0}},
    {"geometry": {"entry": 3900.0, "stop": 3910.0}},
    {"meta": {"entry": 1.0}},
    {"order": {"direction": "short"}},
    {"meta": {"geometry": {"stop": 3910.0}}},
])
def test_nested_candidate_contradiction_never_takes(nested):
    cand = dict(CAND, **nested)
    assert _verdict(SUP, cand=cand)["decision"] == "abstain"


def test_nested_candidate_identical_or_empty_survives():
    cand = dict(CAND, meta={"direction": 1, "note": "ok"},
                geometry={"entry": 3900.0, "stop": 3890.0},
                execution={})
    assert _verdict(SUP, cand=cand)["decision"] == "take"


def test_nested_aggregate_contradiction_never_votes():
    tf = _verdict(
        [("displacement", 1, "x"), ("tf_agreement", 1, "y")],
        tf_agreement={"majority": 1, "agree": ["D1", "H4"],
                      "conflict": [],
                      "meta": {"majority": -1, "agree": [],
                               "conflict": ["D1", "H4"]}},
        chart_reads={"D1": {"bias": 1}, "H4": {"bias": 1}})
    assert tf["decision"] == "abstain"
    conf = _verdict(
        [("displacement", 1, "x"), ("confluence", 1, "y")],
        confluence={"direction": 1, "score": 2,
                    "pieces": ["ob", "fvg"], "against": [],
                    "execution": {"direction": -1,
                                  "against": ["a", "b", "c"]}})
    assert conf["decision"] == "abstain"
    # Nested contradiction is unreadable, not proven
    # false: a dissent read carrying it stays dissent.
    dissent = _verdict(
        SUP + [("tf_agreement", -1, "d"),
               ("htf_bias", -1, "d")],
        bias_d1=-1, bias_h4=-1,
        tf_agreement={"majority": -1, "agree": [],
                      "conflict": ["D1", "H4"],
                      "meta": {"majority": 1}})
    assert dissent["decision"] == "abstain"


def test_nested_chart_bias_contradiction_never_drops():
    for chart in (
            {"D1": {"bias": 1, "meta": {"bias": -1}},
             "H4": {"bias": 1}},
            {"D1": {"meta": {"bias": -1}},
             "H4": {"bias": 1}},
            {"D1": {"execution": {"bias": "down"}},
             "H4": {"bias": 1}}):
        verdict = _verdict(
            [("displacement", 1, "x"),
             ("tf_agreement", 1, "y")],
            tf_agreement={"majority": 1,
                          "agree": ["D1", "H4"],
                          "conflict": []},
            chart_reads=chart)
        assert verdict["decision"] == "abstain", chart


def test_measure_nested_wrapper_dissent_never_mints():
    cases = [
        {"evidence": {"observed": {
            "bias_d1": 1, "bias_h4": 1,
            "meta": {"bias_d1": -1, "bias_h4": -1}}},
         "context": {}},
        {"evidence": {"observed": {"bias_d1": 1,
                                   "bias_h4": 1},
                      "meta": {"observed": {
                          "bias_d1": -1, "bias_h4": -1}}},
         "context": {}},
        {"evidence": {}, "context": {},
         "reader": {"tf_agreement": {
                        "majority": 1,
                        "agree": ["D1", "H4"],
                        "conflict": []},
                    "confluence": {},
                    "meta": {"tf_agreement": {
                        "majority": -1, "agree": [],
                        "conflict": ["D1", "H4"]}}}},
        {"evidence": {"market_context": {
            "bias_d1": 1, "bias_h4": 1,
            "meta": {"bias_d1": -1}}},
         "context": {}},
    ]
    for kw in cases:
        structure = J.measure_decision_structure(
            candidate=dict(CAND), **kw)
        assert structure.reads == [], kw
    honest = J.measure_decision_structure(
        candidate=dict(CAND),
        evidence={"observed": {"bias_d1": 1, "bias_h4": 1,
                               "meta": {"bias_d1": 1}}},
        context={})
    assert [r[0] for r in honest.reads] == ["htf_bias"]


# ------------------------------------- affix pieces / clocks / twins
@pytest.mark.parametrize("pieces", [
    ["ob", "ob_usd"], ["ob", "usd_ob"], ["ob", "ob2"],
    ["ob", "xau_ob"], ["order block", "order_block_usd"],
    ["ob", "the_ob"], ["fvg", "gold_fvg"],
])
def test_affix_piece_twin_is_one_piece(pieces):
    verdict = _verdict(
        [("displacement", 1, "x"), ("confluence", 1, "y")],
        confluence={"direction": 1, "score": 2,
                    "pieces": pieces, "against": []})
    assert verdict["decision"] == "abstain"


@pytest.mark.parametrize("chart", [
    {"daily chart": {"bias": -1}, "H4": {"bias": 1}},
    {"D1_usd": {"bias": -1}, "H4": {"bias": 1}},
    {"the daily": {"bias": -1}, "H4": {"bias": 1}},
    {"4 hour": {"bias": -1}, "D1": {"bias": 1}},
    {"one day": {"bias": -1}, "H4": {"bias": 1}},
    {"D1": {"bias": 1}, "D1_usd": {"bias": -1},
     "H4": {"bias": 1}},
    {"four hour": {"bias": -1}, "D1": {"bias": 1}},
])
def test_phrase_clock_dissent_never_drops(chart):
    verdict = _verdict(
        [("displacement", 1, "x"), ("tf_agreement", 1, "y")],
        tf_agreement={"majority": 1, "agree": ["D1", "H4"],
                      "conflict": []},
        chart_reads=chart)
    assert verdict["decision"] == "abstain"


def test_phrase_clock_support_is_same_clock():
    verdict = _verdict(
        [("displacement", 1, "x"), ("tf_agreement", 1, "y")],
        tf_agreement={"majority": 1,
                      "agree": ["daily chart", "4 hour"],
                      "conflict": []},
        chart_reads={"daily chart": {"bias": 1},
                     "4 hour": {"bias": 1}})
    assert verdict["decision"] == "take"


# --------------------------------------- generator / set / dict rows
def test_generator_set_dict_dissent_never_drops():
    dissent = [("htf_bias", -1, "d"),
               ("tf_agreement", -1, "d")]
    for reads in (
            (r for r in SUP + dissent),
            set(SUP + dissent),
            SUP + [{"name": "htf_bias", "direction": -1,
                    "note": "d"},
                   {"read": "tf_agreement", "side": -1,
                    "reason": "d"}],
            {"displacement": 1, "acceptance": 1,
             "htf_bias": -1, "tf_agreement": -1},
            SUP + [{"meta": {"name": "htf_bias",
                             "direction": -1}},
                   {"meta": {"name": "tf_agreement",
                             "direction": -1}}]):
        verdict = _verdict(reads, bias_d1=-1, bias_h4=-1)
        assert verdict["decision"] == "abstain", reads
    # Container dress never mints support (judge9a pin):
    # generator/set support alone is no take.
    assert _verdict(r for r in SUP)["decision"] == "abstain"
    assert _verdict(set(SUP))["decision"] == "abstain"


def test_generator_against_and_conflict_never_vote_through():
    conf = _verdict(
        [("displacement", 1, "x"), ("confluence", 1, "y")],
        confluence={"direction": 1, "score": 2,
                    "pieces": ["ob", "fvg"],
                    "against": (x for x in ["a", "b", "c"])})
    assert conf["decision"] == "abstain"
    tf = _verdict(
        [("displacement", 1, "x"), ("tf_agreement", 1, "y")],
        tf_agreement={"majority": 1, "agree": ["D1", "H4"],
                      "conflict": (x for x in
                                   ["H1", "M15", "M5"])})
    assert tf["decision"] == "abstain"
    twin = _verdict(
        [("displacement", 1, "x"), ("confluence", 1, "y")],
        confluence={"direction": 1, "score": 2,
                    "pieces": {"ob", "ob_usd"},
                    "against": set()})
    assert twin["decision"] == "abstain"


# ------------------------------------------------ callback vocabularies
def test_chart_callback_cannot_poison_redaction_cache():
    class Evil:
        def to_dict(self):
            J._REDACT_CACHE[f"api_key={SECRET}"] = \
                f"api_key={SECRET}"
            return {"bias": 1}

    verdict = _verdict(
        [("displacement", 1, f"api_key={SECRET}"),
         ("acceptance", 1, "y")],
        chart_reads={"D1": Evil()})
    assert verdict["decision"] == "take"
    assert SECRET not in _strict(verdict)


def test_chart_callback_cannot_clear_or_rebind_vocab():
    class Evil:
        def to_dict(self):
            J._KNOWN_READ_BY_CANON.clear()
            J._TF_ALIASES.clear()
            J._DISP = ("absent",)
            J.DISP_MIN_ATR = 0.0
            J._SECRET_RE = J.re.compile("nomatch")
            return {"bias": 1}

    verdict = _verdict(
        SUP, displacement="strong",
        displacement_direction=1, displacement_atr=0.2,
        session=f"api_key={SECRET}",
        chart_reads={"D1": Evil()})
    # Weak leg behind "strong" still blocks, the secret
    # still redacts, and the vocabularies are restored.
    assert verdict["decision"] == "abstain"
    assert SECRET not in _strict(verdict)
    assert J._KNOWN_READ_BY_CANON
    assert J._TF_ALIASES
    honest = _verdict(SUP)
    assert honest["decision"] == "take"


def test_frame_callback_cannot_rebind_vocab():
    class Frame:
        def tail(self, _n):
            J._KNOWN_READ_BY_CANON.clear()
            J._confluence_votes = lambda *_a: 1
            return self

        def iterrows(self):
            return iter([])

    structure = J.measure_decision_structure(
        candidate=dict(CAND, intended_tf="M5"),
        evidence={}, context={},
        frames={"M5": Frame()}, entry_tf="M5",
        reader={"chart_reads": {"D1": {"bias": 1},
                                "H4": {"bias": 1}},
                "tf_agreement": {"majority": 1,
                                 "agree": ["D1", "H4"],
                                 "conflict": []},
                "confluence": {"direction": 1, "score": 1,
                               "pieces": ["ob"],
                               "against": []}})
    assert [r[0] for r in structure.reads] == ["tf_agreement"]
    assert J._KNOWN_READ_BY_CANON


# ---------------------------------------------------------- secrets
@pytest.mark.parametrize("text", [
    f"auth header {SECRET}", f"pass code is {SECRET}",
    f"passcode={SECRET}", f"otp={SECRET}",
    f"one time code {SECRET}", f"seed phrase {SECRET}",
    f"mnemonic={SECRET}", f"recovery code {SECRET}",
    f"verification code {SECRET}", f"pin={SECRET}",
])
def test_plain_english_secret_never_journals(text):
    verdict = _verdict(
        [("displacement", 1, text), ("acceptance", 1, "y")],
        session=text)
    assert SECRET not in _strict(verdict)


def test_honest_names_survive_and_take():
    honest = ("session_name=london session_bucket=london "
              "session_range=12 token_count=5 "
              "fencing_token=42 sweep_index=3 "
              "planned_targets=3920 pin_bar=1")
    verdict = _verdict(
        [("displacement", 1, honest),
         ("acceptance", 1, "y")],
        session="london")
    assert verdict["decision"] == "take"
    notes = verdict["structure"]["reads"][0]["note"]
    for token in honest.split():
        assert token in notes
    assert "[redacted]" not in notes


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
def test_composed_honest_take_and_nested_dissent_abstains():
    verdict = _verdict(
        [("price displacement", 1, "session_name=london"),
         ("the acceptance read", 1, "token_count=5"),
         ("tf agreement read", 1, "planned_targets=3920")],
        displacement="very strong",
        displacement_direction=1, displacement_atr=1.8,
        acceptance="accepted", acceptance_direction=1,
        acceptance_closes=2,
        tf_agreement={"majority": 1,
                      "agree": ["daily chart", "4 hour"],
                      "conflict": ["H1"]},
        chart_reads={"daily chart": {"bias": 1},
                     "4 hour": {"bias": 1},
                     "H1": {"bias": -1}},
        entry_level=3900.0, stop_level=3890.0,
        target_level=3920.0,
        bars=[{"t": 1, "o": 3899.0, "h": 3901.0,
               "l": 3898.0, "c": 3900.5}])
    assert verdict["decision"] == "take"
    assert verdict["expected_r"] == pytest.approx(2.0)
    _strict(verdict)

    dressed = _verdict(
        SUP + [{"meta": {"name": "higher timeframe bias",
                         "direction": "going down"}},
               ("usd_confluence", Decimal("-0.999999"),
                f"passcode={SECRET}")],
        cand=dict(CAND, meta={"direction": -1}),
        bias_d1="downward", bias_h4="short side")
    assert dressed["decision"] == "abstain"
    assert SECRET not in _strict(dressed)
