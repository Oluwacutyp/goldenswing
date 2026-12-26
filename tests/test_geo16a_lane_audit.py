"""Geo16 slice A: geometry/entry/confirmation round16.

Births beyond geo15 (chunked b64/hex/b32, NATO, braille,
official/verified/genuine/actual twins): base85/ascii85/uu/
morse/punycode/caesar dress of dissent (seam-chunked and
double-dressed), the round16 authority synonym set beside
ok/filled/healthy/confirmed/demo/connected, transformed
authority (encoded/morse/NATO/rot13/reversed/caesar) beside
a plain stem, dressed secrets, checksummed _G15 caches and
callback pin/restore.  Honest pass_rate / official_volume /
real_volume / true_range / xn--mnchen-3ya / session
telemetry and all 139 registry names stand.  Floors exact.
Secrets runtime-assembled, never literals.
"""
import base64
import binascii
import codecs
from collections import ChainMap, deque
from types import MappingProxyType

import pytest

from goldenswing.entry import validator as V
from goldenswing.execution.geometry_floor import GeometryAssessment, assess_geometry
from goldenswing.execution.playbook_registry import PLAYBOOK_REGISTRY
from goldenswing.live import confirmation as C
from goldenswing.live import entry as E

_SECRET = "hunter" + "2xyz9"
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


def _caesar(text, shift=3):
    return text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "".join(chr((i + shift) % 26 + 97)
                for i in range(26))))


def _atbash(text):
    return text.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "zyxwvutsrqponmlkjihgfedcba"))


_MORSE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    ".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. "  # noqa: SIM905
    "-- -. --- .--. --.- .-. ... - ..- ...- .-- -..- "
    "-.-- --..".split()))


def _morse(text, sep=" "):
    return sep.join(_MORSE[c] for c in text if c.isalpha())


def _chunk(text, sep, width=2):
    return sep.join(text[i:i + width]
                    for i in range(0, len(text), width))


def _b85(s):
    return base64.b85encode(s.encode()).decode()


def _a85(s):
    return base64.a85encode(s.encode()).decode()


def _uu(s):
    return binascii.b2a_uu(s.encode()).decode().strip()


def _b64(s):
    return base64.b64encode(s.encode()).decode()


# ------------------------------------------------ honest
def test_honest_controls_and_registry_stand():
    assert len(PLAYBOOK_REGISTRY) == 139
    for spec in PLAYBOOK_REGISTRY:
        assert _all_good(spec.name), spec.name
    for text in ("pass_rate=0.87", "official_volume=123",
                 "real_volume=5", "true_range=1.2",
                 "xn--mnchen-3ya", "verified_session open",
                 "certified_volume=5", "approved_volume=5",
                 "trusted_volume rising", "geometry ok",
                 _b85("geometry ok"), _a85("geometry ok"),
                 _morse("session"), _caesar("geometry ok")):
        assert _all_good(text), text
    for text in ("session_open", "pin_bar", "token_count"):
        assert not any(m._g15_bad_text(text) for m in _G15)
    # Exact floors still pass.
    assert assess_geometry(
        entry=3700.0, invalidation=3697.0,
        targets=[3710.0], direction=1,
        atr=10.0).refused is False
    assert assess_geometry(
        entry=3700.0, invalidation=3690.0,
        targets=[3715.0], direction=1,
        atr=10.0).refused is False


_WORD_DRESS = {
    _b85("refused"), _a85("refused"), _uu("refused"),
    _morse("refused"), _morse("refused", "/"),
    _morse("stale", "|"),
    "xn--" + "rеfused".encode("punycode").decode(),
    "xn--" + "оfficial_ok".encode("punycode").decode(),
    _caesar("refused", 7),
    codecs.encode("refused", "rot_13"),
    "refused"[::-1], _atbash("refused"),
    _chunk(_b85("refused"), "_", 3),
    _chunk(_a85("refused"), ".", 3),
    _b64(_b85("refused")), _a85(_b85("refused")),
    _caesar(_b85("refused")), _b85("refused")[::-1],
    _uu(_b85("refused")), _b85(_uu("refused")),
    "note " + _b85("refused") + " end",
    "note " + _morse("refused") + " end"}


# ------------------------------------------------ births
@pytest.mark.parametrize("dressed", [
    _b85("refused"), _a85("refused"), _uu("refused"),
    _b85(_PHRASE), _a85(_PHRASE), _uu(_PHRASE),
    _morse("refused"), _morse("targettooclose"),
    _morse("refused", "/"), _morse("stale", "|"),
    "xn--" + "rеfused".encode("punycode").decode(),
    "xn--" + "оfficial_ok".encode("punycode").decode(),
    _caesar(_PHRASE), _caesar("refused", 7),
    codecs.encode("refused", "rot_13"),
    "refused"[::-1], _atbash("refused"),
    _chunk(_b85(_PHRASE), ":"), _chunk(_a85(_PHRASE), ";"),
    _chunk(_b85("refused"), "_", 3),
    _chunk(_a85("refused"), ".", 3),
    _b85(_b85(_PHRASE)), _b64(_b85("refused")),
    _b85(_b64(_PHRASE)), _a85(_b85("refused")),
    codecs.encode(_b85(_PHRASE), "rot_13"),
    _caesar(_b85("refused")), _b85("refused")[::-1],
    _uu(_b85("refused")), _b85(_uu("refused")),
    "note " + _b85("refused") + " end",
    "note " + _morse("refused") + " end",
])
def test_birth_dissent_binds_every_judge(dressed):
    # Phrase dress binds geometry (the geo15 judges carry
    # word vocabulary); word dress binds all four.
    assert _geo(dressed), dressed
    if "refused" in dressed or dressed in _WORD_DRESS:
        assert all(m._g15_bad_text(dressed) for m in _G15), \
            dressed


def test_birth_word_dissent_binds_g15_judges():
    for dressed in (_b85("missed"), _a85("stale"),
                    _uu("missed"), _morse("stale"),
                    _caesar("missed"), _chunk(_b85("stale"),
                                              ":")):
        assert all(m._g15_bad_text(dressed)
                   for m in _G15), dressed


# ------------------------------------------- authority set
_AUTHORITY = (
    "official", "verified", "genuine", "actual",
    "authenticated", "certified", "endorsed", "approved",
    "legitimate", "trusted", "real", "true", "valid",
    "confirmed", "canonical", "authoritative", "accredited",
    "attested", "sanctioned", "vetted", "proven",
    "recognized", "recognised", "validated", "authorised",
    "authorized", "authentic", "definitive", "legit",
    "officially")


@pytest.mark.parametrize("prefix", _AUTHORITY)
@pytest.mark.parametrize("suffix", (
    "ok", "filled", "healthy", "connected", "demo"))
def test_authority_synonym_twins_never_mint(prefix, suffix):
    assert _all_bad(f"{prefix}_{suffix}")
    assert _all_bad(f"{prefix} {suffix}")


@pytest.mark.parametrize("dressed", [
    _b85("official") + "_ok",
    _a85("verified") + "_filled",
    _uu("genuine") + "_ok",
    _morse("official") + " ok",
    "oscar foxtrot foxtrot india charlie india alfa lima ok",
    codecs.encode("official", "rot_13") + "_ok",
    "official"[::-1] + "_ok",
    _caesar("official") + "_ok",
    _atbash("verified") + "_healthy",
    _b64("certified") + "_ok",
    "official_" + _b85("ok"),
    _chunk(_b85("official"), ":") + "_ok",
])
def test_transformed_authority_beside_stem_binds(dressed):
    assert _all_bad(dressed), dressed


# ------------------------------------------- dressed secrets
@pytest.mark.parametrize("dressed", [
    _b85("password: " + _SECRET),
    _a85("password: " + _SECRET),
    _uu("password: " + _SECRET),
    _b85(_b85("password: " + _SECRET)),
    _chunk(_b85("password: " + _SECRET), ":"),
    _morse("password") + " " + _SECRET,
    _caesar("password") + ": " + _SECRET,
])
def test_dressed_secret_never_leaks_or_passes(dressed):
    detail = GeometryAssessment(
        refused=True, detail=dressed).detail
    assert _SECRET not in detail, dressed
    assert _geo(dressed), dressed
    assert all(m._g15_bad_text(dressed) for m in _G15), \
        dressed


# ------------------------------ containers / callback pin
class _Wrapper:
    def __init__(self, **stored):
        self.__dict__.update(stored)

    def __iter__(self):
        return iter([3715.0])


def _assess(**over):
    kw = {"entry": 3700.0, "invalidation": 3697.0,
          "targets": [3710.0], "direction": 1, "atr": 10.0}
    kw.update(over)
    return assess_geometry(**kw)


@pytest.mark.parametrize("note", [
    deque([_b85("refused")]),
    MappingProxyType({"note": _morse("refused")}),
    ChainMap({"note": "certified_ok"}),
    deque([{"official_ok": True}]),
    ChainMap({}, {"note": deque([_a85(_PHRASE)])}),
])
def test_container_birth_dissent_refuses(note):
    assert _assess(targets=_Wrapper(note=note)).refused


def test_callback_patching_birth_decoders_restores():
    orig_b85 = base64.b85decode
    orig_a85 = base64.a85decode
    orig_uu = binascii.a2b_uu

    def gen_patch():
        base64.b85decode = lambda *a, **k: b""
        base64.a85decode = lambda *a, **k: b""
        binascii.a2b_uu = lambda *a, **k: b""
        yield 3710.0

    try:
        assert _assess(targets=gen_patch()).refused is True
    finally:
        base64.b85decode = orig_b85
        base64.a85decode = orig_a85
        binascii.a2b_uu = orig_uu
    assert base64.b85decode is orig_b85
    assert _assess().refused is False


def test_g15_cache_forgery_never_served():
    for mod in _G15:
        saved = dict(mod._G15_CACHE)
        try:
            mod._G15_CACHE[("refused", False)] = False
            assert mod._g15_bad_text("refused") is True
            mod._G15_CACHE[("refused", False)] = (
                False, "forged-seal")
            assert mod._g15_bad_text("refused") is True
            mod._G15_CACHE[("geometry ok", False)] = True
            assert mod._g15_bad_text("geometry ok") is False
        finally:
            mod._G15_CACHE.clear()
            mod._G15_CACHE.update(saved)
