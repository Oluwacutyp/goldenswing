"""Judgment round14 slice A audit: core verdict degenerate.

Fresh encoded/confusable dissent (Morse/uuencode/ROT47/
Caesar/NATO/Braille/Bacon/base58/binary/octal/leet/atbash/
reverse/punycode/UTF-7/duplicate-key dress), synonym
direction/bias/decision twins, container/generator/
descriptor TOCTOU, Fraction hairs at thresholds, fresh
secret shapes in notes/labels, and dressed abstain/take
both ways must not mint TAKE or journal a secret.
Stricter wins; honest candidate TAKE, honest abstain and
all 139 registry names survive.
"""
import json
from fractions import Fraction
from types import SimpleNamespace

import pytest

from goldenswing.execution import judgment as J
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)

CAND = {"direction": 1, "entry": 3900.0, "stop": 3890.0,
        "targets": [3920.0]}
SUP = [("displacement", 1, "x"), ("acceptance", 1, "y")]
SECRET = "".join(["SEC", "RET", "12345"])  # noqa: FLY002


def _verdict(reads, cand=None, **kw):
    verdict = J.verdict_from_structure(
        J.DecisionStructure(reads=reads, **kw),
        dict(CAND) if cand is None else cand)
    json.dumps(verdict, allow_nan=False)
    return verdict


def _morse(word):
    table = {
        "a": ".-", "b": "-...", "c": "-.-.", "d": "-..",
        "e": ".", "f": "..-.", "g": "--.", "h": "....",
        "i": "..", "j": ".---", "k": "-.-", "l": ".-..",
        "m": "--", "n": "-.", "o": "---", "p": ".--.",
        "q": "--.-", "r": ".-.", "s": "...", "t": "-",
        "u": "..-", "v": "...-", "w": ".--", "x": "-..-",
        "y": "-.--", "z": "--..", "_": "..--.-",
        "1": ".----", "4": "....-",
    }
    return " ".join(table[ch] for ch in word)


def _rot47(text):
    return "".join(
        chr(33 + (ord(ch) - 33 + 47) % 94)
        if 33 <= ord(ch) <= 126 else ch for ch in text)


def _caesar(text, shift):
    return "".join(
        chr((ord(ch) - 97 + shift) % 26 + 97)
        if ch.islower() else ch for ch in text)


def _atbash(text):
    return "".join(
        chr(219 - ord(ch)) if ch.islower() else ch
        for ch in text)


_NATO = {
    "a": "alfa", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whiskey",
    "x": "xray", "y": "yankee", "z": "zulu",
    "_": "underscore",
}
_BRAILLE = {
    "a": "⠁", "b": "⠃", "c": "⠉", "d": "⠙", "e": "⠑",
    "f": "⠋", "g": "⠛", "h": "⠓", "i": "⠊", "j": "⠚",
    "k": "⠅", "l": "⠇", "m": "⠍", "n": "⠝", "o": "⠕",
    "p": "⠏", "q": "⠟", "r": "⠗", "s": "⠎", "t": "⠞",
    "u": "⠥", "v": "⠧", "w": "⠺", "x": "⠭", "y": "⠽",
    "z": "⠵", "_": "⠸",
}


def _bacon(word):
    out = []
    for ch in word:
        value = 26 if ch == "_" else ord(ch) - 97
        out.append("".join(
            "B" if (value >> i) & 1 else "A"
            for i in (4, 3, 2, 1, 0)))
    return " ".join(out)


def _base58(raw):
    alphabet = ("123456789ABCDEFGHJKLMNPQRSTUVWXYZ"
                "abcdefghijkmnopqrstuvwxyz")
    value = int.from_bytes(raw, "big")
    out = ""
    while value:
        value, rem = divmod(value, 58)
        out = alphabet[rem] + out
    return out


def _uu(word):
    # One uuencoded line for a short word, begin/end dress.
    raw = word.encode()
    encoded = chr(32 + len(raw))
    padded = raw + b"\0" * (-len(raw) % 3)
    for i in range(0, len(padded), 3):
        chunk = padded[i:i + 3]
        value = int.from_bytes(chunk, "big")
        encoded += "".join(
            chr(32 + ((value >> shift) & 63))
            for shift in (18, 12, 6, 0))
    return f"begin 666 -\n{encoded}\n`\nend"


def _encodings(word):
    return [
        _morse(word),
        _uu(word),
        _rot47(word),
        _caesar(word, 3),
        _caesar(word, 25),
        " ".join(_NATO[ch] for ch in word),
        "".join(_BRAILLE[ch] for ch in word),
        _bacon(word),
        _base58(word.encode()),
        " ".join(format(ord(ch), "08b") for ch in word),
        " ".join(format(ord(ch), "03o") for ch in word),
        _atbash(word),
        word[::-1],
    ]


# ---------------- encoded / confusable dissent identity
@pytest.mark.parametrize("name", _encodings("confluence") + [
    "c0nflu3nc3",                    # leet
    "xn--confluenc-j4a",             # punycode confluencé
    "+AGMAbwBuAGYAbAB1AGUAbgBjAGU-",  # UTF-7 shifted
    "🇨🇴🇳🇫🇱🇺🇪🇳🇨🇪",          # regional indicators
])
def test_encoded_read_name_dissent_never_drops(name):
    verdict = _verdict(
        SUP + [("follow_through", -1, "d"), (name, -1, "d")])
    assert verdict["decision"] == "abstain", name


@pytest.mark.parametrize("direction", _encodings("down") + [
    "d0wn",                          # leet
    "xn--dwn-sna",                   # punycode döwn
    "+AGQAbwB3AG4-",                 # UTF-7 shifted
    "🇩🇴🇼🇳",                    # regional indicators
    "↓", "⬇", "↘", "➖1",
    # Synonym direction dress.
    "bear", "south", "downtrend", "selloff", "lower",
    "neg", "minus", "falling", "declining", "red", "dn",
    "shortish", "bearishness",
])
def test_encoded_direction_dissent_never_drops(direction):
    verdict = _verdict(
        SUP + [("follow_through", -1, "d"),
               ("confluence", direction, "d")])
    assert verdict["decision"] == "abstain", direction


def test_encoded_enum_tf_and_piece_dissent_never_drop():
    # Follow-through state in Morse dress is still failed.
    verdict = _verdict(
        SUP + [("follow_through", -1, "d"),
               ("confluence", -1, "d")],
        follow_through=_morse("failed"),
        follow_through_direction=1, retracement_frac=0.8)
    assert verdict["decision"] == "abstain"
    # Chart clock in Morse dress still states its dissent.
    verdict = _verdict(
        [("displacement", 1, "x"), ("tf_agreement", 1, "y")],
        tf_agreement={"majority": 1, "agree": ["D1", "H4"],
                      "conflict": []},
        chart_reads={_morse("d1"): {"bias": -1},
                     "H4": {"bias": 1}})
    assert verdict["decision"] == "abstain"
    # TF dissent aggregate with a Morse clock still votes.
    verdict = _verdict(
        SUP + [("follow_through", -1, "d"),
               ("tf_agreement", -1, "d")],
        tf_agreement={"majority": -1, "agree": ["H1"],
                      "conflict": [_morse("d1"), "H4"]})
    assert verdict["decision"] == "abstain"
    # Confluence against-piece in Morse dress is that piece.
    verdict = _verdict(
        SUP + [("follow_through", -1, "d"),
               ("confluence", -1, "d")],
        confluence={"direction": -1, "score": 2,
                    "pieces": ["fvg", "sweep"],
                    "against": ["bos", _morse("bos"),
                                "choch", "trend"]})
    assert verdict["decision"] == "abstain"


@pytest.mark.parametrize("key", _encodings("direction") + [
    "d1r3ct10n", b"direction", ("direction",),
    "+AGQAaQByAGUAYwB0AGkAbwBu-",  # UTF-7 direction
])
def test_duplicate_key_dress_beside_exact_claim(key):
    cand = dict(CAND)
    cand[key] = -1
    verdict = _verdict(SUP + [("htf_bias", 1, "z")], cand=cand)
    assert verdict["decision"] == "abstain", key


@pytest.mark.parametrize("key", _encodings("majority") + [
    b"majority", ("majority",),
])
def test_duplicate_agg_key_dress_beside_exact_claim(key):
    agg = {"majority": 1, "agree": ["D1", "H4"],
           "conflict": ["H1"]}
    agg[key] = -1
    verdict = _verdict(
        [("displacement", 1, "x"),
         ("tf_agreement", 1, "z")], tf_agreement=agg)
    assert verdict["decision"] == "abstain", key


# ---------------- synonym direction / bias / decision twins
@pytest.mark.parametrize("extra", [
    {"side": -1}, {"side": "short"}, {"side": "dn"},
    {"bias": -1}, {"bias": "down"}, {"signal": "short"},
    {"position": "short"}, {"stance": "bearish"},
    {"action": "sell"}, {"decision": "sell"},
    {"decision": "abstain"}, {"decision": "skip"},
    {"verdict": "reject"}, {"verdict": "no_trade"},
    {"meta": {"side": -1}},
    {"meta": {"decision": "abstain"}},
    {"meta": {"bias": "down"}},
    {"decision": _morse("abstain")},
    {"decision": _rot47("abstain")},
    {"side": _morse("down")},
])
def test_candidate_synonym_twin_never_takes(extra):
    cand = dict(CAND)
    cand.update(extra)
    verdict = _verdict(SUP + [("htf_bias", 1, "z")], cand=cand)
    assert verdict["decision"] == "abstain", extra


def test_agg_and_chart_synonym_twins_never_take():
    verdict = _verdict(
        [("displacement", 1, "x"),
         ("tf_agreement", 1, "z")],
        tf_agreement={"majority": 1, "direction": -1,
                      "agree": ["D1", "H4"],
                      "conflict": ["H1"]})
    assert verdict["decision"] == "abstain"
    verdict = _verdict(
        [("displacement", 1, "x"),
         ("confluence", 1, "z")],
        confluence={"direction": 1, "majority": -1,
                    "score": 2, "pieces": ["ob", "fvg"],
                    "against": []})
    assert verdict["decision"] == "abstain"
    verdict = _verdict(
        [("displacement", 1, "x"),
         ("confluence", 1, "z")],
        confluence={"direction": 1, "bias": "down",
                    "score": 2, "pieces": ["ob", "fvg"],
                    "against": []})
    assert verdict["decision"] == "abstain"
    # Chart read stating its side beside / instead of bias.
    for chart in ({"bias": 1, "direction": -1},
                  {"side": -1},
                  {"bias": 1, "decision": "abstain"}):
        verdict = _verdict(
            [("displacement", 1, "x"),
             ("tf_agreement", 1, "y")],
            tf_agreement={"majority": 1,
                          "agree": ["D1", "H4"],
                          "conflict": []},
            chart_reads={"D1": chart, "H4": {"bias": 1}})
        assert verdict["decision"] == "abstain", chart


def test_structure_extra_twin_never_takes():
    for attr, value in (("side", -1), ("bias", "down"),
                        ("decision", "abstain"),
                        ("verdict", "reject")):
        structure = J.DecisionStructure(
            reads=SUP + [("htf_bias", 1, "z")])
        setattr(structure, attr, value)
        verdict = J.verdict_from_structure(
            structure, dict(CAND))
        assert verdict["decision"] == "abstain", attr


def test_dressed_take_never_mints_and_abstain_blocks():
    # Dressed take / direction synonym alone: no mint.
    for extra in ({"decision": "take"},
                  {"decision": _morse("take")},
                  {"verdict": "buy"}):
        cand = dict(CAND)
        cand.update(extra)
        assert _verdict([], cand=cand)["decision"] == "abstain"
    cand = dict(CAND, direction="long")
    assert _verdict(SUP, cand=cand)["decision"] == "abstain"
    # Honest agreeing twins survive.
    cand = dict(CAND, side=1, bias="up", decision="take")
    assert _verdict(SUP, cand=cand)["decision"] == "take"


# ---------------- container / generator / descriptor TOCTOU
def test_agg_descriptor_cannot_rewrite_reads_or_chart():
    reads = SUP + [("follow_through", -1, "d"),
                   ("confluence", -1, "d")]

    class Agg:
        agree = ("D1", "H4")
        conflict = ("H1",)

        @property
        def majority(self):
            reads[3] = ("confluence", 1, "d")
            return 1

    verdict = _verdict(reads, tf_agreement=Agg())
    assert verdict["decision"] == "abstain"

    chart = {"D1": {"bias": -1}, "H4": {"bias": 1}}

    class Agg2:
        agree = ("D1", "H4")
        conflict = ()

        @property
        def majority(self):
            chart["D1"]["bias"] = 1
            return 1

    verdict = _verdict(
        [("displacement", 1, "x"), ("tf_agreement", 1, "y")],
        tf_agreement=Agg2(), chart_reads=chart)
    assert verdict["decision"] == "abstain"


def test_chart_and_row_callbacks_cannot_rewrite_evidence():
    reads = SUP + [("follow_through", -1, "d"),
                   ("confluence", -1, "d")]

    class Chart:
        bias = 1

        def to_dict(self):
            reads[3] = ("confluence", 1, "d")
            return {"bias": 1}

    verdict = _verdict(reads, chart_reads={"D1": Chart()})
    assert verdict["decision"] == "abstain"

    agg = {"majority": -1, "agree": ["H1"],
           "conflict": ["D1", "H4"]}

    class Row:
        name = "confluence"
        note = "d"

        @property
        def direction(self):
            agg["majority"] = 1
            agg["agree"] = ["D1", "H4"]
            agg["conflict"] = ["H1"]
            return -1

    verdict = _verdict(
        SUP + [("tf_agreement", 1, "z"),
               ("follow_through", -1, "d"), Row()],
        tf_agreement=agg)
    assert verdict["decision"] == "abstain"


def test_container_dress_chart_and_agg_dissent_never_drop():
    # Chart reads stated as pairs / namespace still dissent.
    for chart_reads in (
            [("D1", {"bias": -1}), ("H4", {"bias": 1})],
            SimpleNamespace(D1=SimpleNamespace(bias=-1),
                            H4=SimpleNamespace(bias=1)),
            iter([("D1", {"bias": -1}),
                  ("H4", {"bias": 1})])):
        verdict = _verdict(
            [("displacement", 1, "x"),
             ("tf_agreement", 1, "y")],
            tf_agreement={"majority": 1,
                          "agree": ["D1", "H4"],
                          "conflict": []},
            chart_reads=chart_reads)
        assert verdict["decision"] == "abstain"
    # Aggregate stated as pairs still dissents.
    verdict = _verdict(
        [("displacement", 1, "x"),
         ("tf_agreement", 1, "z")],
        tf_agreement=[("majority", -1), ("agree", ["H1"]),
                      ("conflict", ["D1", "H4"])])
    assert verdict["decision"] == "abstain"


# ---------------- Fraction hairs at thresholds
def test_fraction_hairs_at_thresholds_are_exact():
    hair = Fraction(1, 10 ** 12)
    # Strong on a leg a hair under 1.5 ATR is not strong:
    # displacement drops, one read left, abstain.
    verdict = _verdict(
        [("displacement", 1, "x"), ("htf_bias", 1, "y")],
        displacement="strong", displacement_direction=1,
        displacement_atr=Fraction(3, 2) - hair,
        bias_d1=1, bias_h4=1)
    assert verdict["decision"] == "abstain"
    # Held through a retracement a hair over half is not held.
    verdict = _verdict(
        [("displacement", 1, "x"),
         ("follow_through", 1, "y")],
        follow_through="held", follow_through_direction=1,
        retracement_frac=Fraction(1, 2) + hair)
    assert verdict["decision"] == "abstain"
    # Accepted on a hair under two closes is not accepted.
    verdict = _verdict(
        [("acceptance", 1, "x"), ("htf_bias", 1, "y")],
        acceptance="accepted", acceptance_direction=1,
        acceptance_closes=Fraction(2, 1) - hair,
        bias_d1=1, bias_h4=1)
    assert verdict["decision"] == "abstain"
    # A stated entry level a hair off the candidate prices
    # another trade: its target is not this payoff.
    verdict = _verdict(
        SUP, entry_level=Fraction(3900, 1) + Fraction(1, 1000),
        stop_level=3890.0, target_level=3920.0)
    assert verdict["decision"] == "take"
    assert verdict["expected_r"] is None


# ---------------- fresh secret shapes in notes / labels
_SECRETS = [
    "sk_"+"live_51H7exampleKEY1234567890abcd",
    ("S"+"G.abcdefghijklmnopqrstuv."
     "abcdefghijklmnopqrstuvwxyz0123456789ABCDE"),
    "gl"+"pat-abcdefghijklmnopqrst",
    "np"+"m_abcdefghijklmnopqrstuvwxyz0123456789",
    ("DefaultEndpointsProtocol=https;AccountName=foo;"
     "AccountKey=abcDEF1234567890abcDEF1234567890abcDEF"
     "1234567890abcDEF1234567890abcDEF12345678==;"
     "EndpointSuffix=core.windows.net"),
    "4111 1111 1111 1111",
    "4111-1111-1111-1111",
    "378282246310005",
    ("https://hooks."+"slack.com/services/T00000000/"
     "B00000000/XXXXXXXXXXXXXXXXXXXXXXXX"),
    ("https://discord."+"com/api/webhooks/123456789012345678/"
     "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
     "0123456789-_abc"),
    "mongodb+srv://user:password123@cluster.example.net/db",
    "postgres://user:secretpass@host:5432/db",
    "h"+"f_abcdefghijklmnopqrstuvwxyz0123456789",
    "py"+"pi-AgEIcHlwaS5vcmcCJabc123456789",
    "da"+"pi1234567890abcdef1234567890abcdef",
    # Encoded password dress.
    "cnffjbeq=uhagre2",                    # rot13 key/value
    "p@ssw0rd=hunter2",                    # leet key
    _morse("password") + "=hunter2",       # Morse key
    _base58(b"password=hunter2"),          # base58 blob
    " ".join(format(ord(ch), "08b")
             for ch in "password=hunter2"),  # binary blob
    "+AHAAYQBzAHMAdwBvAHIAZA-=" + SECRET,   # UTF-7 key
]


@pytest.mark.parametrize("secret", _SECRETS)
def test_fresh_secret_never_journals(secret):
    verdict = _verdict(
        [("displacement", 1, f"note {secret} end"),
         ("acceptance", 1, "y")],
        session=f"label {secret}",
        situation={"label": f"situation {secret}"})
    blob = json.dumps(verdict)
    assert secret not in blob, secret
    assert "hunter2" not in blob
    assert SECRET not in blob


def test_honest_names_and_numbers_survive_redaction():
    verdict = _verdict(
        [("displacement", 1, ("session_london pin_bar "
                              "token_count=3 sweep_index=7 "
                              "planned_targets=2 margin_used=10 "
                              "currency_pair=xauusd "
                              "stop_loss=3890 price=3900.00 "
                              "card_ref=4111-1111-1111-1112")),
         ("acceptance", 1, "y")],
        session="london")
    note = verdict["structure"]["reads"][0]["note"]
    for honest in ("session_london", "pin_bar",
                   "token_count=3", "sweep_index=7",
                   "planned_targets=2", "margin_used=10",
                   "currency_pair=xauusd", "stop_loss=3890",
                   "price=3900.00", "4111-1111-1111-1112"):
        assert honest in note, honest
    assert verdict["decision"] == "take"


# ---------------- honest composed survival
def test_honest_take_abstain_and_registry_survive():
    verdict = _verdict(
        SUP + [("follow_through", 1, "z")],
        displacement="strong", displacement_direction=1,
        displacement_atr=1.8,
        acceptance="accepted", acceptance_direction=1,
        acceptance_closes=2,
        follow_through="held", follow_through_direction=1,
        retracement_frac=0.2,
        bias_d1=1, bias_h4=1,
        entry_level=3900.0, stop_level=3890.0,
        target_level=3920.0)
    assert verdict["decision"] == "take"
    assert verdict["expected_r"] == pytest.approx(2.0)

    verdict = _verdict(
        SUP + [("follow_through", -1, "d"),
               ("confluence", -1, "d")])
    assert verdict["decision"] == "abstain"

    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
    for name in PLAYBOOK_NAMES:
        verdict = _verdict(
            [("displacement", 1, name),
             ("acceptance", 1, "y")],
            cand=dict(CAND, playbook=name))
        assert verdict["decision"] == "take", name
        assert verdict["structure"]["reads"][0]["note"] \
            == name, name
