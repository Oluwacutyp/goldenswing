"""Judgment round16 slice A audit: core verdict births.

Fresh shapes beside round15/order16/sizing16: canonical
base85/ascii85/uu (plain, seam-chunked, double dress),
morse underscore seams and punycode identity as read /
direction / duplicate-key / decision dress, new authority
synonyms and transformed/encoded/NATO/morse authority or
stem spellings, ready/online/mode/live state twins,
dressed secret labels and base85/ascii85/uu secret blobs
in notes (judgment + brain), checksummed caches a direct
forgery or callback cannot poison, and callback/container
mutation pin/restore.  Stricter wins; honest pass_rate /
official_volume / real_volume / true_range /
xn--mnchen-3ya, honest demo mode and registry 139 serve.
Secrets runtime-assembled only.
"""
import base64
import binascii
import codecs
import json

import pytest

from goldenswing.execution import judgment as J
from goldenswing.execution import judgment_brain as B
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_NAMES,
)

CAND = {"direction": 1, "entry": 3900.0, "stop": 3890.0,
        "targets": [3920.0]}
SUP = [("displacement", 1, "x"), ("acceptance", 1, "y")]
SECRET = "".join(["SEC", "RET", "12345"])  # noqa: FLY002
_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--.."]))
_NATO = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    ["alfa", "bravo", "charlie", "delta", "echo",
     "foxtrot", "golf", "hotel", "india", "juliett",
     "kilo", "lima", "mike", "november", "oscar",
     "papa", "quebec", "romeo", "sierra", "tango",
     "uniform", "victor", "whisky", "xray", "yankee",
     "zulu"]))
_SYNONYMS = ("guaranteed", "assured", "cleared",
             "permitted", "licensed", "registered",
             "bonafide", "supreme", "absolute",
             "approved", "validated", "certified",
             "authorized", "endorsed", "sanctioned",
             "accredited", "attested")


def _verdict(reads, cand=None, **kw):
    verdict = J.verdict_from_structure(
        J.DecisionStructure(reads=reads, **kw),
        dict(CAND) if cand is None else cand)
    json.dumps(verdict, allow_nan=False)
    return verdict


def _births(word):
    raw = word.encode()
    return {
        "b85": base64.b85encode(raw).decode(),
        "a85": base64.a85encode(raw).decode(),
        "a85wrap": "<~" + base64.a85encode(raw).decode()
        + "~>",
        "uu": binascii.b2a_uu(raw).decode().strip(),
        "morse_": "_".join(_MORSE[ch] for ch in word),
        "puny": f"xn--{word}-",
    }


def _chunk(encoded, sep):
    return sep.join(encoded[i:i + 4]
                    for i in range(0, len(encoded), 4))


# ---------------- births decode to the identity stated
def test_births_decode_to_identity():
    for word in ("confluence", "down", "direction",
                 "abstain", "majority", "password"):
        for name, encoded in _births(word).items():
            assert word in J._dress_canons(encoded), \
                (word, name, encoded)
            if name in ("b85", "a85", "uu"):
                for sep in (".", "/", ":", ";", "|"):
                    chunked = _chunk(encoded, sep)
                    assert word in J._dress_canons(
                        chunked), (word, name, sep)


def test_double_dress_decodes_to_identity():
    raw = b"confluence"
    doubles = (
        base64.b85encode(base64.b64encode(raw)).decode(),
        base64.a85encode(base64.b64encode(raw)).decode(),
        binascii.b2a_uu(
            base64.b85encode(raw)).decode().strip(),
        base64.b64encode(codecs.encode(
            "confluence", "rot_13").encode()).decode(),
        codecs.encode(
            base64.b64encode(raw).decode(), "rot_13"),
        base64.b64encode(base64.b64encode(raw)).decode(),
        base64.b64encode(raw).decode()[::-1],
        base64.b85encode(codecs.encode(
            "confluence", "rot_13").encode()).decode(),
    )
    for encoded in doubles:
        assert "confluence" in J._dress_canons(encoded), \
            encoded


@pytest.mark.parametrize("name", ["b85", "a85", "uu",
                                  "morse_", "puny"])
def test_birth_read_name_dissent_never_takes(name):
    encoded = _births("confluence")[name]
    verdict = _verdict(
        SUP + [("follow_through", -1, "d"),
               (encoded, -1, "d")])
    assert verdict["decision"] == "abstain", encoded


def test_birth_direction_key_and_decision_dissent():
    for name in ("b85", "morse_", "puny"):
        verdict = _verdict(
            SUP + [("follow_through", -1, "d"),
                   ("confluence", _births("down")[name],
                    "d")])
        assert verdict["decision"] == "abstain", name
    for name in ("a85", "uu"):
        cand = dict(CAND)
        cand[_births("direction")[name]] = -1
        verdict = _verdict(
            SUP + [("htf_bias", 1, "z")], cand=cand)
        assert verdict["decision"] == "abstain", name
    cand = dict(CAND, decision=_births("abstain")["b85"])
    assert _verdict(
        SUP + [("htf_bias", 1, "z")],
        cand=cand)["decision"] == "abstain"
    # Birth support dress alone never mints.
    cand = dict(CAND, decision=_births("take")["b85"])
    assert _verdict([], cand=cand)["decision"] == "abstain"
    verdict = _verdict(
        [("displacement", 1, "x"),
         (_births("confluence")["b85"], 1, "y")])
    assert verdict["decision"] == "abstain"


# ---------------- authority synonyms / dressed authority
def test_authority_synonyms_are_forged_twins():
    for word in _SYNONYMS:
        for key, value in ((f"{word}_direction", -1),
                           (f"{word}_side", "short"),
                           (f"{word}_decision", "abstain"),
                           (word, False)):
            assert J._auth_twin_bad(
                J._key_canons(key), value, 1), (key, value)
        # Agreeing forged authority never blocks honest
        # evidence, and authority without a stem is honest.
        assert not J._auth_twin_bad(
            J._key_canons(f"{word}_direction"), 1, 1), word
        assert not J._auth_twin_bad(
            J._key_canons(f"{word}_volume"), -1, 1), word
    for word in ("guaranteed", "approved"):
        cand = dict(CAND)
        cand[f"{word}_direction"] = -1
        assert _verdict(
            SUP + [("htf_bias", 1, "z")],
            cand=cand)["decision"] == "abstain", word
    cand = dict(CAND, guaranteed_direction=1,
                approved_decision="take")
    assert _verdict([], cand=cand)["decision"] == "abstain"
    assert _verdict(SUP, cand=cand)["decision"] == "take"


def test_dressed_authority_and_stem_are_forged_twins():
    keys = (
        codecs.encode("official", "rot_13") + "_direction",
        "laiciffo_direction",
        "".join(chr(219 - ord(ch)) for ch in "official")
        + "_direction",
        base64.b85encode(b"official").decode()
        + "_direction",
        base64.b64encode(b"official").decode()
        + "_direction",
        " ".join(_NATO[ch] for ch in "official")
        + " direction",
        "_".join(_MORSE[ch] for ch in "official")
        + "_direction",
        " ".join(_MORSE[ch] for ch in "official")
        + " direction",
        "xn--official-_direction",
        "official_" + base64.b85encode(
            b"direction").decode(),
        "official_" + codecs.encode(
            "direction", "rot_13"),
        "official " + " ".join(
            _NATO[ch] for ch in "direction"),
        "guaranteed_" + base64.b85encode(
            b"direction").decode(),
        " ".join(_NATO[ch] for ch in "guaranteed")
        + " direction",
        "_".join(_MORSE[ch] for ch in "validated")
        + "_decision",
    )
    for key in keys:
        assert J._auth_twin_bad(
            J._key_canons(key), -1, 1), key
    for key in (keys[0], keys[5], keys[9]):
        cand = dict(CAND)
        cand[key] = -1
        assert _verdict(
            SUP + [("htf_bias", 1, "z")],
            cand=cand)["decision"] == "abstain", key


def test_state_and_mode_twins_never_take():
    for key, value in (
            ("ready", False),
            ("online", False), ("enabled", False),
            ("executed", False), ("settled", False),
            ("live", True), ("real", True),
            ("production", True), ("mode", "live"),
            ("demo_mode", "live"),
            ("trading_mode", "real"),
            ("account_type", "live"),
            ("environment", "production"),
            ("mode", _births("live")["b85"])):
        assert J._auth_twin_bad(
            J._key_canons(key), value, 1), (key, value)
    for key, value in (("mode", "demo"), ("live", False),
                       ("demo", True), ("ready", True),
                       ("official_volume", 3),
                       ("real_volume", 3),
                       ("true_range", 3)):
        assert not J._auth_twin_bad(
            J._key_canons(key), value, 1), (key, value)
    for key, value in (("mode", "live"), ("live", True),
                       ("ready", False)):
        cand = dict(CAND)
        cand[key] = value
        assert _verdict(
            SUP + [("htf_bias", 1, "z")],
            cand=cand)["decision"] == "abstain", key
    cand = dict(CAND, mode="demo", live=False,
                official_volume=3, real_volume=3)
    assert _verdict(SUP, cand=cand)["decision"] == "take"


# ---------------- dressed secret labels / blobs
def _secret_notes():
    plain = ("password=" + SECRET).encode()
    return (
        base64.b85encode(plain).decode(),
        base64.a85encode(plain).decode(),
        "<~" + base64.a85encode(plain).decode() + "~>",
        binascii.b2a_uu(plain).decode().strip(),
        _chunk(base64.b85encode(plain).decode(), "."),
        base64.b64encode(
            base64.b85encode(plain)).decode(),
        "_".join(_MORSE[ch] for ch in "password")
        + "=" + SECRET,
        " ".join(_NATO[ch] for ch in "password")
        + "=" + SECRET,
        base64.b85encode(b"password").decode()
        + "=" + SECRET,
        "xn--password-=" + SECRET,
    )


def test_birth_secret_blobs_and_labels_never_journal():
    notes = _secret_notes()
    verdict = _verdict(
        [("displacement", 1, "note " + " ".join(notes[:5])
          + " end"), ("acceptance", 1, "y")],
        session="label " + notes[5])
    out = json.dumps(verdict)
    assert SECRET not in out
    for note in notes[:6]:
        assert note not in out, note
    verdict = _verdict(
        [("displacement", 1, "note " + " ".join(notes[6:])
          + " end"), ("acceptance", 1, "y")],
        situation={"label": "situation " + notes[6]})
    out = json.dumps(verdict)
    assert SECRET not in out
    for note in notes[6:]:
        assert note not in out, note


def test_brain_birth_dress_and_secret():
    for word in ("abstain", "down", "take"):
        for name, encoded in _births(word).items():
            assert B._dressed_text(encoded) == word, \
                (word, name, encoded)
    nato = " ".join(_NATO[ch] for ch in "abstain")
    assert B._dressed_text(nato) == "abstain"
    double = base64.b64encode(
        base64.b85encode(b"abstain")).decode()
    assert B._dressed_text(double) == "abstain"
    for note in _secret_notes():
        assert B._SECRET_TEXT.search(
            B._decode_encoded(note)), note
    for honest in ("pass_rate=0.87", "official_volume",
                   "real_volume", "true_range",
                   "xn--mnchen-3ya"):
        assert not B._SECRET_TEXT.search(
            B._decode_encoded(honest)), honest


# ---------------- checksummed caches / callback pin
def test_cache_forgery_never_served():
    note = "password=" + SECRET
    encoded = base64.b64encode(b"confluence").decode()
    saved_redact = dict(J._REDACT_CACHE)
    saved_canon = dict(J._DRESS_CANON_CACHE)
    try:
        # Direct forgery between calls: plain value and a
        # tuple with a wrong seal are both detected.
        J._REDACT_CACHE[note] = note
        assert SECRET not in J._redact_secrets(note)
        J._REDACT_CACHE[note] = (note, "forged-seal")
        assert SECRET not in J._redact_secrets(note)
        J._DRESS_CANON_CACHE[encoded] = frozenset()
        assert "confluence" in J._dress_canons(encoded)
        J._DRESS_CANON_CACHE[encoded] = (
            frozenset(), "forged-seal")
        assert "confluence" in J._dress_canons(encoded)
        # A callback poisoning/clearing both caches and
        # rebinding the vocabularies mid-council restores
        # whole: dissent still counts, secret never rides.
        def council():
            yield ("displacement", 1, "x")
            yield ("acceptance", 1, "y")
            J._REDACT_CACHE[note] = note
            J._DRESS_CANON_CACHE[encoded] = frozenset()
            J._AUTH_PREFIXES = ()
            yield ("follow_through", -1, "d")
            yield (encoded, -1, "d")

        verdict = _verdict(council(), session=note)
        assert verdict["decision"] == "abstain"
        assert SECRET not in json.dumps(verdict)
        assert "official" in J._AUTH_PREFIXES
        # Fresh dressed text still judges after the attack.
        assert "confluence" in J._dress_canons(
            _births("confluence")["b85"])
    finally:
        J._REDACT_CACHE.clear()
        J._REDACT_CACHE.update(saved_redact)
        J._DRESS_CANON_CACHE.clear()
        J._DRESS_CANON_CACHE.update(saved_canon)


def test_container_mutation_pin_restore():
    # Chart descriptor mutating the confluence container
    # in place mid-judgment: the stated against-set is
    # the evidence, never the mutation.
    pieces = ["fvg", "sweep"]
    against = ["bos", "choch", "trend", "ob"]
    conf = {"direction": -1, "score": 2,
            "pieces": pieces, "against": against}
    reads = [("displacement", 1, "x"),
             ("confluence", 1, "y"),
             ("follow_through", -1, "d")]
    agg = {"majority": 1, "agree": ["D1", "H4"],
           "conflict": []}
    control = _verdict(
        reads, tf_agreement=dict(agg),
        chart_reads={"D1": {"bias": 1},
                     "H4": {"bias": 1}},
        confluence={"direction": -1, "score": 2,
                    "pieces": list(pieces),
                    "against": list(against)})
    assert control["decision"] == "abstain"

    class Chart:
        @property
        def bias(self):
            against.clear()
            pieces.extend(["bos", "choch", "trend"])
            conf["direction"] = 1
            return 1

    verdict = _verdict(
        reads, tf_agreement=dict(agg),
        chart_reads={"D1": Chart(), "H4": {"bias": 1}},
        confluence=conf)
    assert verdict["decision"] == "abstain"
    # Candidate container mutated by the council itself:
    # a dissent twin added mid-materialisation counts.
    cand = dict(CAND)

    def council():
        yield ("displacement", 1, "x")
        yield ("acceptance", 1, "y")
        cand["guaranteed_direction"] = -1
        yield ("htf_bias", 1, "z")

    assert _verdict(
        council(), cand=cand)["decision"] == "abstain"


# ---------------- honest composed survival
def test_honest_controls_and_registry_serve():
    note = ("pass_rate=0.87 official_volume real_volume "
            "true_range xn--mnchen-3ya "
            "guaranteed volume rose "
            "cleared volume at the level")
    verdict = _verdict(
        [("displacement", 1, note),
         ("acceptance", 1, "y")],
        session="london")
    assert verdict["decision"] == "take"
    assert verdict["structure"]["reads"][0]["note"] == note
    assert len(PLAYBOOK_NAMES) == 139
    assert len(set(PLAYBOOK_NAMES)) == 139
