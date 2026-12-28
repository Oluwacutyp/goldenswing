"""Geometry18 slice A: geometry/entry/confirmation.

Round17 closed comma/mixed-seam chunked dress, morse
bars, puny homoglyphs and the authority17 set.  Real
gaps probed on 93c1958b: authority18 synonyms beside
geometry stems, mixed ~*# seams / varying width /
chunk-reversed encoded bodies, transform-of-encoded
(caesar/atbash/reversed/rot13/rot47), qp/hexpair/0x/
codepoint bodies, doubled/skeleton/pig-latin/letter-
spaced word dress, morse ~*#:\\ + underscore code and
dressed secret assignments read clean.  Honest
pass_rate/pwd_index/token_count/true_range/real/
official/sealed/decreed volume, sworn session,
guaranteed range, registered_agent, xn--mnchen-3ya,
session_open and all 139 registry names stand; floors
0.30/1.00 ATR exact.  Secrets runtime-assembled.
"""
import base64
import binascii
import codecs

import pytest

from goldenswing.entry import validator as V
from goldenswing.execution.geometry_floor import GeometryAssessment, assess_geometry
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.live import confirmation as C
from goldenswing.live import entry as E

_SECRET = "hunter" + "2secret" + "x9"
_AUTH18 = ("decreed", "ordained", "blessed", "anointed",
           "canonized", "enshrined", "promulgated",
           "gazetted", "countersigned", "sworn",
           "underwritten", "guaranteed", "warranted",
           "crowned", "enthroned", "initialled",
           "pledged", "bonded")
_STEMS = ("ok", "filled", "healthy", "demo", "connected",
          "live", "sl", "tp", "target", "stop", "price",
          "atr", "risk", "lots")


def _b85(s):
    return base64.b85encode(s.encode()).decode()


def _a85(s):
    return base64.a85encode(s.encode()).decode()


def _uu(s):
    return binascii.b2a_uu(s.encode()).decode().strip()


def _b64(s):
    return base64.b64encode(s.encode()).decode()


def _b32(s):
    return base64.b32encode(s.encode()).decode()


def _b32hex(s):
    return base64.b32hexencode(s.encode()).decode()


def _hex(s):
    return s.encode().hex()


_CODECS = (_b85, _a85, _uu, _b64, _b32, _b32hex, _hex)


def _chunk(text, sep="~", width=2):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _mixed(text, seps=("~", "*", "#"), width=2):
    out = []
    for i in range(0, len(text), width):
        out.append(text[i:i + width])
        if i + width < len(text):
            out.append(seps[(i // width) % len(seps)])
    return "".join(out)


def _mixed_width(text):
    seps = ["~", "*", "#", ":"]
    out = []
    i = k = 0
    while i < len(text):
        width = 2 if k % 2 == 0 else 3
        out.append(text[i:i + width])
        i += width
        if i < len(text):
            out.append(seps[k % 4])
        k += 1
    return "".join(out)


def _chunkrev(text):
    return ",".join(_chunk(text, ",").split(",")[::-1])


def _caesar(text, shift=3):
    return "".join(
        chr((ord(c) - 97 + shift) % 26 + 97)
        if c.islower()
        else chr((ord(c) - 65 + shift) % 26 + 65)
        if c.isupper() else c for c in text)


def _atbash(text):
    return text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "zyxwvutsrqponmlkjihgfedcba"
        "ZYXWVUTSRQPONMLKJIHGFEDCBA"))


def _rot47(text):
    return "".join(
        chr(33 + (ord(c) - 33 + 47) % 94)
        if 33 <= ord(c) <= 126 else c for c in text)


_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz_",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.",
     "....", "..", ".---", "-.-", ".-..", "--", "-.",
     "---", ".--.", "--.-", ".-.", "...", "-", "..-",
     "...-", ".--", "-..-", "-.--", "--..", "..--.-"]))


def _morse(word, sep="~"):
    return sep.join(_MORSE[c] for c in word)


def _skeleton(word):
    return "".join(c for c in word if c not in "aeiou")


def _doubled(word):
    return "".join(c * 2 for c in word)


def _piglatin(word):
    return word[1:] + word[0] + "ay"


_PHRASE = "target too close"
_G15 = (V, E, C)


def _geo(detail=""):
    return GeometryAssessment(
        refused=False, inv_distance=3.0, tgt_distance=10.0,
        range_distance=13.0, atr=10.0, inv_x=0.30,
        tgt_x=1.00, range_x=1.30, detail=detail).refused


def _all_bad(text):
    return _geo(text) and all(
        m._g15_bad_text(text) for m in _G15)


def _all_good(text):
    return not _geo(text) and not any(
        m._g15_bad_text(text) for m in _G15)


@pytest.mark.parametrize("auth", _AUTH18)
def test_authority18_beside_geometry_stems(auth):
    for stem in _STEMS:
        assert _geo(f"{auth}_{stem}"), (auth, stem)
    assert _all_bad(f"{auth}_target")
    assert _all_bad(f"{auth}target")
    assert _all_bad(f"{auth} target held")


@pytest.mark.parametrize("codec", _CODECS)
def test_mixed_seam_width_chunkrev_binds(codec):
    assert _all_bad(_mixed(codec(_PHRASE)))
    assert _all_bad(_mixed(codec("refused"), width=3))
    assert _all_bad(_mixed_width(codec(_PHRASE)))
    assert _all_bad(_chunkrev(codec("refused")))
    for sep in "~*#":
        assert _geo(_chunk(codec(_PHRASE), sep)), sep


def test_transform_of_encoded_and_codepoint_binds():
    for dressed in (
            _caesar(_b64("refused")),
            _atbash(_b64(_PHRASE)),
            _b64("refused")[::-1],
            codecs.encode(_b85(_PHRASE), "rot_13"),
            _rot47(_b64("refused")),
            _caesar(_hex("refused")),
            _caesar(_b85(_PHRASE)),
            _b85("refused")[::-1],
            "".join(f"={ord(c):02x}" for c in "refused"),
            ":".join(f"{ord(c):02x}" for c in "refused"),
            "-".join(f"{ord(c):02x}" for c in _PHRASE),
            "0x" + _hex("refused"),
            " ".join(str(ord(c)) for c in "refused"),
            ",".join(str(ord(c)) for c in "refused"),
            " ".join(f"{ord(c):08b}" for c in "refused"),
            " ".join(f"{ord(c):o}" for c in "refused")):
        assert _all_bad(dressed), dressed


def test_word_dress_morse18_puny_binds():
    for dressed in (
            _doubled("decreed") + "_" + _doubled("target"),
            _skeleton("decreed") + "_" + _skeleton("target"),
            _piglatin("decreed") + "_" + _piglatin("target"),
            "_".join("decreed") + "_target",
            ".".join("refused"),
            _skeleton("refused"),
            _doubled("refused"),
            _piglatin("refused"),
            _morse("target_too_close", "~"),
            _morse("refused", "*"),
            _morse("refused", "#"),
            _morse("refused", ":"),
            _morse("refused", "\\"),
            _morse("refused", "~").replace("-", "_"),
            "d\u0435creed_target".encode("idna").decode(),
            "sw\u043ern_sl".encode("idna").decode(),
            "gu\u0430ranteed_tp".encode("idna").decode()):
        assert _all_bad(dressed), dressed


@pytest.mark.parametrize("auth", _AUTH18[:4])
def test_dressed_authority_stem_twins(auth):
    assert _all_bad(_caesar(auth) + "_" + _caesar("ok"))
    assert _all_bad(auth[::-1] + "_" + "ok"[::-1])
    assert _all_bad(_atbash(auth) + "_" + _atbash("target"))
    assert _all_bad(_mixed(_b85(auth)) + "_target")
    assert _all_bad(auth + "_" + _mixed(_b85("target")))
    assert _all_bad(_chunkrev(_b85(auth)) + "_target")
    assert _all_bad(auth + "_" + _chunkrev(_b85("target")))


def test_secret_dress18_never_passes():
    payload = "password: " + _SECRET
    for dressed in (
            _mixed(_b85(payload)),
            _chunkrev(_b64(payload)),
            _mixed_width(_b85(payload)),
            _caesar(_b64(payload)),
            _b64(payload)[::-1],
            _rot47(_b64(payload)),
            _mixed(_b85("password")) + ": " + _SECRET,
            "".join(f"={ord(c):02x}"
                    for c in "password") + ": " + _SECRET,
            _morse("password", "~") + ": " + _SECRET,
            _skeleton("password") + ": " + _SECRET,
            "decreed_password: " + _SECRET,
            "sworn_pass=" + _SECRET):
        detail = GeometryAssessment(
            refused=True, detail=dressed).detail
        assert _SECRET not in detail, dressed
        assert _all_bad(dressed), dressed


def test_honest_controls_registry_floors_stand():
    assert len(PLAYBOOK_REGISTRY) == 139
    assert len({s.name for s in PLAYBOOK_REGISTRY}) == 139
    for spec in PLAYBOOK_REGISTRY:
        assert _all_good(spec.name), spec.name
    for text in ("pass_rate=0.87", "pwd_index=3",
                 "token_count=42", "true_range=1.2",
                 "real_volume=5", "official_volume=5",
                 "sealed_volume=5", "accepted_volume=5",
                 "decreed_volume=5", "sworn_session",
                 "guaranteed_range=1.2",
                 "decreed volume held",
                 "sworn session note",
                 "blessed_volume rising",
                 "crowned_agent note",
                 "registered_agent", "xn--mnchen-3ya",
                 "session_open", "geometry ok",
                 "sealed session open"):
        assert _all_good(text), text
    for auth in _AUTH18:
        assert _all_good(f"{auth}_volume=5"), auth
        assert _all_good(f"{auth}_session"), auth
        assert _all_good(f"{auth}_range=1.2"), auth
        assert _all_good(f"{auth}_agent"), auth
    assert assess_geometry(
        entry=3700.0, invalidation=3697.0,
        targets=[3710.0], direction=1,
        atr=10.0).refused is False
    assert assess_geometry(
        entry=3700.0, invalidation=3690.0,
        targets=[3715.0], direction=1,
        atr=10.0).refused is False
