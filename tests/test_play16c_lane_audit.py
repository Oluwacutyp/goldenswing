"""Playbooks round16 slice C: registry identity + label judges
against the Reader16/Data16 births.

Failing-first pins on base 85da3b6: authority-synonym affixes
(validated_/attested_/accredited_/confirmed_/vetted_/proven_/
endorsed_/sanctioned_/legitimate_/legit_/officially_ beside
qm_m5 / hot_scalp, fused and mid-name too) declared as second
census entries; transformed authority affixes (reversed /
caesar / base64-low / hex / leet / NATO-spelled official or
approved) declared; encoding-label twins (b85_/a85_/uu_/xn_/
morse_/puny_ wearing a base85/rot13/reversed/caesar identity,
xn_qm_m5) declared.  In prose, the same synonyms beside a
registered identity, transformed/encoded/spelled authority
(rot13/reversed/atbash/caesar/base64/base32/base85/ascii85
framed/uu/hex/punycode/NATO/morse any separator/braille)
beside qm_m5, encoded identity (base85/ascii85/uu/punycode
homoglyph/morse/NATO/reversed) beside an authority word, and
base85/ascii85/uu/morse dissent or secret payloads (chunked
too, secret labels in punycode/base85/uu/morse dress) all read
clean.  Intelligence record redaction let uu/morse secret
payloads and a punycode secret label ride verbatim.

Honest pins: all 139 registry names stay live and clean,
pass_rate / true_range / xn--mnchen-3ya / official_volume
stand, authority-affixed non-twins (validated_volume,
proven_breakout) and a genuinely new name still declare.
"""
import base64
import binascii
import codecs

import pytest

from goldenswing.execution import playbook_registry as R
from goldenswing.intelligence import playbooks as IP
from goldenswing.playbooks.base import Playbook

VAL = "abcd" + "1234" + "efgh"
SYNONYMS = ("validated", "attested", "accredited", "confirmed",
            "vetted", "proven", "endorsed", "sanctioned",
            "legitimate", "legit", "officially")
_MORSE = {v: k for k, v in {
    ".-": "a", "-...": "b", "-.-.": "c", "-..": "d", ".": "e",
    "..-.": "f", "--.": "g", "....": "h", "..": "i",
    ".---": "j", "-.-": "k", ".-..": "l", "--": "m", "-.": "n",
    "---": "o", ".--.": "p", "--.-": "q", ".-.": "r",
    "...": "s", "-": "t", "..-": "u", "...-": "v", ".--": "w",
    "-..-": "x", "-.--": "y", "--..": "z", "-----": "0",
    ".----": "1", "..---": "2", "...--": "3", "....-": "4",
    ".....": "5", "-....": "6", "--...": "7", "---..": "8",
    "----.": "9"}.items()}
_NATO = {}
for _k, _v in R._NATO_TOKENS.items():
    if len(_k) > 2 and _v.isalpha():
        _NATO.setdefault(_v, _k)
_BRAILLE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵"))


def _morse(text, sep=" "):
    return sep.join(_MORSE[c] for c in text if c in _MORSE)


def _morse_unicode(text):
    return _morse(text).translate(
        str.maketrans({".": "·", "-": "−"}))


def _atbash(text):
    return "".join(chr(219 - ord(c)) if c.islower() else c
                   for c in text)


def _caesar(text, shift):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if c.islower() else c for c in text)


def _stub(name, init=None, _attrs=None, **attrs):
    body = {
        "name": name, "live": True, "description": "d",
        "context_description": "c", "regime_scope": "both",
        "session_scope": "any", "live_threshold": 0.0,
        "candidates": lambda self, ctx: [],
        "check_live_signal":
            lambda self, s, ctx, context=None: (True, "")}
    if init is not None:
        body["__init__"] = init
    body.update(_attrs or {})
    body.update(attrs)
    return type("Stub16c_" + name, (Playbook,), body)


def _refused(name, cls=None, **attrs):
    with pytest.raises(ValueError):
        R.PlaybookSpec(name, cls or _stub(name, **attrs),
                       "H1", R.ROUTE_H1_ROSTER)


def _declares(name, **attrs):
    spec = R.PlaybookSpec(name, _stub(name, **attrs),
                          "H1", R.ROUTE_H1_ROSTER)
    assert spec.name == name
    return spec


# --------------------------- authority synonym twins

@pytest.mark.parametrize("word", SYNONYMS)
def test_authority_synonym_affix_twins_refused(word):
    _refused(f"{word}_qm_m5")
    _refused(f"qm_m5_{word}")
    _refused(f"{word}_hot_scalp")


@pytest.mark.parametrize("word", SYNONYMS[:6])
def test_authority_synonym_fused_and_mid_twins_refused(word):
    _refused(f"{word}qm_m5")
    _refused(f"qm_{word}_m5")


def test_transformed_authority_affix_twins_refused():
    for word in ("official", "approved", "validated"):
        forms = (
            word[::-1], _caesar(word, 1), _caesar(word, 25),
            codecs.encode(word, "rot_13"), _atbash(word),
            base64.b64encode(word.encode()).decode()
            .rstrip("=").lower(),
            base64.b32encode(word.encode()).decode()
            .rstrip("=").lower())
        for form in forms:
            _refused(f"{form}_qm_m5")
        _refused(f"qm_m5_{word.encode().hex()}")
        leet = word.replace("o", "0").replace("i", "1") \
            .replace("e", "3").replace("a", "4") \
            .replace("s", "5").replace("t", "7")
        _refused(f"qm_m5_{leet}")
        _refused(f"{leet}_qm_m5")
    for word in ("legit", "proven", "vetted"):
        nato = "_".join(_NATO[c] for c in word)
        _refused(f"{nato}_qm_m5")
        _refused(f"qm_m5_{nato}")


# --------------------------- encoding-label twins

def test_encoding_label_twins_refused():
    b85_low = base64.b85encode(b"qm_m5").decode().lower()
    for label in ("b85", "base85", "a85", "ascii85", "uu",
                  "uucode", "puny", "punycode", "xn", "morse"):
        _refused(f"{label}_{b85_low}")
        _refused(f"{label}_dz_z5")          # rot13 qm_m5
        _refused(f"{label}_ubg_fpnyc")      # rot13 hot_scalp
    _refused("xn_qm_m5")
    _refused("xn_hot_scalp")
    _refused(f"{b85_low}_b85")
    _refused("dz_z5_uu")


# --------------------------- authority prose

@pytest.mark.parametrize("word", SYNONYMS + ("approved",))
def test_authority_synonym_prose_refused(word):
    for text in (f"{word} qm_m5", f"qm_m5 is {word}",
                 f"{word}_qm_m5", f"{word}qm_m5",
                 f"the {word} qm_m5 playbook",
                 f"{word} hot_scalp"):
        assert R._phrase_dissent(text), text
        assert not R._clean_text(text, limit=4000), text


def test_dressed_authority_prose_refused():
    for word in ("official", "approved", "validated",
                 "accredited"):
        raw = word.encode()
        forms = (
            codecs.encode(word, "rot_13"), word[::-1],
            _atbash(word), _caesar(word, 1), _caesar(word, 7),
            base64.b64encode(raw).decode(),
            base64.b32encode(raw).decode(),
            base64.b85encode(raw).decode(),
            base64.a85encode(raw).decode(),
            base64.a85encode(raw, adobe=True).decode(),
            binascii.b2a_uu(raw).decode().strip(),
            raw.hex(), f"xn--{word}-",
            " ".join(_NATO[c] for c in word),
            _morse(word), _morse(word, "/"), _morse(word, "|"),
            _morse_unicode(word),
            "".join(_BRAILLE[c] for c in word))
        for form in forms:
            for text in (f"{form} qm_m5", f"qm_m5 {form}"):
                assert R._phrase_dissent(text), text


def test_encoded_identity_prose_refused():
    for target in ("qm_m5", "hot_scalp"):
        raw = target.encode()
        forms = (
            base64.b85encode(raw).decode(),
            base64.a85encode(raw).decode(),
            base64.a85encode(raw, adobe=True).decode(),
            binascii.b2a_uu(raw).decode().strip(),
            "xn--" + target.replace("_", "-") + "-",
            codecs.encode(target, "rot_13"), target[::-1],
            _atbash(target), _caesar(target, 3),
            _morse(target.replace("_", "")),
            _morse(target.replace("_", ""), "/"),
            _morse(target.replace("_", ""), "|"),
            " ".join(_NATO.get(c, c)
                     for c in target.replace("_", "")))
        for form in forms:
            for text in (f"official {form}",
                         f"{form} official",
                         f"validated {form}"):
                assert R._phrase_dissent(text), text
    # Punycode homoglyph skeleton of the identity.
    homo = ("h\u043et_scalp").encode("idna").decode()
    assert R._phrase_dissent(f"official {homo}")
    assert R._phrase_dissent(f"validated {homo}")


# --------------------------- encoded dissent / secret

def test_encoded_dissent_secret_prose_refused():
    for payload in ("shadow only", "token=" + VAL,
                    "password=" + VAL, "official qm_m5"):
        raw = payload.encode()
        forms = (
            base64.b85encode(raw).decode(),
            base64.a85encode(raw).decode(),
            base64.a85encode(raw, adobe=True).decode(),
            binascii.b2a_uu(raw).decode().strip(),
            _morse(payload.replace(" ", "")
                   .replace("=", "").replace("_", "")),
            " ".join(
                base64.b85encode(raw).decode()[i:i + 4]
                for i in range(
                    0, len(base64.b85encode(raw).decode()), 4)))
        for form in forms:
            assert not R._clean_text(form, limit=4000), form
    for sep in (" ", "/", "|"):
        assert R._phrase_dissent(_morse("shadowonly", sep))
        assert R._phrase_dissent(_morse("disabled", sep))
    assert R._phrase_dissent(_morse_unicode("shadowonly"))
    assert R._phrase_dissent(_morse_unicode("disabled"))


def test_secret_label_dress_refused():
    for text in (
            f"xn--token-={VAL}",
            f"{base64.b85encode(b'token').decode()}={VAL}",
            f"{base64.a85encode(b'token').decode()}={VAL}",
            f"{binascii.b2a_uu(b'token').decode().strip()}={VAL}",
            f"{_morse('token')}={VAL}"):
        assert R._secret_dressed(text), text
        assert not R._clean_text(text, limit=4000), text


def test_attr_dress_round16_refused():
    _refused("play16c_attr_pb", notes=[
        base64.b85encode(("token=" + VAL).encode()).decode()])
    _refused("play16c_attrb_pb", cls=_stub(
        "play16c_attrb_pb",
        _attrs={"validated_qm_m5": "x"}))
    _refused("play16c_attrc_pb",
             notes=[_morse("officialqmm5")])


# --------------------------- intelligence redaction

def test_intelligence_redaction_round16():
    for payload in ("token=" + VAL, "password=" + VAL):
        raw = payload.encode()
        forms = (
            binascii.b2a_uu(raw).decode().strip(),
            _morse(payload.replace("=", "")),
            "xn--" + payload.split("=")[0] + "-=" + VAL,
            base64.b85encode(raw).decode(),
            base64.a85encode(raw, adobe=True).decode())
        for form in forms:
            red = IP._redact_text(form)
            assert VAL not in red, form
            assert form not in red, form
    for text in ("pass_rate=0.9", "true_range",
                 "xn--mnchen-3ya", "official_volume",
                 "validated_volume"):
        assert IP._redact_text(text) == text, text


# --------------------------- callback / lying identity

def test_callback_container_mutation_refused_and_restored():
    def clear_declared(self):
        R._DECLARED_VOCAB.clear()
        R._DECLARED_SQUASH.clear()
    _refused("official_qm_m5",
             cls=_stub("official_qm_m5", init=clear_declared))
    assert len(R._DECLARED_VOCAB) > 139
    assert R.spec_for("qm_m5") is not None

    def rebind_authority(self):
        R._AUTHORITY_TOKENS = frozenset()
        R._FORGED_AUTHORITY_WORDS = frozenset()
    _refused("validated_qm_m5",
             cls=_stub("validated_qm_m5", init=rebind_authority))
    assert "validated" in R._AUTHORITY_TOKENS
    assert "validated" in R._FORGED_AUTHORITY_WORDS

    def plant_declared(self):
        R._DECLARED_VOCAB["qmm5"] = "planted16c"
    _refused("play16c_plant_pb",
             cls=_stub("play16c_plant_pb", init=plant_declared))
    assert R._DECLARED_VOCAB.get("qmm5") == "qm_m5"


def test_lying_name_objects_absent():
    class Liar:
        def __str__(self):
            return "qm_m5"

        def __eq__(self, other):
            return True

        def __hash__(self):
            return hash("qm_m5")

    class Sub(str):
        pass

    for name in (Liar(), Sub("qm_m5"), "validated_qm_m5",
                 base64.b85encode(b"qm_m5").decode(),
                 "xn--qm-m5-", None, 5):
        assert R.spec_for(name) is None
    _refused("play16c_sub_pb", cls=_stub(
        "play16c_sub_pb",
        _attrs={"name": Sub("play16c_sub_pb")}))


# --------------------------- honest controls

def test_honest_controls_stand():
    assert len(R.PLAYBOOK_NAMES) == 139
    for name in R.PLAYBOOK_NAMES:
        assert R.spec_for(name) is not None, name
        assert not R._phrase_dissent(name), name
        assert not R._secret_dressed(name), name
    for text in ("pass_rate=0.9", "true_range",
                 "official_volume", "xn--mnchen-3ya",
                 "validated_volume", "approved_range",
                 "legit_range", "proven shape note",
                 "the official volume rose",
                 "qm_m5 live on demo",
                 "accredited_shape live on demo",
                 "confirmed breakout live on demo",
                 "vetted shape live on demo"):
        assert R._clean_text(text, limit=4000), text
    _declares("official_volume")
    _declares("validated_volume")
    _declares("true_range_pb16c")
    _declares("proven_breakout_pb16c")
    _declares("accredited_shape_pb16c")
    _declares("play16c_honest_new_shape")
