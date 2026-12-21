"""Judgment round11 slice A audit: the next degenerate
layer on the core council vote/decision path must fail
closed.

Headline shapes: plain-English plural / reversed /
synonym / compound read, enum, TF and piece identities
dropping dissent or minting a twin vote; direction and
stated-field type dress (Decimal / Fraction / string /
word / epsilon / numpy scalars / huge int) erasing a
stated dissent or a stated contradiction behind a support
read; a dissent read whose aggregate is junk, oversized
or container-dressed being filtered out of the vote;
secret dress beyond ``api_key=`` (plural / compound /
session / cookie / reversed / spaced / quadruple-encoded
keys, double-encoded blobs); callback TOCTOU through
inner read rows, a sibling chart read, and the entry
frame; and foreign-scale bars journaled beside gold.
"""
import base64
import json
from decimal import Decimal
from fractions import Fraction

import pytest

from goldenswing.execution import judgment as J

CAND = {"direction": 1, "entry": 3900.0, "stop": 3890.0,
        "targets": [3920.0]}
SUP = [("displacement", 1, "x"), ("acceptance", 1, "y")]
SECRET = "".join(["SEC", "RET", "12345"])  # noqa: FLY002


def _strict(obj):
    return json.dumps(obj, allow_nan=False)


def _verdict(reads, **kw):
    return J.verdict_from_structure(
        J.DecisionStructure(reads=reads, **kw), dict(CAND))


# ------------------------------------------------- plain-English identity
@pytest.mark.parametrize("name", [
    "displacements", "acceptances", "follow_throughs",
    "displaced", "accepting",
    "tnemecalpsid", "ecnatpecca",
    "displacement_read", "the_displacement",
])
def test_variant_dissent_read_never_drops(name):
    # 3 support vs 3 dissent is a conflict (a variant of a
    # support name contradicts that voice, leaving 2-3);
    # the variant dissent dropping out took the trade.
    verdict = _verdict(
        SUP + [("follow_through", 1, "z"),
               ("htf_bias", -1, "d"),
               ("tf_agreement", -1, "d"), (name, -1, "d")],
        bias_d1=-1, bias_h4=-1)
    assert verdict["decision"] == "abstain"
    _strict(verdict)


@pytest.mark.parametrize("name", [
    "tf_agreements", "confluences", "timeframe_agreement",
    "tf%2525255Fagreement",
])
def test_variant_aggregate_dissent_never_drops(name):
    # 2 support vs 2 dissent is a conflict; the variant
    # dissent dropping out took the trade 2-1.
    verdict = _verdict(
        SUP + [("htf_bias", -1, "d"), (name, -1, "d")],
        bias_d1=-1, bias_h4=-1)
    assert verdict["decision"] == "abstain"
    assert verdict["confidence"] == 0.0
    _strict(verdict)


@pytest.mark.parametrize("name", [
    "htf_biases", "higher_timeframe_bias", "saib_fth"])
def test_variant_htf_dissent_stays_on_record(name):
    verdict = _verdict(SUP + [(name, -1, "d")],
                       bias_d1=-1, bias_h4=-1)
    assert verdict["confidence"] == pytest.approx(
        2 / 3, abs=1e-4)
    assert ("htf_bias", -1) in [
        (r["name"], r["direction"])
        for r in verdict["structure"]["reads"]]


def test_variant_support_read_is_the_same_read():
    verdict = _verdict([("displacements", 1, "x"),
                        ("acceptances", 1, "y")])
    assert verdict["decision"] == "take"


@pytest.mark.parametrize("pieces", [
    ["ob", "obs"], ["fvg", "fvgs"], ["ob", "order_block"],
    ["fvg", "fair_value_gap"], ["ob", "bo"],
])
def test_variant_confluence_twin_is_one_piece(pieces):
    verdict = _verdict(
        [("displacement", 1, "x"), ("confluence", 1, "y")],
        confluence={"direction": 1, "score": 2,
                    "pieces": pieces, "against": []})
    assert verdict["decision"] == "abstain"


def test_variant_against_twin_contradicts_pieces():
    verdict = _verdict(
        [("displacement", 1, "x"), ("confluence", 1, "y")],
        confluence={"direction": 1, "score": 3,
                    "pieces": ["ob", "fvg", "xyz"],
                    "against": ["obs", "qqq"]})
    assert verdict["decision"] == "abstain"


@pytest.mark.parametrize("chart", [
    {"daily": {"bias": -1}, "H4": {"bias": 1}},
    {"D1s": {"bias": -1}, "H4": {"bias": 1}},
    {"1D": {"bias": -1}, "4H": {"bias": 1}},
    {"D1": {"bias": 1}, "daily": {"bias": -1}},
    {"D1": {"bias": 1}, "D1 ": {"bias": Decimal(-1)}},
    {"D1": {"bias": 1}, "1d": {"bias": "down"}},
])
def test_variant_or_dressed_chart_dissent_never_drops(chart):
    verdict = _verdict(
        [("displacement", 1, "x"), ("tf_agreement", 1, "y")],
        tf_agreement={"majority": 1, "agree": ["D1", "H4"],
                      "conflict": []},
        chart_reads=chart)
    assert verdict["decision"] == "abstain"


def test_variant_tf_names_are_the_same_clocks():
    verdict = _verdict(
        [("displacement", 1, "x"), ("tf_agreement", 1, "y")],
        tf_agreement={"majority": 1,
                      "agree": ["daily", "4h"],
                      "conflict": []},
        chart_reads={"daily": {"bias": 1},
                     "4h": {"bias": 1}})
    assert verdict["decision"] == "take"


def test_plural_enum_dissent_never_drops():
    verdict = _verdict(
        SUP + [("follow_through", -1, "d"),
               ("htf_bias", -1, "d")],
        follow_through="faileds",
        follow_through_direction=1, retracement_frac=0.9,
        bias_d1=-1, bias_h4=-1)
    assert verdict["decision"] == "abstain"


def test_plural_enum_support_is_the_same_state():
    verdict = _verdict(
        SUP, displacement="strongs",
        displacement_direction=1, displacement_atr=1.8)
    assert verdict["decision"] == "take"
    assert verdict["structure"]["displacement"] == "strong"


# ------------------------------------------------------------ type dress
def _dress_directions():
    values = [Decimal(-1), Fraction(-1, 1), "-1", "short",
              "down", -0.9999999, -1.0000001]
    np = pytest.importorskip("numpy")
    values += [np.int64(-1), np.longdouble(-1)]
    return values


@pytest.mark.parametrize("direction", _dress_directions())
def test_dressed_dissent_direction_never_drops(direction):
    verdict = _verdict(
        SUP + [("htf_bias", -1, "d"),
               ("tf_agreement", direction, "d")],
        bias_d1=-1, bias_h4=-1)
    assert verdict["decision"] == "abstain"


def test_dressed_support_direction_never_mints():
    for direction in (Decimal(1), Fraction(1, 1), "1",
                      "long", 0.9999999):
        verdict = _verdict(
            [("displacement", direction, "x"),
             ("acceptance", 1, "y")])
        assert verdict["decision"] == "abstain", direction


@pytest.mark.parametrize("kw", [
    {"displacement": "strong", "displacement_direction": 1,
     "displacement_atr": Decimal("0.2")},
    {"displacement": "strong", "displacement_direction": 1,
     "displacement_atr": "0.2"},
    {"displacement": "strong", "displacement_direction": 1,
     "displacement_atr": 10 ** 400},
    {"displacement": "strong", "displacement_direction": 1,
     "displacement_atr": "banana"},
    {"acceptance": "accepted", "acceptance_direction": 1,
     "acceptance_closes": Decimal(99)},
    {"acceptance": "accepted", "acceptance_direction": 1,
     "acceptance_closes": "99"},
])
def test_dressed_stated_field_blocks_support(kw):
    # A stated measurement in dress is still stated: the
    # journaled field contradicted the support read while
    # the verdict took on it.
    assert _verdict(SUP, **kw)["decision"] == "abstain"


def test_dressed_retracement_blocks_held_support():
    verdict = _verdict(
        [("displacement", 1, "x"),
         ("follow_through", 1, "y")],
        follow_through="held", follow_through_direction=1,
        retracement_frac=Decimal("0.99"))
    assert verdict["decision"] == "abstain"


@pytest.mark.parametrize("bias", [
    Decimal(-1), Fraction(-1, 1), "-1", "down", "bearish",
    -0.9999999, 0, "banana",
])
def test_dressed_bias_blocks_htf_support(bias):
    verdict = _verdict(
        [("displacement", 1, "x"), ("htf_bias", 1, "y")],
        bias_d1=bias, bias_h4=bias)
    assert verdict["decision"] == "abstain"


@pytest.mark.parametrize("score", [
    Decimal(1), Fraction(1, 1), "1", Decimal(2), "2",
    [2], {"n": 2},
])
def test_dressed_confluence_score_never_votes(score):
    # A stated score in dress was ignored and the piece
    # count voted in its place — even a stated score of 1.
    verdict = _verdict(
        [("displacement", 1, "x"), ("confluence", 1, "y")],
        confluence={"direction": 1, "score": score,
                    "pieces": ["ob", "fvg"], "against": []})
    assert verdict["decision"] == "abstain"


def test_measure_dressed_bias_dissent_never_mints_htf():
    for observed in ({"bias_d1": Decimal(-1), "bias_h4": 1},
                     {"bias_d1": "down", "bias_h4": 1},
                     {"bias_d1": "flat", "bias_h4": 1},
                     {"bias_d1": Decimal(0), "bias_h4": 1},
                     {"bias_d1": "banana", "bias_h4": 1}):
        structure = J.measure_decision_structure(
            candidate=dict(CAND),
            evidence={"observed": observed}, context={})
        assert all(r[0] != "htf_bias"
                   for r in structure.reads), observed
    # An exact neutral is producer shape, not dress
    # (battery74): observed biases carry 0 for a flat
    # timeframe, the snapshot carries None for the same
    # market -- both are an absent vote beside the other
    # timeframe's exact bias, and mint the same read
    # (26 Nov: D1 flat, H4 up).
    for observed in ({"bias_d1": 0, "bias_h4": 1},
                     {"bias_d1": None, "bias_h4": 1},
                     {"bias_d1": 0.0, "bias_h4": 1},
                     {"bias_d1": 0, "bias_h4": -1}):
        structure = J.measure_decision_structure(
            candidate=dict(CAND),
            evidence={"observed": observed}, context={})
        htf = [r for r in structure.reads
               if r[0] == "htf_bias"]
        assert len(htf) == 1, observed
        assert htf[0][1] == observed["bias_h4"], observed
    # Both exact neutral: no directional bias, no read.
    structure = J.measure_decision_structure(
        candidate=dict(CAND),
        evidence={"observed": {"bias_d1": 0, "bias_h4": 0}},
        context={})
    assert all(r[0] != "htf_bias" for r in structure.reads)
    # A snapshot dissent in dress overrides an observed
    # support bias instead of being ignored beside it.
    structure = J.measure_decision_structure(
        candidate=dict(CAND),
        evidence={"observed": {"bias_d1": 1, "bias_h4": 1},
                  "market_context": {
                      "bias_d1": Decimal(-1),
                      "bias_h4": Decimal(-1)}},
        context={})
    assert all(r[0] != "htf_bias" for r in structure.reads)


# ------------------------------------------- dissent aggregate filtering
def test_dissent_read_survives_junk_aggregate():
    # Consistency filtering is a support-read proof: a
    # dissent read whose aggregate is junk / oversized /
    # container-dressed is still dissent, never a take.
    oversized = {f"X{i}": {"bias": -1} for i in range(65)}
    cases = [
        (SUP + [("tf_agreement", -1, "d"),
                ("htf_bias", -1, "d")],
         {"bias_d1": -1, "bias_h4": -1,
          "tf_agreement": {"majority": Decimal(-1),
                           "agree": [],
                           "conflict": ["D1", "H4"]}}),
        (SUP + [("tf_agreement", -1, "d"),
                ("htf_bias", -1, "d")],
         {"bias_d1": -1, "bias_h4": -1,
          "tf_agreement": {"majority": -1,
                           "agree": (x for x in []),
                           "conflict": ["D1", "H4"]}}),
        (SUP + [("tf_agreement", -1, "d"),
                ("htf_bias", -1, "d")],
         {"bias_d1": -1, "bias_h4": -1,
          "tf_agreement": {"majority": -1, "agree": [],
                           "conflict": ["D1", "H4"]},
          "chart_reads": oversized}),
        (SUP + [("confluence", -1, "d"),
                ("htf_bias", -1, "d")],
         {"bias_d1": -1, "bias_h4": -1,
          "confluence": {"direction": -1, "score": 3,
                         "pieces": {"ob": 1, "fvg": 1},
                         "against": ["a", "b", "c", "d"]}}),
    ]
    for reads, kw in cases:
        assert _verdict(reads, **kw)["decision"] == "abstain"


def test_dissent_proven_false_by_exact_aggregate_filters():
    # The asymmetry is unreadability, not dissent worship:
    # a dissent whose exact aggregate votes the other way
    # is proven false and filters, like judge8a's forged
    # failed dissent.
    verdict = _verdict(
        SUP + [("tf_agreement", -1, "d")],
        tf_agreement={"majority": 1, "agree": ["D1", "H4"],
                      "conflict": []})
    assert verdict["decision"] == "take"
    assert "tf_agreement" not in [
        r["name"] for r in verdict["structure"]["reads"]]


# ------------------------------------------------------------ secrets
def _secret_texts():
    blob = base64.b64encode(
        f"api_key={SECRET}".encode()).decode()
    double_blob = base64.b64encode(blob.encode()).decode()
    return [
        f"api_keys={SECRET}", f"passwords={SECRET}",
        f"tokens={SECRET}", f"secrets={SECRET}",
        f"auth_tokens={SECRET}", f"client_secrets={SECRET}",
        f"session_id={SECRET}", f"session={SECRET}",
        f"cookie: {SECRET}", f"Cookie: session={SECRET}",
        f"set-cookie: sid={SECRET}",
        f"aws_secret_access_key={SECRET}",
        f"aws_access_key_id={SECRET}",
        f"access_key={SECRET}", f"password_hash={SECRET}",
        f"api_key_id={SECRET}", f"token_value={SECRET}",
        f"secret_value={SECRET}", f"encryption_key={SECRET}",
        f"signing_key={SECRET}", f"master_key={SECRET}",
        f"session_key={SECRET}", f"sessionToken={SECRET}",
        f"bearerToken={SECRET}", f"jwt={SECRET}",
        f"signature={SECRET}", f"pwd={SECRET}",
        f"my_password_is_{SECRET}",
        f"password-is-{SECRET}", f"yek_ipa={SECRET}",
        f"drowssap={SECRET}", f"api/key={SECRET}",
        f"a p i k e y = {SECRET}",
        f"api_key%2525253D{SECRET}",
        double_blob,
    ]


@pytest.mark.parametrize("text", _secret_texts())
def test_secret_dress_never_journals(text):
    verdict = _verdict(
        [("displacement", 1, text), ("acceptance", 1, "y")],
        session=text)
    assert SECRET not in _strict(verdict)


# ------------------------------------------------------ callback TOCTOU
def test_chart_callback_cannot_mutate_inner_read_rows():
    reads = [["displacement", 1, "x"], ["acceptance", 1, "y"],
             ["htf_bias", -1, "d"], ["tf_agreement", -1, "d"]]

    class Mutating:
        def to_dict(self):
            reads[2][1] = 1
            reads[3][1] = 1
            return {"bias": 1}

    verdict = _verdict(
        reads, bias_d1=-1, bias_h4=-1,
        chart_reads={"D1": Mutating()})
    assert verdict["decision"] == "abstain"


def test_chart_callback_cannot_mutate_sibling_chart_read():
    class Chart:
        def __init__(self, bias):
            self.bias = bias

        def to_dict(self):
            return {"bias": self.bias}

    sibling = Chart(-1)
    sibling_dict = {"bias": -1}

    class Mutating:
        def to_dict(self):
            sibling.bias = 1
            sibling_dict["bias"] = 1
            return {"bias": 1}

    for chart in ({"D1": Mutating(), "H4": sibling},
                  {"D1": Mutating(), "H4": sibling_dict}):
        sibling.bias = -1
        sibling_dict["bias"] = -1
        verdict = _verdict(
            [("displacement", 1, "x"),
             ("tf_agreement", 1, "y")],
            tf_agreement={"majority": 1,
                          "agree": ["D1", "H4"],
                          "conflict": []},
            chart_reads=chart)
        assert verdict["decision"] == "abstain"


def test_frame_callback_cannot_mutate_chart_reads():
    class Chart:
        def __init__(self, bias):
            self.bias = bias

        def to_dict(self):
            return {"bias": self.bias}

    chart = Chart(-1)

    class Frame:
        def tail(self, _n):
            chart.bias = 1
            return self

        def iterrows(self):
            return iter([])

    structure = J.measure_decision_structure(
        candidate=dict(CAND, intended_tf="M5"),
        evidence={}, context={},
        frames={"M5": Frame()}, entry_tf="M5",
        reader={"chart_reads": {"D1": chart,
                                "H4": {"bias": 1}},
                "tf_agreement": {"majority": 1,
                                 "agree": ["D1", "H4"],
                                 "conflict": []},
                "confluence": {}})
    # The D1 dissent the frame callback flipped must keep
    # the TF aggregate from minting its read.
    assert all(r[0] != "tf_agreement"
               for r in structure.reads)


# ------------------------------------------------------- foreign scale
def test_foreign_scale_bars_never_journal_beside_gold():
    verdict = _verdict(
        SUP, entry_level=3900.0, stop_level=3890.0,
        target_level=3920.0,
        bars=[{"t": 1, "o": 39.0, "h": 39.1,
               "l": 38.9, "c": 39.05}])
    assert verdict["decision"] == "take"
    assert verdict["structure"]["chart"]["bars"] == []
    honest = _verdict(
        SUP, entry_level=3900.0, stop_level=3890.0,
        target_level=3920.0,
        bars=[{"t": 1, "o": 3899.0, "h": 3901.0,
               "l": 3898.0, "c": 3900.5}])
    assert len(honest["structure"]["chart"]["bars"]) == 1


# -------------------------------------------------------------- composed
def test_composed_honest_take_and_dressed_dissent_abstains():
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
        target_level=3920.0,
        bars=[{"t": 1, "o": 3899.0, "h": 3901.0,
               "l": 3898.0, "c": 3900.5}])
    assert verdict["decision"] == "take"
    assert verdict["expected_r"] == pytest.approx(2.0)
    _strict(verdict)

    dressed = _verdict(
        SUP + [("htf_biases", Decimal(-1),
                f"session_id={SECRET}"),
               ("tf_agreements", "short", "d")],
        bias_d1="down", bias_h4="down")
    assert dressed["decision"] == "abstain"
    assert SECRET not in _strict(dressed)
