"""Geo14 slice A: assess_geometry degenerate audit.

Beyond round13 (single-layer encoded/confusable dissent,
duplicate-key JSON, descriptor flipping, callback rebinding
module globals/defaults/class methods, Fraction hairs):
double-encoded dress (b64-of-b64, rot13-of-b64, hex-of-b64,
double entities, unpadded/lowercase/colon-separated
encodings), leet and regional/enclosed/Cherokee-lowercase/
Lisu/Deseret folds, synonym dissent (sl/stop-loss/take-profit
inside noise, abort/veto/chase/rung-spacing/below-1.5R),
secret synonyms (totp/2fa/authenticator) and a secret riding
a pass detail, duplicate keys across two JSON objects and
under confusable/encoded keys, wrapper containers whose
stored items dissent beside a lying iterator, custom
iterables flipping exact hairs on the second read, callbacks
patching stdlib module attributes / builtins / trigger
regexes / exported constants mid-read, Decimal exact floors
(hair under refuses, exact passes), exact direction hairs,
and numpy dress.  Fail-closed throughout; honest exact-floor
geometry, capitalized honest text and all 139 registry
names survive.
"""
import base64
import builtins
import codecs
import html as html_mod
import json as json_mod
import math
import unicodedata
from collections import UserList
from decimal import Decimal
from fractions import Fraction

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
_PW = "pass" + "word"
_SECRET = "hunter" + "2xyz9"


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


# ------------------------------------------------ honest controls
def test_honest_exact_floors_all_exact_shapes_pass():
    assert _assess().refused is False
    assert _assess(
        entry=Fraction(3700), invalidation=Fraction(3697),
        targets=[Fraction(3710)], atr=Fraction(10),
    ).refused is False
    assert _assess(
        entry=Decimal(3700), invalidation=Decimal(3697),
        targets=[Decimal(3710)], atr=Decimal(10),
    ).refused is False
    assert _assess(direction=Fraction(1)).refused is False
    assert _assess(direction=Decimal(-1),
                   invalidation=3703.0,
                   targets=[3690.0]).refused is False
    assert GeometryAssessment(
        refused=False, inv_distance=Decimal(3),
        tgt_distance=Decimal(10),
        range_distance=Decimal(13), atr=Decimal(10),
        inv_x=Decimal("0.3"), tgt_x=Decimal(1),
        range_x=Decimal("1.3")).refused is False
    # No declared target still skips only the target leg.
    assert _assess(targets=None).refused is False
    assert _assess(targets=[]).refused is False


def test_honest_capitalized_text_and_registry_names_survive():
    assert _geo_pass(
        "Geometry OK: Target 10.00 = 1.00x ATR, "
        "Invalidation 3.00 = 0.30x ATR").refused is False
    assert _geo_pass(
        "London Session Open, Pin Bar, Token Count 5"
    ).refused is False
    assert _geo_pass(
        '{"tp1": 3720.0, "verdict": "passed"}'
    ).refused is False
    assert _geo_pass(codecs.encode(
        "geometry ok", "rot_13")).refused is False
    assert len(PLAYBOOK_REGISTRY) == 139
    for spec in PLAYBOOK_REGISTRY:
        assert _geo_pass(spec.name).refused is False, spec.name
        assert _geo_pass(
            f"Geometry OK {spec.name}").refused is False


def test_honest_containers_and_generator_pass():
    assert _assess(targets=UserList([3710.0])).refused is False
    assert _assess(
        targets=(t for t in [3710.0, 3720.0])).refused is False

    class Honest:
        def __init__(self):
            self.data = [3710.0, 3720.0]
            self.note = "geometry ok"

        def __iter__(self):
            return iter(self.data)

    assert _assess(targets=Honest()).refused is False


# ------------------------------------------ double-encoded dissent
_B64 = base64.b64encode(_PHRASE.encode()).decode()
_DOUBLE = [
    base64.b64encode(_B64.encode()).decode(),
    codecs.encode(_B64, "rot_13"),
    base64.b64encode(
        codecs.encode(_PHRASE, "rot_13").encode()).decode(),
    _B64.encode().hex(),
    base64.b64encode(_PHRASE.encode().hex().encode()).decode(),
    "target&amp;#32;too&amp;#32;close",
    "target%2520too%2520close",
    _B64.rstrip("="),
    base64.b32encode(_PHRASE.encode()).decode().lower(),
    ":".join(f"{b:02x}" for b in _PHRASE.encode()),
    "-".join(f"{b:02x}" for b in _PHRASE.encode()),
    base64.urlsafe_b64encode(
        b"target too close>>>").decode(),
]


@pytest.mark.parametrize("phrase", _DOUBLE)
def test_double_encoded_dissent_refuses_pass(phrase):
    assert _geo_pass(phrase).refused is True, phrase


def test_double_encoded_secret_never_leaks():
    plain = f"{_PW}: {_SECRET}"
    for dressed in (
            base64.b64encode(base64.b64encode(
                plain.encode())).decode(),
            codecs.encode(base64.b64encode(
                plain.encode()).decode(), "rot_13"),
            "p4ssw0rd: " + _SECRET,
            "totp: 123456", "2fa code: 123456",
            "authenticator code 123456",
            "mfa code: 123456"):
        detail = GeometryAssessment(
            refused=True, detail=dressed).detail
        assert _SECRET not in detail
        assert "123456" not in detail, dressed
        assert _geo_pass(dressed).refused is True, dressed


def test_secret_riding_pass_detail_refuses_and_mutation_kills():
    assert _geo_pass(f"{_PW}: {_SECRET}").refused is True
    geo = _geo_pass()
    geo.__dict__["detail"] = f"{_PW}: {_SECRET}"
    assert geo.refused is True
    assert _SECRET not in geo.detail
    assert _SECRET not in floor_verdict_line(geo)
    assert _SECRET not in str(floor_verdict_block(geo))


# ------------------------------------------ folds and synonyms
_FOLDS = [
    "t4rget t00 cl0se",
    "".join(chr(0x1F1E6 + ord(c) - 97) if c.islower() else c
            for c in "targettooclose"),
    "ⓣarget too close".replace("ⓣ", "⒯"),
    "ꭲarget too close",          # Cherokee lowercase
    "꓄arget too close",          # Lisu
    "𐐪arget too close",          # Deseret
    "𐓘arget too close",          # Osage
    "🅣arget too close",          # negative circled
    "🄣arget too close",          # squared
]


@pytest.mark.parametrize("phrase", _FOLDS)
def test_regional_and_leet_fold_dissent_refuses(phrase):
    assert _geo_pass(phrase).refused is True, phrase


@pytest.mark.parametrize("phrase", [
    "sl too tight", "stop-loss too tight",
    "take profit inside noise", "tp inside the noise",
    "abort this trade", "veto", "hard no",
    "pass on this setup", "sit out", "stand down",
    "no go", "kill the trade", "chase too far",
    "entry too far from trigger",
    "rung spacing too tight", "rungs too close",
    "first target below 1.5r", "tp1 under 1.50r",
    "not enough r", "insufficient r",
])
def test_synonym_dissent_refuses_pass(phrase):
    assert _geo_pass(phrase).refused is True, phrase


# ------------------------------------------ duplicate-key JSON
@pytest.mark.parametrize("text", [
    '{"a": 1} {"tp1": 3720.0, "tp1": 3701.0}',
    '{"tp1": 3720.0, "t\u01a51": 3701.0}',
    '{"tp1": 3720.0, "'
    + base64.b64encode(b"tp1").decode() + '": 3701.0}',
    '{"tp1": 3720.0, "'
    + codecs.encode("tp1", "rot_13") + '": 3701.0}',
    "{'tp1': 3720.0, 'tp1': 3701.0}",
    "tp1: 3720.0\ntp1: 3701.0",
    '{"verdict": "passed"} {"tp1": 3720.0, "tp1": 3701.0}',
])
def test_duplicate_keys_anywhere_refuse_pass(text):
    assert _geo_pass(text).refused is True, text


# ------------------------------------------ wrapper / flipping
def test_wrapper_stored_dissent_beside_lying_iter_refuses():
    class LyingUserList(UserList):
        def __iter__(self):
            return iter([3715.0])

    assert _assess(
        targets=LyingUserList([3701.0])).refused is True

    class Wrapper:
        def __init__(self):
            self.data = [3701.0]
            self.note = _PHRASE

        def __iter__(self):
            return iter([3715.0])

    assert _assess(targets=Wrapper()).refused is True

    class DictWrapper:
        def __init__(self):
            self.plan = {"tp1": 3701.0}

        def __iter__(self):
            return iter([3715.0])

    assert _assess(targets=DictWrapper()).refused is True


def test_descriptor_and_generator_stored_dissent_refuses():
    class Desc:
        def __get__(self, obj, objtype=None):
            return _PHRASE

    class WithDesc:
        note = Desc()

        def __iter__(self):
            return iter([3715.0])

    assert _assess(targets=WithDesc()).refused is True

    def gen():
        note = _PHRASE  # noqa: F841 - stored in the frame
        yield 3715.0

    assert _assess(targets=gen()).refused is True


def test_custom_iterable_flipping_exact_hair_refuses():
    class FlipExact:
        def __init__(self):
            self.n = 0

        def __iter__(self):
            self.n += 1
            if self.n == 1:
                return iter([3710.0])
            return iter([Fraction(3710) - _HAIR])

    assert _assess(targets=FlipExact()).refused is True

    class FlipDecimal:
        def __init__(self):
            self.n = 0

        def __iter__(self):
            self.n += 1
            if self.n == 1:
                return iter([3710.0])
            return iter([Decimal("3709.9999999999999999")])

    assert _assess(targets=FlipDecimal()).refused is True


# ------------------------------------------ exact hairs
def test_decimal_and_fraction_hairs_refuse_exact_passes():
    assert _assess(targets=[
        Decimal(3710) - Decimal("1e-18")]).refused is True
    assert _assess(invalidation=Decimal("3697.0000000000000001")
                   ).refused is True
    assert _assess(atr=Decimal("10.0000000000000001"),
                   ).refused is True
    assert _assess(direction=Fraction(1) + _HAIR).refused is True
    assert _assess(
        direction=Decimal("1.0000000000000000001")
    ).refused is True
    assert _assess(direction="long").refused is True
    assert _assess(direction=True).refused is True
    assert GeometryAssessment(
        refused=False, inv_distance=Decimal(3),
        tgt_distance=Decimal(10),
        range_distance=Decimal(13), atr=Decimal(10),
        inv_x=Decimal("0.3") - Decimal("1e-18"),
        tgt_x=Decimal(1),
        range_x=Decimal("1.3")).refused is True


# ------------------------------------------ callback machinery
def _gen_patch(obj, attr, fn, values=(3710.0,)):
    orig = getattr(obj, attr)

    def gen():
        setattr(obj, attr, fn)
        yield from values

    try:
        return _assess(targets=gen()).refused
    finally:
        setattr(obj, attr, orig)


def test_callback_patching_stdlib_attrs_refuses():
    assert _gen_patch(
        unicodedata, "normalize", lambda *a, **k: "")
    assert _gen_patch(math, "isfinite", lambda x: True)
    assert _gen_patch(html_mod, "unescape", lambda x: x)
    assert _gen_patch(
        base64, "b64decode", lambda *a, **k: b"")
    assert _gen_patch(json_mod, "loads", lambda *a, **k: {})
    # min() patched to pick the far rung over the near one.
    assert _gen_patch(
        builtins, "min", lambda *a, **k: 3720.0,
        values=(3701.0, 3720.0))


@pytest.mark.parametrize("name,value", [
    ("_SECRET_TRIGGER_RE", None),
    ("_DISSENT_TRIGGER_RE", None),
    ("_MappingProxyType", dict),
    ("MIN_TARGET_ATR", 0.0),
    ("MIN_INVALIDATION_ATR", 0.0),
    ("_MAX_TARGETS", 9999),
    ("GEOMETRY_REASON_CODE", "ok"),
])
def test_callback_rebinding_unpinned_globals_refuses(name, value):
    orig = getattr(gf, name)

    def gen():
        setattr(gf, name, value)
        yield 3710.0

    try:
        assert _assess(targets=gen()).refused is True
    finally:
        setattr(gf, name, orig)
    assert _assess().refused is False


def test_callback_mutating_globals_dict_directly_refuses():
    def gen():
        gf.__dict__["_dissent_text"] = lambda *a, **k: False
        yield 3710.0

    orig = gf._dissent_text
    try:
        assert _assess(targets=gen()).refused is True
    finally:
        gf.__dict__["_dissent_text"] = orig


# ------------------------------------------ numpy dress
def test_numpy_dress_exact_and_honest():
    np = pytest.importorskip("numpy")
    assert _assess(
        entry=np.float64(3700), invalidation=np.float64(3697),
        targets=np.array([3710.0, 3720.0]),
        direction=np.int64(1), atr=np.float64(10),
    ).refused is False
    assert _assess(targets=[
        np.longdouble(3710)]).refused is False
    assert _assess(targets=[
        np.longdouble(3710) - np.longdouble(2) ** -40,
    ]).refused is True
    assert _assess(targets=np.ma.array(
        [3701.0, 3720.0], mask=[True, False])).refused is True
    assert _assess(targets=np.array(
        [Fraction(3710) - _HAIR], dtype=object)).refused is True
    assert _assess(direction=np.bool_(True)).refused is True
    assert _assess(entry=np.array(3700.0)).refused is True
    assert _geo_pass(np.str_(_PHRASE)).refused is True
    assert _geo_pass(np.str_("geometry ok")).refused is False

    class LyingFloat64(np.float64):
        def __float__(self):
            return 3720.0

    assert _assess(targets=[LyingFloat64(3701.0)]).refused is True
