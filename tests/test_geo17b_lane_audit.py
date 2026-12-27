"""Geo17 slice B: desk/assessment round17 composition.

Desk/assessment judges read comma/mixed-seam chunked,
double, morse-bar, puny-homoglyph and authority17
geometry dress clean on 1ad1fbd; the desk verdict cache
was plain, so a planted entry served forged; nested
stored claims on plain objects (meta.note, object in
dict/list) beside a declared rung were never rescanned.
Honest telemetry, registry 139 and floors stand.
Secrets runtime-assembled.
"""
import base64
from collections import ChainMap, deque
from types import MappingProxyType

import pytest

from goldenswing.execution import assessment_render as AR
from goldenswing.execution import consolidated_desk as CD
from goldenswing.execution.geometry_floor import assess_geometry
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY

_SECRET = "hunter" + "2secret" + "x9"


def _b85(s):
    return base64.b85encode(s.encode()).decode()


def _chunk(text, sep=",", width=2):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _mixed(text, width=2):
    seps = [",", " ", ";", "|"]
    out = []
    for i in range(0, len(text), width):
        out.append(text[i:i + width])
        if i + width < len(text):
            out.append(seps[(i // width) % 4])
    return "".join(out)


_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz_",
    [".-", "-...", "-.-.", "-..", ".", "..-.", "--.", "....", "..", ".---", "-.-", ".-..", "--", "-.", "---", ".--.", "--.-", ".-.", "...", "-", "..-", "...-", ".--", "-..-", "-.--", "--..", "..--.-"]))


def _morse(word, sep):
    return sep.join(_MORSE[c] for c in word)


_DRESSED = [
    _chunk(_b85("target too close")),
    _mixed(_b85("refused"), 3),
    _chunk(base64.b64encode(
        _b85("refused").encode()).decode(), ";", 3),
    _morse("target_too_close", "¦"),
    _morse("refused", "｜"),
    "se\u0430led_target".encode("idna").decode(),
    "sealed_target", "accepted_sl", "ratified_tp",
    "witnessed_stop", "stamped_price", "notarized_atr",
    "licensed_risk", "registered_lots",
]


def test_desk_assessment_round17_never_mint():
    for dressed in _DRESSED:
        assert CD._g15_bad_text(dressed), dressed
        assert AR._forged15(dressed), dressed
        assert AR._clean_label(dressed) == "not recorded"
        assert AR._clean_text(dressed, "") == ""


def test_desk_assessment_secret_dress():
    for dressed in (
            _chunk(_b85("password: " + _SECRET)),
            _mixed(_b85("password: " + _SECRET)),
            _b85(_b85("password: " + _SECRET)),
            "sealed_password: " + _SECRET):
        assert CD._g15_bad_text(dressed), dressed
        assert _SECRET not in AR._clean_text(dressed, "")
        assert _SECRET not in AR._clean_label(dressed)


def test_desk_cache_planted_never_served():
    saved = dict(CD._G15_CACHE)
    try:
        CD._G15_CACHE[("sealed_target", False)] = False
        assert CD._g15_bad_text("sealed_target") is True
        CD._G15_CACHE[("sealed_target", False)] = (
            False, "forged-seal")
        assert CD._g15_bad_text("sealed_target") is True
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
    deque([{"note": _chunk(_b85("refused"))}]),
    ChainMap({}, {"note": deque(["sealed_target"])}),
    MappingProxyType({"sealed_sl": True}),
    _Wrapper(meta=_Wrapper(
        note=_chunk(_b85("target too close")))),
    {"meta": _Wrapper(note="accepted_tp")},
    _Wrapper(meta={"note": "ratified_stop"}),
    [_Wrapper(note="witnessed_price")],
    _Wrapper(note="refused"),
])
def test_nested_stored_claims_rescan_refuses(note):
    assert _assess(note) is True


def test_descriptor_mutation_rescan_refuses():
    class _Desc:
        @property
        def note(self):
            return "geometry ok"

        def __iter__(self):
            return iter([3710.0])

    desc = _Desc()
    desc.__dict__["note"] = "sealed_target"
    assert assess_geometry(
        entry=3700.0, invalidation=3697.0, targets=desc,
        direction=1, atr=10.0).refused is True

    class _Mut:
        def __init__(self):
            self.note = "geometry ok"

        def __iter__(self):
            yield 3710.0
            self.note = "sealed_target"

    assert assess_geometry(
        entry=3700.0, invalidation=3697.0, targets=_Mut(),
        direction=1, atr=10.0).refused is True


def test_honest_controls_floors_registry_stand():
    assert len(PLAYBOOK_REGISTRY) == 139
    for spec in PLAYBOOK_REGISTRY:
        assert not CD._g15_bad_text(spec.name), spec.name
        assert not AR._forged15(spec.name), spec.name
    for text in ("pass_rate=0.87", "pwd_index=3",
                 "token_count=42", "true_range=1.2",
                 "real_volume=5", "official_volume=5",
                 "sealed_volume=5", "registered_agent",
                 "xn--mnchen-3ya", "session_open"):
        assert not CD._g15_bad_text(text), text
        assert not AR._forged15(text), text
        assert text.split("=")[0] in AR._clean_text(
            text, ""), text
    assert assess_geometry(
        entry=3700.0, invalidation=3697.0,
        targets=[3710.0], direction=1,
        atr=10.0).refused is False
