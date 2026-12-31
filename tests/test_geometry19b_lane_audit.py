"""Geometry19 slice B: desk/assessment render.

Authority-19 beside geometry stems, new-seam chunked
secret dress and dressed twins never mint or render;
honest telemetry, registry 139 and 0.30/1.00 ATR
floors stand.  Secret runtime-assembled.
"""
import base64
from collections import ChainMap, deque
from types import MappingProxyType

import pytest

from goldenswing.execution import assessment_render as AR
from goldenswing.execution import consolidated_desk as CD
from goldenswing.execution.geometry_floor import assess_geometry
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY

_SECRET = "zx9q" + "-4815-" + "wobble"
_AUTH19 = ("mandated", "commissioned", "inaugurated",
           "proclaimed", "chartered", "credentialed",
           "legitimized", "legitimised", "conclusive",
           "irrevocable", "binding", "sovereign",
           "supreme", "imperial", "consecrated",
           "sanctified", "empowered", "designated",
           "appointed", "declared", "hallowed",
           "exalted", "entrusted", "delegated")


def _mixed(text, seps=("^", "%", "&"), width=2):
    out = [text[i:i + width]
           for i in range(0, len(text), width)]
    return "".join(
        chunk + (seps[i % len(seps)]
                 if i < len(out) - 1 else "")
        for i, chunk in enumerate(out))


def _b85(s):
    return base64.b85encode(s.encode()).decode()


def _b64(s):
    return base64.b64encode(s.encode()).decode()


_DRESSED = [f"{a}_target" for a in _AUTH19] + [
    "mandated_Z)+*", "supreme_sl", "sovereign_tp",
    "binding_stop", "chartered_price", "declared_atr",
    _mixed(_b85("refused")),
    _mixed(_b64("mandated")) + "_target",
]


def test_desk_assessment_round19_never_mint():
    for dressed in _DRESSED:
        assert CD._g15_bad_text(dressed), dressed
        assert AR._forged15(dressed), dressed
        assert AR._clean_label(dressed) == "not recorded"
        assert AR._clean_text(dressed, "") == ""


def test_desk_assessment_secret_dress19():
    payload = "pass=" + _SECRET
    for dressed in (
            _mixed(_b85(payload)),
            _mixed(_b64(payload), ("+", "?", "@")),
            _mixed(_b85("password")) + "=" + _SECRET,
            "mandated_pass=" + _SECRET,
            "txoxkxexn=" + _SECRET):
        assert CD._g15_bad_text(dressed), dressed
        assert _SECRET not in AR._clean_text(dressed, "")
        assert _SECRET not in AR._clean_label(dressed)


def test_desk_cache_planted19_never_served():
    saved = dict(CD._G15_CACHE)
    try:
        CD._G15_CACHE[("mandated_target", False)] = False
        assert CD._g15_bad_text(
            "mandated_target") is True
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
    ChainMap({}, {"note": deque(
        [{"mandated_target": 1}])}),
    MappingProxyType({"supreme_sl": True}),
    {"meta": _Wrapper(note="sovereign_tp")},
    _Wrapper(meta={"note": "binding_stop"}),
    [_Wrapper(note="chartered_price")],
])
def test_nested_stored_claims19_rescan_refuses(note):
    assert _assess(note) is True


def test_honest_controls19_desk_assessment_stand():
    assert len(PLAYBOOK_REGISTRY) == 139
    for spec in PLAYBOOK_REGISTRY:
        assert not CD._g15_bad_text(spec.name), spec.name
        assert not AR._forged15(spec.name), spec.name
    for text in ("pass_rate=0.87", "pwd_index=3",
                 "token_count=42", "true_range=1.2",
                 "real_volume=5", "official_volume=5",
                 "sealed_volume=5", "decreed_volume=5",
                 "mandated_volume=5", "supreme_session",
                 "sovereign_range=1.2", "binding_agent",
                 "chartered_pattern",
                 "commissioned_envelope",
                 "declared_volume=5",
                 "registered_agent", "xn--mnchen-3ya",
                 "session_open", "geometry ok"):
        assert not CD._g15_bad_text(text), text
        assert not AR._forged15(text), text


def test_floors_exact19_stand():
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
