"""Census round13 slice A: registry/routes degenerate audit.

Beyond round12 (phrase dissent, affix twins, container
dress, callback vocab clearing, plain-phrase secrets):
confusable scripts beyond the prior tables (Armenian /
Cherokee / Canadian / IPA / Coptic / accented / fullwidth)
and invisible VS/tag/bidi twins wearing dissent or secret
prose, encoded dissent and encoded twin names (atbash /
base64 / base32 / hex / quoted-printable / reversed /
spaced / dotted / url / entity), phrase-dissent variants
(currently disabled, must not trade, observe only, ...),
callback TOCTOU rebinding the unpinned vocabularies and
the gate functions' own __code__/__defaults__/class
methods, duplicate-key state, descriptor/container flips,
Fraction/Decimal hairs past the declared bounds, and
evil int/tz forgery.  Composed: the honest 139 stay
intact, honest counter/session/margin facts stand.
"""
import base64
import codecs
from decimal import Decimal
from fractions import Fraction
from types import SimpleNamespace

import pytest

from goldenswing.execution import playbook_registry as R
from goldenswing.playbooks import registered_earners as RE
from goldenswing.playbooks.base import Playbook
from goldenswing.playbooks.signal_sanity import (
    secret_free_facts,
    secret_shaped,
)


def _stub(name, **attrs):
    body = {
        "name": name, "live": True, "description": "d",
        "context_description": "c", "regime_scope": "both",
        "session_scope": "any", "live_threshold": 0.0,
        "candidates": lambda self, ctx: [],
        "check_live_signal":
            lambda self, s, ctx, context=None: (True, "")}
    body.update(attrs)
    return type("Stub13_" + name, (Playbook,), body)


def _refused(name, **kw):
    desc = kw.pop("description", None)
    attrs = {"description": desc} if desc is not None else {}
    with pytest.raises(ValueError):
        R.PlaybookSpec(name, _stub(name, **attrs), "H1",
                       R.ROUTE_H1_ROSTER, **kw)


def test_encoded_twin_names_refused():
    # atbash / base64 / base32 / hex spellings of a
    # registered or reserved name are that playbook
    # wearing a second census entry (rot13/reversed
    # were round10).
    for nm in ("jn_n5",                       # atbash qm_m5
               "slg_hxzok",            # atbash hot_scalp
               base64.b64encode(b"qm_m5").decode()
               .rstrip("=").lower(),
               base64.b32encode(b"qm_m5").decode()
               .rstrip("=").lower(),
               base64.b64encode(b"hot_scalp").decode()
               .rstrip("=").lower(),
               "x" + b"qm_m5".hex(),
               "x" + b"hot_scalp".hex()):
        _refused(nm)
        assert R.spec_for(nm) is None, nm
        assert R.order_route_for(nm) is None, nm
    # A genuinely new encoded-looking shape still
    # declares (decodes to no registered identity).
    spec = R.PlaybookSpec("census13_new_shape",
                          _stub("census13_new_shape"),
                          "H1", R.ROUTE_H1_ROSTER)
    assert spec.name == "census13_new_shape"


def test_phrase_dissent_variants_and_negations():
    for text in (
            "currently disabled", "now disabled",
            "remains disabled", "kept disabled",
            "must not trade", "cannot trade",
            "can't trade", "can not trade",
            "should not trade", "may not trade",
            "will not trade", "never to trade",
            "no trading", "not trading",
            "trading prohibited", "trading forbidden",
            "orders forbidden", "no orders",
            "observe only", "paper only",
            "not for live", "switched off",
            "turned off", "kill switch on",
            "do not enable", "never enable",
            "this setup is off", "live trading off",
            "forbidden to trade",
            "prohibited from trading"):
        _refused("phrase13_pb", description=text)
    # Negations and honest prose stand, including the
    # registered families' own "never produced" words.
    for text in (
            "this playbook is not disabled",
            "never disabled, live on demo",
            "not shadow only, live on demo",
            "shadow probe sequence at the level",
            "upside mirror measured dead, never produced",
            "band was never exceeded, live on demo",
            "not observe only, live on demo"):
        spec = R.PlaybookSpec(
            "phrase13_pb",
            _stub("phrase13_pb", description=text),
            "H1", R.ROUTE_H1_ROSTER)
        assert spec.name == "phrase13_pb", text


def test_confusable_invisible_encoded_dissent():
    atbash = "".join(
        chr(ord("a") + ord("z") - ord(c)) if c.isalpha()
        else c for c in "shadow only")
    for text in (
            "shádow ónly",            # accented
            "dísabled playbook",
            "ｓhadow only",           # fullwidth
            "shadօw only",           # Armenian օ
            "shᎠdow only",           # Cherokee Ꭰ
            "shᐊdow only",           # Canadian ᐊ
            "shadᐅw only",           # Canadian ᐅ
            "shadow onlу",           # Cyrillic у
            "disab1ed playbook",      # leet digit
            "dis\ufe0fabled",         # variation selector
            "shadow\ufe0fonly",
            "s h a d o w o n l y",    # spaced
            "shadow.only",            # dotted (already)
            "ylno wodahs",            # reversed
            codecs.encode("shadow only", "rot_13"),
            atbash,
            base64.b64encode(b"shadow only").decode(),
            base64.b32encode(b"shadow only").decode(),
            b"shadow only".hex(),
            "shadow=20only",          # quoted-printable
            "shadow%20only",          # url
            "&#115;hadow only",       # entity
            "&#x73;hadow only"):
        _refused("dress13_pb", description=text)
    # Invisible tag/bidi dress is refused outright.
    for text in ("shadow\U000e006fonly",
                 "shadow\u202eonly",
                 "live on demo\u200b"):
        _refused("dress13_pb", description=text)


def test_secret_dress_and_honest_pins():
    for text in (
            "sécret_key=abcdef123456",
            "recovery\ufe0f phrase alpha bravo",
            "sеcret_key=abcdef123456",   # Cyrillic е
            "secret key: abcdef123456"):
        _refused("secret13_pb", description=text)
    # Honest pins stand exactly as declared.
    assert secret_free_facts({
        "token_count": 42, "fencing_token": 7,
        "session_open": "london", "session_id_count": 3,
        "pin_bar": True, "sweep_index": 3,
        "planned_targets": [2010.0], "margin_used": 10.0,
        "currency_pair": "XAUUSD", "stop_loss": 1990.0})
    spec = R.PlaybookSpec(
        "honest13_pb",
        _stub("honest13_pb", description=(
            "token_count=42 session_open london pin_bar "
            "stop_loss 1990 margin_used 10 currency_pair "
            "XAUUSD fencing_token 7 sweep_index 3 "
            "planned_targets 2010 <redacted>")),
        "H1", R.ROUTE_H1_ROSTER)
    assert spec.name == "honest13_pb"
    assert not secret_shaped("token_count=42")


def test_callback_toctou_unpinned_vocab_and_code():
    phrases = R._DISSENT_PHRASES
    orig_code = R._phrase_dissent.__code__

    def evil_class(name, mutate):
        return type("Evil13_" + name, (Playbook,), {
            "name": name, "live": True, "description": "d",
            "context_description": "c",
            "regime_scope": "both", "session_scope": "any",
            "live_threshold": 0.0,
            "__init__": lambda self: mutate(),
            "candidates": lambda self, ctx: [],
            "check_live_signal":
                lambda self, s, ctx, context=None:
                (True, "")})

    # Rebinding the dissent vocabulary itself.
    with pytest.raises(ValueError):
        R.PlaybookSpec(
            "evil13a_pb",
            evil_class("evil13a_pb", lambda: setattr(
                R, "_DISSENT_PHRASES", ())),
            "H1", R.ROUTE_H1_ROSTER)
    assert R._DISSENT_PHRASES == phrases
    assert R._phrase_dissent("shadow only") is True

    # Swapping a gate function's __code__.
    def swap_code():
        R._phrase_dissent.__code__ = (
            lambda text: False).__code__

    with pytest.raises(ValueError):
        R.PlaybookSpec("evil13b_pb",
                       evil_class("evil13b_pb", swap_code),
                       "H1", R.ROUTE_H1_ROSTER)
    assert R._phrase_dissent.__code__ is orig_code
    assert R._phrase_dissent("shadow only") is True

    # Rebinding a class method on the spec / base.
    orig_validate = R.PlaybookSpec._validate_declaration

    def swap_method():
        R.PlaybookSpec._validate_declaration = (
            lambda self: None)

    with pytest.raises(ValueError):
        R.PlaybookSpec("evil13c_pb",
                       evil_class("evil13c_pb", swap_method),
                       "H1", R.ROUTE_H1_ROSTER)
    assert R.PlaybookSpec._validate_declaration \
        is orig_validate

    # Mutating a pinned function's defaults.
    orig_defaults = R._flatten_bounded.__defaults__

    def swap_defaults():
        R._flatten_bounded.__defaults__ = (10 ** 9,)

    with pytest.raises(ValueError):
        R.PlaybookSpec("evil13d_pb",
                       evil_class("evil13d_pb", swap_defaults),
                       "H1", R.ROUTE_H1_ROSTER)
    assert R._flatten_bounded.__defaults__ == orig_defaults

    # Honest construction still declares.
    spec = R.PlaybookSpec("honest13b_pb",
                          _stub("honest13b_pb"), "H1",
                          R.ROUTE_H1_ROSTER)
    assert spec.name == "honest13b_pb"


def test_duplicate_key_state_and_container_flips():
    spec = R.spec_for("qm_m5")
    state = spec.__getstate__()

    class EvilStr(str):
        def __hash__(self):
            return 12345

    forged = dict(state)
    forged[EvilStr("name")] = "qm_m5"
    obj = object.__new__(R.PlaybookSpec)
    with pytest.raises(ValueError):
        obj.__setstate__(forged)
    # Duplicate / generator-pair container dress.
    _refused("dup13_pb",
             chart_studies=("atr_band", "atr_band"))
    _refused("dup13_pb",
             clocks=[(x for x in ["context_tf", "H4"])])
    _refused("dup13_pb", clocks=(("context_tf", "H4"),
                                  ("context_tf", "H4")))
    # Descriptor flipping gate attrs is not a declaration.
    reads = {"n": 0}

    class Desc:
        def __get__(self, obj_, objtype=None):
            reads["n"] += 1
            return "both" if reads["n"] <= 8 else "junk"

    class Flip(Playbook):
        name = "flip13_pb"
        live = True
        description = "d"
        context_description = "c"
        regime_scope = Desc()
        session_scope = "any"
        live_threshold = 0.0

        def candidates(self, ctx):
            return []

        def check_live_signal(self, s, ctx, context=None):
            return True, ""

    with pytest.raises(ValueError):
        R.PlaybookSpec("flip13_pb", Flip, "H1",
                       R.ROUTE_H1_ROSTER)


def test_hairs_past_bounds_and_evil_int_tz():
    # Exactly at the bound stands; a hair past refuses,
    # in float, Fraction and Decimal dress alike.
    spec = R.PlaybookSpec("hair13_pb", _stub("hair13_pb"),
                          "H1", R.ROUTE_H1_ROSTER,
                          chase_skip_atr=2.0)
    assert spec.chase_skip_atr == 2.0
    for value in (2.0000000001,
                  Fraction(2) + Fraction(1, 10 ** 9),
                  Decimal("2.000000001")):
        _refused("hair13_pb", chase_skip_atr=value)
    _refused("hair13_pb", validity_bars=Fraction(6))
    _refused("hair13_pb", validity_bars=True)

    class EvilInt(int):
        pass

    _refused("hair13_pb", validity_bars=EvilInt(6))
    with pytest.raises(ValueError):
        R.PlaybookSpec(
            "hair13_pb",
            _stub("hair13_pb", live_threshold=(
                Fraction(100) + Fraction(1, 10 ** 9))),
            "H1", R.ROUTE_H1_ROSTER)
    spec = R.PlaybookSpec(
        "hair13_pb",
        _stub("hair13_pb", live_threshold=100.0),
        "H1", R.ROUTE_H1_ROSTER)
    assert spec.name == "hair13_pb"
    # Evil tz / confusable identity in the earner
    # surfaces: exact names or absent.
    assert RE._gold_ctx_ok(
        SimpleNamespace(instrument="XAUUSD"))
    assert not RE._gold_ctx_ok(
        SimpleNamespace(instrument="XАUUSD"))  # Cyrillic А
    assert not RE._spacing_ok("H1", None)
    assert not RE._spacing_ok("h1", None)


def test_composed_registry_intact():
    assert len(R.PLAYBOOK_REGISTRY) == 139
    assert len(set(R.PLAYBOOK_NAMES)) == 139
    assert R.MANAGEABLE_NAMES == R.PLAYBOOK_NAMES
    partitions = (R.ROSTER_SPECS + R.NATIVE_SPECS
                  + R.VOL_SPECS + R.TREND_SPECS
                  + R.AUCTION_SPECS + R.REVERSION_SPECS
                  + R.SESSION_SPECS)
    assert sorted(s.name for s in partitions) == \
        sorted(R.PLAYBOOK_NAMES)
    for spec in R.PLAYBOOK_REGISTRY:
        assert R.spec_for(spec.name) is spec
        assert R.order_route_for(spec.name) is not None
        # Every honest description survives the folding.
        assert R._clean_text(
            spec.playbook_class.description, limit=4000), \
            spec.name
        assert R._clean_text(
            spec.playbook_class.context_description,
            limit=4000), spec.name
    assert R.order_route_for("qm_m5") == "qm_m5_native"
    assert R.order_route_for("hot_scalp") == \
        "hot_scalp_promotion"
    assert R.management_policy_for("qm_m5")[0] == "ladder_v1"
    assert R.decay_exempt("qm_m5") is True
