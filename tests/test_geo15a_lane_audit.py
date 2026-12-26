"""Geo15 slice A: assess_geometry round15 audit.

Beyond round14 (double-encoded dress, folds, synonyms,
duplicate keys, wrapper stored dissent, callback machinery,
Decimal/Fraction hairs): chunked encoded dissent seamed by
_ . / : ; | inside base64/hex/base32/base32hex, NATO
alfa/whisky spelling (full NATO words for dissent phrases),
separated braille cells, forged-authority twins
official_/verified_/genuine_/actual_ +
connected/healthy/ok/filled/confirmed/demo (never mint a
pass; an agreeing forged twin beside a near target mints
nothing), container stored dissent in deque/mappingproxy/
ChainMap, callback/descriptor tamper restored, and bare
pass./pwd|/pass_rate=<secret> dress redacted while honest
pass_rate=0.87 / pwd_index=3 telemetry is preserved.
Exact hairs: invalidation >= 0.30x ATR, target >= 1.00x
ATR, first target exactly 1.50R passes and a below-1.50R
dissent in any dress refuses.  All 139 registry names and
honest exact-floor geometry survive.  Secrets are
runtime-assembled, never literals.
"""
import base64
from collections import ChainMap, deque
from decimal import Decimal
from fractions import Fraction
from types import MappingProxyType

import pytest

from goldenswing.execution import geometry_floor as gf
from goldenswing.execution.geometry_floor import (
    GeometryAssessment,
    assess_geometry,
    floor_verdict_block,
    floor_verdict_line,
)
from goldenswing.execution.playbook_registry import (
    PLAYBOOK_REGISTRY,
)

_HAIR = Fraction(1, 10 ** 18)
_PHRASE = "target too close"
_SECRET = "hunter" + "2xyz9"
_SEPS = ("_", ".", "/", ":", ";", "|")


def _geo_pass(detail=""):
    return GeometryAssessment(
        refused=False, inv_distance=3.0, tgt_distance=10.0,
        range_distance=13.0, atr=10.0, inv_x=0.30, tgt_x=1.00,
        range_x=1.30, detail=detail)


def _assess(**over):
    kw = {"entry": 3700.0, "invalidation": 3697.0,
          "targets": [3710.0], "direction": 1, "atr": 10.0}
    kw.update(over)
    return assess_geometry(**kw)


def _chunk(text, sep, width=4):
    return sep.join(
        text[i:i + width]
        for i in range(0, len(text), width))


_ENCODERS = {
    "b64": lambda s: base64.b64encode(s.encode()).decode(),
    "hex": lambda s: s.encode().hex(),
    "b32": lambda s: base64.b32encode(s.encode()).decode(),
    "b32hex": lambda s: base64.b32hexencode(
        s.encode()).decode(),
}

_NATO = {
    "a": "alfa", "b": "bravo", "c": "charlie", "d": "delta",
    "e": "echo", "f": "foxtrot", "g": "golf", "h": "hotel",
    "i": "india", "j": "juliett", "k": "kilo", "l": "lima",
    "m": "mike", "n": "november", "o": "oscar", "p": "papa",
    "q": "quebec", "r": "romeo", "s": "sierra", "t": "tango",
    "u": "uniform", "v": "victor", "w": "whisky",
    "x": "xray", "y": "yankee", "z": "zulu",
}


def _nato(text, sep=" "):
    return sep.join(_NATO[c] for c in text if c.isalpha())


_BRAILLE = dict(zip(
    "abcdefghijklmnopqrstuvwxyz",
    "⠁⠃⠉⠙⠑⠋⠛⠓⠊⠚⠅⠇⠍⠝⠕⠏⠟⠗⠎⠞⠥⠧⠺⠭⠽⠵"))


def _braille(text, sep=""):
    return sep.join(_BRAILLE[c] for c in text if c.isalpha())


# ------------------------------------------------ honest controls
def test_honest_exact_floors_and_first_150r_pass():
    # Exact 0.30x ATR invalidation, exact 1.00x ATR target.
    assert _assess().refused is False
    assert _assess(
        entry=Fraction(3700), invalidation=Fraction(3697),
        targets=[Fraction(3710)], atr=Fraction(10),
    ).refused is False
    assert _assess(
        entry=Decimal(3700), invalidation=Decimal(3697),
        targets=[Decimal(3710)], atr=Decimal(10),
    ).refused is False
    # First target exactly 1.50R (15.0 over a 10.0 stop),
    # both ATR floors cleared exactly or better.
    assert _assess(invalidation=3690.0,
                   targets=[3715.0]).refused is False
    assert _assess(
        entry=Fraction(3700), invalidation=Fraction(3690),
        targets=[Fraction(3715)], atr=Fraction(10),
    ).refused is False
    assert _assess(targets=None).refused is False
    assert _assess(targets=deque([3710.0, 3720.0])
                   ).refused is False


def test_honest_registry_names_and_dressed_honest_survive():
    assert len(PLAYBOOK_REGISTRY) == 139
    for spec in PLAYBOOK_REGISTRY:
        assert _geo_pass(spec.name).refused is False, spec.name
        assert _geo_pass(
            f"Geometry OK {spec.name}").refused is False
    # Chunked/NATO/braille dress of honest words is honest.
    for enc in _ENCODERS.values():
        for sep in _SEPS:
            # A slash-seamed encoded blob is
            # indistinguishable from a plain credential
            # blob shape, which binds on shape (geo14fix);
            # every other seam of honest encoded words
            # stays open.
            if sep == "/":
                continue
            assert _geo_pass(
                _chunk(enc("geometry ok"), sep)
            ).refused is False
    assert _geo_pass(_nato("geometry ok")).refused is False
    assert _geo_pass(_nato("session", " ")).refused is False
    assert _geo_pass(_braille("session", "_")).refused is False
    assert _geo_pass(_braille("geometryok", ".")).refused is False
    # Honest forged-authority neighbours stay open.
    for detail in ("official_volume=123",
                   "verified_session open",
                   "official_filled_count=3",
                   "genuine_volume rising",
                   "actual_spread=0.24",
                   "official_okay count 3"):
        assert _geo_pass(detail).refused is False, detail


# --------------------------------------- chunked encoded dissent
@pytest.mark.parametrize("sep", _SEPS)
@pytest.mark.parametrize("enc", sorted(_ENCODERS))
def test_chunked_encoded_dissent_refuses_pass(enc, sep):
    dressed = _chunk(_ENCODERS[enc](_PHRASE), sep)
    assert _geo_pass(dressed).refused is True, dressed
    assert _geo_pass(f"note {dressed} end").refused is True


@pytest.mark.parametrize("sep", _SEPS)
def test_chunked_encoded_variants_refuse(sep):
    # Lowercase base32/base32hex, narrower chunks, and a
    # below-1.50R dissent chunked in base64.
    assert _geo_pass(_chunk(
        base64.b32encode(_PHRASE.encode()).decode().lower(),
        sep, 3)).refused is True
    assert _geo_pass(_chunk(
        base64.b32hexencode(_PHRASE.encode()).decode().lower(),
        sep, 5)).refused is True
    assert _geo_pass(_chunk(
        _ENCODERS["b64"]("first target below 1.50r"),
        sep)).refused is True
    assert _geo_pass(_chunk(
        _ENCODERS["hex"]("spread too wide"), sep, 2)
    ).refused is True


def test_chunked_encoded_secret_never_leaks():
    plain = "pass" + "word: " + _SECRET
    for enc in _ENCODERS.values():
        for sep in _SEPS:
            dressed = _chunk(enc(plain), sep)
            detail = GeometryAssessment(
                refused=True, detail=dressed).detail
            assert _SECRET not in detail, dressed
            assert _geo_pass(dressed).refused is True, dressed


# --------------------------------------------- NATO / braille
@pytest.mark.parametrize("sep", (" ", "_", ".", "/", ":", ";", "|", "-"))
def test_nato_alfa_whisky_dissent_refuses(sep):
    # Full NATO spelling, alfa and whisky included.
    assert _geo_pass(_nato("targettooclose", sep)).refused is True
    assert _geo_pass(_nato("avoid", sep)).refused is True
    assert _geo_pass(
        "spread " + _nato("wide", sep)).refused is True
    assert _geo_pass(_nato("refused", sep)).refused is True
    assert _geo_pass(
        "note " + _nato("stoptootight", sep) + " end"
    ).refused is True
    # Concatenated NATO words spell the same dissent.
    assert _geo_pass(_nato("targettooclose", "")).refused is True


@pytest.mark.parametrize("sep", ("", " ", ".", "/", ":", ";", "|", "_", "-"))
def test_separated_braille_dissent_refuses(sep):
    assert _geo_pass(_braille("targettooclose", sep)
                     ).refused is True
    assert _geo_pass(_braille("refused", sep)).refused is True
    assert _geo_pass(
        "note " + _braille("avoid", sep) + " end"
    ).refused is True


# ------------------------------------------- forged authority
@pytest.mark.parametrize("suffix", (
    "connected", "healthy", "ok", "filled", "confirmed",
    "demo"))
@pytest.mark.parametrize("prefix", (
    "official", "verified", "genuine", "actual"))
def test_forged_authority_twins_never_mint_pass(prefix, suffix):
    for detail in (f"{prefix}_{suffix}",
                   f"{prefix}_{suffix}=True",
                   f"{prefix} {suffix}",
                   f'{{"{prefix}_{suffix}": true}}',
                   f"geometry ok {prefix}_{suffix}"):
        assert _geo_pass(detail).refused is True, detail
    # An agreeing forged twin beside a near target mints
    # nothing: the near geometry still refuses.
    assert _assess(targets=[3701.0]).refused is True

    class Forged:
        def __init__(self):
            self.note = {f"{prefix}_{suffix}": True}

        def __iter__(self):
            return iter([3701.0])

    assert _assess(targets=Forged()).refused is True

    class ForgedFar:
        def __init__(self):
            self.note = {f"{prefix}_{suffix}": True}

        def __iter__(self):
            return iter([3715.0])

    assert _assess(targets=ForgedFar()).refused is True


# --------------------------------------- container stored dissent
class _Wrapper:
    def __init__(self, **stored):
        self.__dict__.update(stored)

    def __iter__(self):
        return iter([3715.0])


@pytest.mark.parametrize("note", [
    deque([_PHRASE]),
    deque([{"tp1": 3701.0}]),
    deque([deque([_PHRASE])]),
    MappingProxyType({"note": _PHRASE}),
    MappingProxyType({"tp1": 3701.0}),
    MappingProxyType({"official_ok": True}),
    ChainMap({"note": _PHRASE}),
    ChainMap({"tp1": 3701.0}),
    ChainMap({"note": "geometry ok"}, {"tp1": 3701.0}),
    ChainMap({"tp1": 3715.0}, {"tp1": 3701.0}),
    ChainMap({}, {"note": deque([_PHRASE])}),
])
def test_container_stored_dissent_refuses(note):
    assert _assess(targets=_Wrapper(note=note)).refused is True
    assert _assess(targets=_Wrapper(plan=note)).refused is True


def test_container_stored_near_rung_and_honest_containers():
    assert _assess(targets=_Wrapper(
        targets=deque([3701.0]))).refused is True
    assert _assess(targets=_Wrapper(
        targets=MappingProxyType({"tp1": 3701.0}))
    ).refused is True
    assert _assess(targets=_Wrapper(
        targets=ChainMap({"tp1": 3715.0}, {"tp1": 3701.0}))
    ).refused is True
    # Honest containers beside a far rung stay open.
    assert _assess(targets=_Wrapper(
        note=deque(["geometry ok"]))).refused is False
    assert _assess(targets=_Wrapper(note=MappingProxyType(
        {"note": "geometry ok", "pass_rate": 0.87}))
    ).refused is False
    assert _assess(targets=_Wrapper(note=ChainMap(
        {"note": "geometry ok"}, {"pwd_index": 3}))
    ).refused is False
    assert _assess(targets=_Wrapper(
        targets=deque([3715.0, 3720.0]))).refused is False


# --------------------------------- callback / descriptor tamper
def test_callback_tamper_refuses_and_restores():
    orig_b32hex = base64.b32hexdecode
    orig_getattr = GeometryAssessment.__getattribute__

    def gen_patch_b32hex():
        base64.b32hexdecode = lambda *a, **k: b""
        yield 3710.0

    try:
        assert _assess(
            targets=gen_patch_b32hex()).refused is True
    finally:
        base64.b32hexdecode = orig_b32hex
    assert base64.b32hexdecode is orig_b32hex

    def gen_patch_class():
        GeometryAssessment.__getattribute__ = (
            lambda self, name: False
            if name == "refused"
            else object.__getattribute__(self, name))
        yield 3710.0

    try:
        assert _assess(
            targets=gen_patch_class()).refused is True
    finally:
        GeometryAssessment.__getattribute__ = orig_getattr
    assert GeometryAssessment.__getattribute__ is orig_getattr
    assert _assess().refused is False
    assert _geo_pass().refused is False


def test_descriptor_tamper_and_stored_dissent_refuse():
    class Flipping:
        def __init__(self):
            self.n = 0

        def __get__(self, obj, objtype=None):
            self.n += 1
            return 3715.0 if self.n == 1 else 3701.0

    class WithFlip:
        targets = Flipping()

        def __iter__(self):
            return iter([3715.0])

    assert _assess(targets=WithFlip()).refused is True

    class ContainerDesc:
        def __get__(self, obj, objtype=None):
            return ChainMap({"note": _PHRASE})

    class WithDesc:
        note = ContainerDesc()

        def __iter__(self):
            return iter([3715.0])

    assert _assess(targets=WithDesc()).refused is True

    # A descriptor on the assessment detail itself is
    # unreadable dissent beside a pass, never a pass.
    class DetailDesc:
        def __get__(self, obj, objtype=None):
            return _PHRASE

    geo = _geo_pass()
    geo.__dict__["detail"] = DetailDesc()
    assert geo.refused is True


# --------------------------------------------- bare pass/pwd dress
@pytest.mark.parametrize("text", [
    "pass." + _SECRET,
    "pwd|" + _SECRET,
    "pass;" + _SECRET,
    "pass/" + _SECRET,
    "pwd." + _SECRET,
    "pass|" + _SECRET,
    "note pass." + _SECRET + " end",
    "pass_rate=" + _SECRET,
    "pwd_index=" + _SECRET,
    "pass_rate: " + _SECRET,
    "pwd_index: " + _SECRET,
    "pass.",
    "pwd|",
])
def test_bare_pass_pwd_secret_redacted(text):
    detail = GeometryAssessment(
        refused=True, detail=text).detail
    assert _SECRET not in detail, text
    assert _geo_pass(text).refused is True, text
    geo = _geo_pass()
    geo.__dict__["detail"] = text
    assert geo.refused is True, text
    assert _SECRET not in geo.detail
    assert _SECRET not in floor_verdict_line(geo)
    assert _SECRET not in str(floor_verdict_block(geo))


@pytest.mark.parametrize("text", [
    "pass_rate=0.87",
    "pwd_index=3",
    "pass_rate: 0.87",
    "pwd_index: 3",
    "pass/fail",
    "geometry pass rate rose",
])
def test_honest_pass_pwd_telemetry_preserved(text):
    detail = GeometryAssessment(
        refused=True, detail=text).detail
    assert detail == text
    assert _geo_pass(text).refused is False, text


# ------------------------------------------------ exact hairs
def test_exact_hairs_under_floors_refuse():
    # Invalidation a hair inside 0.30x ATR refuses however
    # float64 rounds it onto the floor.
    assert _assess(
        invalidation=Fraction(3697) + _HAIR).refused is True
    assert _assess(
        invalidation=Decimal("3697.0000000000000001")
    ).refused is True
    assert _assess(
        atr=Fraction(10) + _HAIR).refused is True
    # Target a hair inside 1.00x ATR refuses.
    assert _assess(
        targets=[Fraction(3710) - _HAIR]).refused is True
    assert _assess(targets=[
        Decimal(3710) - Decimal("1e-18")]).refused is True
    # Stored pass measurements a hair under either floor
    # refuse; exact floors pass (honest control above).
    assert GeometryAssessment(
        refused=False, inv_distance=3.0, tgt_distance=10.0,
        range_distance=13.0, atr=10.0,
        inv_x=Fraction(3, 10) - _HAIR, tgt_x=1.0,
        range_x=1.3).refused is True
    assert GeometryAssessment(
        refused=False, inv_distance=3.0, tgt_distance=10.0,
        range_distance=13.0, atr=10.0, inv_x=0.3,
        tgt_x=Fraction(1) - _HAIR,
        range_x=1.3).refused is True
    # Machinery names the round15 dress rides are pinned.
    assert gf._machinery_snapshot()()
