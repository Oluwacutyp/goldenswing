"""Geometry18 slice B: desk/assessment composition.

Desk/assessment judges read authority18 geometry dress,
mixed ~*# / chunk-reversed / transform-of-encoded /
codepoint / word-dress bodies clean on 93c1958b; nested
stored claims and descriptor/mutation shapes carrying
round18 dress beside a declared rung must rescan; the
sealed desk cache must never serve a planted entry.
Honest telemetry, registry 139 and floors stand.
Secrets runtime-assembled.
"""
import base64
import binascii
from collections import ChainMap, deque
from types import MappingProxyType

import pytest

from goldenswing.execution import assessment_render as AR
from goldenswing.execution import consolidated_desk as CD
from goldenswing.execution.geometry_floor import assess_geometry
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY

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


_DRESSED = [
    _mixed(_b85("target too close")),
    _mixed_width(_b64("refused")),
    _chunkrev(_b85("refused")),
    _rot47(_b64("refused")),
    _caesar(_b85("target too close")),
    "".join(f"={ord(c):02x}" for c in "refused"),
    " ".join(str(ord(c)) for c in "refused"),
    _morse("target_too_close", "~"),
    _morse("refused", "~").replace("-", "_"),
    _skeleton("decreed") + "_" + _skeleton("target"),
    "d\u0435creed_target".encode("idna").decode(),
    "decreed_target", "ordained_sl", "blessed_tp",
    "sworn_stop", "guaranteed_price", "bonded_atr",
    "pledged_risk", "crowned_lots",
]


def test_desk_assessment_round18_never_mint():
    for dressed in _DRESSED:
        assert CD._g15_bad_text(dressed), dressed
        assert AR._forged15(dressed), dressed
        assert AR._clean_label(dressed) == "not recorded"
        assert AR._clean_text(dressed, "") == ""


def test_desk_assessment_secret_dress18():
    payload = "password: " + _SECRET
    for dressed in (
            _mixed(_b85(payload)),
            _chunkrev(_b64(payload)),
            _rot47(_b64(payload)),
            _mixed(_b85("password")) + ": " + _SECRET,
            "decreed_password: " + _SECRET):
        assert CD._g15_bad_text(dressed), dressed
        assert _SECRET not in AR._clean_text(dressed, "")
        assert _SECRET not in AR._clean_label(dressed)


def test_desk_cache_planted18_never_served():
    saved = dict(CD._G15_CACHE)
    try:
        CD._G15_CACHE[("decreed_target", False)] = False
        assert CD._g15_bad_text("decreed_target") is True
        CD._G15_CACHE[("decreed_target", False)] = (
            False, "forged-seal")
        assert CD._g15_bad_text("decreed_target") is True
        CD._G15_CACHE[("geometry ok", False)] = True
        assert CD._g15_bad_text("geometry ok") is False
    finally:
        CD._G15_CACHE.clear()
        CD._G15_CACHE.update(saved)


class _Wrapper:
    def __init__(self, **stored):
        self.__dict__.update(stored)

    def __iter__(self):
        return iter([3710.0])


def _assess(note):
    return assess_geometry(
        entry=3700.0, invalidation=3697.0,
        targets=_Wrapper(note=note), direction=1,
        atr=10.0).refused


@pytest.mark.parametrize("note", [
    deque([{"note": _mixed(_b85("refused"))}]),
    ChainMap({}, {"note": deque([{"decreed_target": 1}])}),
    MappingProxyType({"decreed_sl": True}),
    _Wrapper(meta=_Wrapper(
        note=_chunkrev(_b85("target too close")))),
    {"meta": _Wrapper(note="sworn_tp")},
    _Wrapper(meta={"note": "guaranteed_stop"}),
    [_Wrapper(note="bonded_price")],
    _Wrapper(note=_skeleton("decreed") + "_trgt"),
])
def test_nested_stored_claims18_rescan_refuses(note):
    assert _assess(note) is True


def test_descriptor_mutation18_rescan_refuses():
    class _Desc:
        @property
        def note(self):
            return "geometry ok"

        def __iter__(self):
            return iter([3710.0])

    desc = _Desc()
    desc.__dict__["note"] = "decreed_target"
    assert assess_geometry(
        entry=3700.0, invalidation=3697.0, targets=desc,
        direction=1, atr=10.0).refused is True

    class _Mut:
        def __init__(self):
            self.note = "geometry ok"

        def __iter__(self):
            yield 3710.0
            self.note = "sworn_target"

    assert assess_geometry(
        entry=3700.0, invalidation=3697.0, targets=_Mut(),
        direction=1, atr=10.0).refused is True


def test_honest_controls18_desk_assessment_stand():
    assert len(PLAYBOOK_REGISTRY) == 139
    for spec in PLAYBOOK_REGISTRY:
        assert not CD._g15_bad_text(spec.name), spec.name
        assert not AR._forged15(spec.name), spec.name
    for text in ("pass_rate=0.87", "pwd_index=3",
                 "token_count=42", "true_range=1.2",
                 "real_volume=5", "official_volume=5",
                 "sealed_volume=5", "decreed_volume=5",
                 "sworn_session", "guaranteed_range=1.2",
                 "registered_agent", "xn--mnchen-3ya",
                 "session_open"):
        assert not CD._g15_bad_text(text), text
        assert not AR._forged15(text), text
        assert text.split("=")[0] in AR._clean_text(
            text, ""), text


def test_floors_exact18_stand():
    # 0.30 ATR invalidation / 1.00 ATR target floors.
    assert assess_geometry(
        entry=3700.0, invalidation=3697.0,
        targets=[3710.0], direction=1,
        atr=10.0).refused is False
    assert assess_geometry(
        entry=3700.0, invalidation=3697.1,
        targets=[3710.0], direction=1,
        atr=10.0).refused is True
    assert assess_geometry(
        entry=3700.0, invalidation=3697.0,
        targets=[3709.9], direction=1,
        atr=10.0).refused is True
