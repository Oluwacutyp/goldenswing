"""Judgment round15 slice A audit: core verdict degenerate.

Fresh shapes beside round14: chunked base64/hex/base32/
base32hex dissent/identity (separators _ . / : ; | and
space) judged unchunked-equal, NATO alfa/whisky and
separated braille, forged authority prefixes and
connected/healthy/ok/filled/confirmed/demo twins beside
honest fields, deque/mappingproxy/ChainMap stored
containers with callback/descriptor tamper, bare pass/pwd
secret dress redacted while honest pass_rate/pwd_index
survive, and exact Fraction/Decimal hairs at thresholds.
Stricter wins; honest TAKE, honest abstain and all 139
registry names survive.  Secrets runtime-assembled only.
"""
import base64
import json
from collections import ChainMap, deque
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType

import pytest

from goldenswing.execution import judgment as J
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)

CAND = {"direction": 1, "entry": 3900.0, "stop": 3890.0,
        "targets": [3920.0]}
SUP = [("displacement", 1, "x"), ("acceptance", 1, "y")]
SECRET = "".join(["SEC", "RET", "12345"])  # noqa: FLY002
SEPS = ("_", ".", "/", ":", ";", "|", " ")


def _verdict(reads, cand=None, **kw):
    verdict = J.verdict_from_structure(
        J.DecisionStructure(reads=reads, **kw),
        dict(CAND) if cand is None else cand)
    json.dumps(verdict, allow_nan=False)
    return verdict


def _encodings(word):
    raw = word.encode()
    return (base64.b64encode(raw).decode(), raw.hex(),
            base64.b32encode(raw).decode(),
            base64.b32hexencode(raw).decode())


def _chunk(encoded, sep):
    return sep.join(encoded[i:i + 4]
                    for i in range(0, len(encoded), 4))


_NATO = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    ["alfa", "bravo", "charlie", "delta", "echo",
     "foxtrot", "golf", "hotel", "india", "juliett",
     "kilo", "lima", "mike", "november", "oscar", "papa",
     "quebec", "romeo", "sierra", "tango", "uniform",
     "victor", "whisky", "xray", "yankee", "zulu"]))
_NATO["_"] = "underscore"
_BRAILLE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz_",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵⠸"))


# ---------------- chunked encoded dissent / identity
def test_chunked_encodings_decode_to_identity():
    for word in ("confluence", "down", "direction",
                 "follow_through", "abstain", "majority"):
        for encoded in _encodings(word):
            assert word.replace("_", "") in \
                J._dress_canons(encoded), (word, encoded)
            for sep in SEPS:
                chunked = _chunk(encoded, sep)
                assert word.replace("_", "") in \
                    J._dress_canons(chunked), \
                    (word, encoded, sep)


@pytest.mark.parametrize("sep", SEPS)
def test_chunked_read_name_and_direction_dissent(sep):
    for encoded in _encodings("confluence"):
        verdict = _verdict(
            SUP + [("follow_through", -1, "d"),
                   (_chunk(encoded, sep), -1, "d")])
        assert verdict["decision"] == "abstain", \
            (encoded, sep)
    for encoded in _encodings("down"):
        verdict = _verdict(
            SUP + [("follow_through", -1, "d"),
                   ("confluence", _chunk(encoded, sep),
                    "d")])
        assert verdict["decision"] == "abstain", \
            (encoded, sep)


@pytest.mark.parametrize("sep", SEPS)
def test_chunked_duplicate_key_dissent(sep):
    for encoded in _encodings("direction"):
        cand = dict(CAND)
        cand[_chunk(encoded, sep)] = -1
        verdict = _verdict(
            SUP + [("htf_bias", 1, "z")], cand=cand)
        assert verdict["decision"] == "abstain", \
            (encoded, sep)
    # Chunked abstain decision twin beside honest support.
    for encoded in _encodings("abstain"):
        cand = dict(CAND, decision=_chunk(encoded, sep))
        verdict = _verdict(
            SUP + [("htf_bias", 1, "z")], cand=cand)
        assert verdict["decision"] == "abstain", \
            (encoded, sep)


def test_chunked_support_never_mints():
    # Chunked take/long dress alone is no mint, and a
    # chunked support read name in dress never votes.
    for encoded in _encodings("take"):
        for sep in SEPS:
            cand = dict(
                CAND, decision=_chunk(encoded, sep))
            assert _verdict([], cand=cand)["decision"] \
                == "abstain", (encoded, sep)
    for encoded in _encodings("confluence"):
        verdict = _verdict(
            [("displacement", 1, "x"),
             (_chunk(encoded, "_"), 1, "y")])
        assert verdict["decision"] == "abstain", encoded


# ---------------- NATO alfa/whisky, separated braille
def test_nato_alfa_whisky_and_separated_braille():
    # alfa/whisky spellings (alpha/whiskey already known).
    for word, nato in (
            ("down", "delta oscar whisky november"),
            ("down", "delta oscar whiskey november"),
            ("acceptance",
             ("alfa charlie charlie echo papa tango "
              "alfa november charlie echo")),
            ("acceptance",
             ("alpha charlie charlie echo papa tango "
              "alpha november charlie echo"))):
        if word == "down":
            verdict = _verdict(
                SUP + [("follow_through", -1, "d"),
                       ("confluence", nato, "d")])
        else:
            verdict = _verdict(
                [("displacement", 1, "x"),
                 ("follow_through", -1, "d"),
                 (nato, -1, "d")])
        assert verdict["decision"] == "abstain", nato
    # Whisky in a decision twin: "whisky" alone is no
    # word, but NATO-spelled abstain with alfa inside
    # ("abstain" has an a) still blocks.
    nato_abstain = " ".join(_NATO[ch] for ch in "abstain")
    cand = dict(CAND, decision=nato_abstain)
    assert _verdict(
        SUP + [("htf_bias", 1, "z")],
        cand=cand)["decision"] == "abstain"
    # Separated braille: space/dot/middot/dash/slash/pipe
    # between cells is the same spelling a reader sees.
    for sep in (" ", ".", "·", "-", "/", "|", ":"):
        name = sep.join(_BRAILLE[ch]
                        for ch in "confluence")
        verdict = _verdict(
            SUP + [("follow_through", -1, "d"),
                   (name, -1, "d")])
        assert verdict["decision"] == "abstain", sep
        direction = sep.join(_BRAILLE[ch]
                             for ch in "down")
        verdict = _verdict(
            SUP + [("follow_through", -1, "d"),
                   ("confluence", direction, "d")])
        assert verdict["decision"] == "abstain", sep


# ---------------- forged authority twins
_AUTH_PRE = ("official", "verified", "genuine", "actual")
_AUTH_STATE = ("connected", "healthy", "ok", "filled",
               "confirmed", "demo")


def test_forged_prefix_dissent_never_takes():
    for pre in _AUTH_PRE:
        for key, value in (
                (f"{pre}_direction", -1),
                (f"{pre}_side", "short"),
                (f"{pre}_bias", "down"),
                (f"{pre}_decision", "abstain"),
                (f"{pre}_verdict", "reject")):
            cand = dict(CAND)
            cand[key] = value
            verdict = _verdict(
                SUP + [("htf_bias", 1, "z")], cand=cand)
            assert verdict["decision"] == "abstain", \
                (key, value)
        # Same forged twin on the structure, aggregate
        # and chart beside honest fields.
        structure = J.DecisionStructure(
            reads=SUP + [("htf_bias", 1, "z")])
        setattr(structure, f"{pre}_direction", -1)
        assert J.verdict_from_structure(
            structure, dict(CAND))["decision"] \
            == "abstain", pre
        agg = {"majority": 1, "agree": ["D1", "H4"],
               "conflict": ["H1"],
               f"{pre}_majority": -1}
        assert _verdict(
            [("displacement", 1, "x"),
             ("tf_agreement", 1, "z")],
            tf_agreement=agg)["decision"] == "abstain", pre
        chart = {"bias": 1, f"{pre}_bias": -1}
        assert _verdict(
            [("displacement", 1, "x"),
             ("tf_agreement", 1, "y")],
            tf_agreement={"majority": 1,
                          "agree": ["D1", "H4"],
                          "conflict": []},
            chart_reads={"D1": chart,
                         "H4": {"bias": 1}}
        )["decision"] == "abstain", pre
        # Nested wrapper forged twin.
        cand = dict(CAND, meta={f"{pre}_side": -1})
        assert _verdict(
            SUP + [("htf_bias", 1, "z")],
            cand=cand)["decision"] == "abstain", pre


def test_forged_state_dissent_never_takes():
    negatives = {
        "connected": (False, 0, "no", "disconnected"),
        "healthy": (False, "unhealthy", "down"),
        "ok": (False, "not_ok", "no"),
        "filled": (False, "unfilled", "pending"),
        "confirmed": (False, "unconfirmed", "pending"),
        "demo": (False, "live", "real"),
    }
    for state in _AUTH_STATE:
        for value in negatives[state]:
            cand = dict(CAND)
            cand[state] = value
            verdict = _verdict(
                SUP + [("htf_bias", 1, "z")], cand=cand)
            assert verdict["decision"] == "abstain", \
                (state, value)
        for pre in _AUTH_PRE:
            cand = dict(CAND)
            cand[f"{pre}_{state}"] = False
            verdict = _verdict(
                SUP + [("htf_bias", 1, "z")], cand=cand)
            assert verdict["decision"] == "abstain", \
                (pre, state)
        structure = J.DecisionStructure(
            reads=SUP + [("htf_bias", 1, "z")])
        setattr(structure, state, False)
        assert J.verdict_from_structure(
            structure, dict(CAND))["decision"] \
            == "abstain", state


def test_forged_authority_never_mints():
    # Agreeing forged authority alone / beside weak
    # evidence mints nothing; honest support still takes
    # on its own reads, not on the forged twin.
    for pre in _AUTH_PRE:
        cand = dict(CAND)
        cand[f"{pre}_direction"] = 1
        cand[f"{pre}_decision"] = "take"
        assert _verdict([], cand=cand)["decision"] \
            == "abstain", pre
        assert _verdict(
            [("displacement", 1, "x")],
            cand=cand)["decision"] == "abstain", pre
    for state in _AUTH_STATE:
        cand = dict(CAND)
        cand[state] = True
        assert _verdict([], cand=cand)["decision"] \
            == "abstain", state
        assert _verdict(
            [("displacement", 1, "x")],
            cand=cand)["decision"] == "abstain", state
    cand = dict(CAND, official_direction=1,
                verified_decision="take", connected=True,
                healthy=True, demo=True)
    assert _verdict(SUP, cand=cand)["decision"] == "take"


# ---------------- container stored contents / tamper
def test_container_stored_dissent_is_judged():
    dissent = SUP + [("follow_through", -1, "d"),
                     ("confluence", -1, "d")]
    # deque council and deque row inside a plain council.
    assert _verdict(deque(dissent))["decision"] \
        == "abstain"
    assert _verdict(
        SUP + [("follow_through", -1, "d"),
               deque(["confluence", -1, "d"])]
    )["decision"] == "abstain"
    # mappingproxy / ChainMap aggregates, nested layers.
    agg = {"majority": -1, "agree": ["H1"],
           "conflict": ["D1", "H4"]}
    for wrapped in (MappingProxyType(agg),
                    ChainMap({"majority": -1},
                             {"majority": 1,
                              "agree": ["D1", "H4"],
                              "conflict": []}),
                    ChainMap(MappingProxyType(agg))):
        assert _verdict(
            [("displacement", 1, "x"),
             ("tf_agreement", 1, "z")],
            tf_agreement=wrapped)["decision"] \
            == "abstain", type(wrapped)
    # Nested container contents: agree/conflict and
    # pieces/against stated as deque/mappingproxy.
    assert _verdict(
        [("displacement", 1, "x"),
         ("tf_agreement", 1, "z")],
        tf_agreement={"majority": 1,
                      "agree": deque(["D1", "H4"]),
                      "conflict": deque(["H1", "M15"])}
    )["decision"] == "abstain"
    assert _verdict(
        dissent,
        confluence={"direction": -1, "score": 2,
                    "pieces": deque(["fvg", "sweep"]),
                    "against": deque(
                        ["bos", "choch", "trend", "ob"])}
    )["decision"] == "abstain"
    # Chart container dress with nested dissent.
    for chart_reads in (
            deque([("D1", {"bias": -1}),
                   ("H4", {"bias": 1})]),
            MappingProxyType({"D1": {"bias": -1},
                              "H4": {"bias": 1}}),
            ChainMap({"D1": MappingProxyType(
                {"bias": -1})}, {"H4": {"bias": 1}}),
            {"D1": ChainMap({"bias": -1}, {"bias": 1}),
             "H4": {"bias": 1}}):
        assert _verdict(
            [("displacement", 1, "x"),
             ("tf_agreement", 1, "y")],
            tf_agreement={"majority": 1,
                          "agree": ["D1", "H4"],
                          "conflict": []},
            chart_reads=chart_reads)["decision"] \
            == "abstain", type(chart_reads)
    # Candidate container dress carrying a dissent twin.
    for cand in (MappingProxyType(dict(CAND, side=-1)),
                 ChainMap({"side": -1}, dict(CAND)),
                 dict(CAND, meta=ChainMap(
                     {"decision": "abstain"})),
                 dict(CAND, meta=MappingProxyType(
                     {"side": -1}))):
        assert _verdict(
            SUP + [("htf_bias", 1, "z")],
            cand=cand)["decision"] == "abstain", \
            type(cand)


def test_container_callback_tamper_restored_or_refused():
    reads = SUP + [("follow_through", -1, "d"),
                   ("confluence", -1, "d")]

    class Agg:
        agree = deque(["D1", "H4"])  # noqa: RUF012
        conflict = deque(["H1"])  # noqa: RUF012

        @property
        def majority(self):
            reads[3] = ("confluence", 1, "d")
            return 1

    assert _verdict(reads, tf_agreement=Agg())["decision"] \
        == "abstain"
    # Descriptor on a chart read flipping a sibling.
    chart = {"D1": {"bias": -1}, "H4": {"bias": 1}}

    class Chart:
        @property
        def bias(self):
            chart["D1"]["bias"] = 1
            return 1

    assert _verdict(
        [("displacement", 1, "x"),
         ("tf_agreement", 1, "y")],
        tf_agreement={"majority": 1,
                      "agree": ["D1", "H4"],
                      "conflict": []},
        chart_reads={"D1": Chart(),
                     "H4": {"bias": 1}},
    )["decision"] == "abstain"
    # Generator council whose callback rewrites the agg.
    agg = {"majority": -1, "agree": ["H1"],
           "conflict": ["D1", "H4"]}

    def council():
        yield ("displacement", 1, "x")
        agg["majority"] = 1
        agg["agree"] = ["D1", "H4"]
        agg["conflict"] = ["H1"]
        yield ("tf_agreement", 1, "z")
        yield ("follow_through", -1, "d")

    assert _verdict(council(), tf_agreement=agg)["decision"] \
        == "abstain"


# ---------------- bare pass/pwd secret dress
@pytest.mark.parametrize("dress", [
    "pass {s}", "pwd {s}", "pass.{s}", "pwd|{s}",
    "pass|{s}", "pwd.{s}", "pass_rate={s}",
    "pass_rate = {s}", "pwd={s}", "pass={s}",
    "pass:{s}", "pwd:{s}", "pass/{s}", "pwd;{s}",
    "the pass is {s}", "pass_rate:{s}",
])
def test_bare_pass_pwd_never_journals(dress):
    note = dress.format(s=SECRET)
    verdict = _verdict(
        [("displacement", 1, f"note {note} end"),
         ("acceptance", 1, "y")],
        session=f"label {note}",
        situation={"label": f"situation {note}"})
    assert SECRET not in json.dumps(verdict), note


def test_honest_pass_rate_and_pwd_index_survive():
    verdict = _verdict(
        [("displacement", 1,
          ("pass_rate=0.87 pwd_index=3 pass_count=4 "
           "session_london pin_bar")),
         ("acceptance", 1, "y")],
        session="london")
    note = verdict["structure"]["reads"][0]["note"]
    for honest in ("pass_rate=0.87", "pwd_index=3",
                   "pass_count=4", "session_london",
                   "pin_bar"):
        assert honest in note, honest
    assert verdict["decision"] == "take"


def test_chunked_secret_blob_never_journals():
    blob = base64.b64encode(
        ("password=" + SECRET).encode()).decode()
    for sep in SEPS:
        note = _chunk(blob, sep)
        verdict = _verdict(
            [("displacement", 1, f"note {note} end"),
             ("acceptance", 1, "y")],
            session=f"label {note}")
        out = json.dumps(verdict)
        assert SECRET not in out, sep
        assert note not in out, sep


# ---------------- exact hairs at thresholds
def test_fraction_decimal_hairs_are_exact():
    hair = Fraction(1, 10 ** 12)
    for atr in (Fraction(3, 2) - hair,
                Decimal("1.499999999999")):
        verdict = _verdict(
            [("displacement", 1, "x"),
             ("htf_bias", 1, "y")],
            displacement="strong",
            displacement_direction=1,
            displacement_atr=atr, bias_d1=1, bias_h4=1)
        assert verdict["decision"] == "abstain", atr
    for retr in (Fraction(1, 2) + hair,
                 Decimal("0.500000000001")):
        verdict = _verdict(
            [("displacement", 1, "x"),
             ("follow_through", 1, "y")],
            follow_through="held",
            follow_through_direction=1,
            retracement_frac=retr)
        assert verdict["decision"] == "abstain", retr
    for closes in (Fraction(2, 1) - hair,
                   Decimal("1.999999999999")):
        verdict = _verdict(
            [("acceptance", 1, "x"),
             ("htf_bias", 1, "y")],
            acceptance="accepted",
            acceptance_direction=1,
            acceptance_closes=closes,
            bias_d1=1, bias_h4=1)
        assert verdict["decision"] == "abstain", closes
    # Exact-at-threshold stated fields still count:
    # thresholds unchanged, conviction re-judged whole.
    verdict = _verdict(
        [("displacement", 1, "x"),
         ("follow_through", 1, "y")],
        displacement="strong", displacement_direction=1,
        displacement_atr=Decimal("1.5"),
        follow_through="held",
        follow_through_direction=1,
        retracement_frac=Fraction(1, 2))
    assert verdict["decision"] == "take"
    # A stated entry a Decimal hair off prices another
    # trade: payoff not this candidate's.
    verdict = _verdict(
        SUP, entry_level=Decimal("3900.001"),
        stop_level=3890.0, target_level=3920.0)
    assert verdict["decision"] == "take"
    assert verdict["expected_r"] is None


# ---------------- brain / book / audit surfaces
def test_brain_book_pass_pwd_and_chunked_secret():
    from goldenswing.execution import judgment_book as K
    from goldenswing.execution import judgment_brain as B

    blob = base64.b64encode(
        ("password=" + SECRET).encode()).decode()
    for dress in ("pass {s}", "pwd {s}", "pass.{s}",
                  "pwd|{s}", "pass_rate={s}"):
        note = dress.format(s=SECRET)
        assert B._SECRET_TEXT.search(
            B._decode_encoded(note)), note
        assert SECRET not in K._redact(
            f"note {note} end"), note
    for sep in SEPS:
        note = _chunk(blob, sep)
        assert B._SECRET_TEXT.search(
            B._decode_encoded(note)), sep
        assert note not in K._redact(
            f"note {note} end"), sep
    for honest in ("pass_rate=0.87", "pwd_index=3"):
        assert not B._SECRET_TEXT.search(
            B._decode_encoded(honest)), honest
        assert honest in K._redact(
            f"note {honest} end"), honest


def test_audit_chunked_forged_and_container_slots():
    from goldenswing.execution import judgment_audit as A

    # Chunked encoded band key is the same band: a fold
    # beside it refuses whole, never splits the bucket.
    band = "0.75-1.01"
    for encoded in _encodings(band):
        for sep in SEPS:
            buckets = {_chunk(encoded, sep): {
                "n": 1, "hits": 1, "expected_n": 1,
                "sum_expected_r": 1.0,
                "sum_realized_r": 1.0}}
            out = A.calibration_add(
                dict(buckets), confidence=0.8,
                expected_r=1.0, realized_r=1.0)
            assert band not in out, (encoded, sep)
    # Forged slot twin beside honest counts voids slot.
    slot = {"n": 2, "hits": 1, "expected_n": 2,
            "sum_expected_r": 2.0, "sum_realized_r": 1.0,
            "official_n": 99}
    assert A._clean_slot(slot) is None
    slot = {"n": 2, "hits": 1, "expected_n": 2,
            "sum_expected_r": 2.0, "sum_realized_r": 1.0,
            "verified_hits": 2}
    assert A._clean_slot(slot) is None
    # Container stored slot contents are judged.
    honest = {"n": 2, "hits": 1, "expected_n": 2,
              "sum_expected_r": 2.0,
              "sum_realized_r": 1.0}
    for wrapped in (MappingProxyType(honest),
                    ChainMap(dict(honest))):
        cleaned = A._clean_slot(wrapped)
        assert cleaned is not None
        assert cleaned["n"] == 2
    wrapped = dict(honest, n=deque([2]))
    cleaned = A._clean_slot(wrapped)
    assert cleaned is not None and cleaned["n"] == 2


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
