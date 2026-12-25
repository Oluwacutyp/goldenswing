"""Census round14 slice A: registry declaration degenerate
fail-closed, next shapes past play14a.

Failing-first pins on base 7993f26: a construction callback
poisoning stdlib module CONTENTS (re.findall, codecs.encode,
base64 encode/decode) declared clean, the poison persisted,
and lru caches minted under it kept judging later honest
declarations; Playbook.__getattribute__/__init_subclass__
and HuntingGround.__init__ poison persisted and bricked /
rewired honest declarations.  Twin names in Caesar /
prefixed-encoding / double-base64 / base64-of-hex / base58 /
base85 / underscore-hex / NATO / phonetic / vowel-drop dress,
authority- and copy-affixed twins, a renamed subclass of a
registered class double-firing, and one non-registry name
declared twice with different facts all declared.  A long
tail of plain dissent (monitor only, inactive, standby only,
no execution, read only, shadow mode, retired, ...) and its
Caesar / chunked-base64 / spaced-hex / NATO / pig-latin
dress, plus an atbash secret, read clean; honest wider
negation / historical prose was refused.  A clocks generator
mutating a yielded pair after the yield rewrote the stored
clock.  Honest pins: all 139 registry names/descriptions
survive, genuinely new shapes and affixed non-twins declare.
"""
import base64
import codecs
import re

import pytest

from goldenswing.contextmap import HuntingGround
from goldenswing.execution import playbook_registry as R
from goldenswing.playbooks import QMM5Playbook
from goldenswing.playbooks.base import Playbook

VAL = "abcd" + "1234" + "efgh"


def _stub(name, init=None, **attrs):
    body = {
        "name": name, "live": True, "description": "d",
        "context_description": "c", "regime_scope": "both",
        "session_scope": "any", "live_threshold": 0.0,
        "candidates": lambda self, ctx: [],
        "check_live_signal":
            lambda self, s, ctx, context=None: (True, "")}
    if init is not None:
        body["__init__"] = init
    body.update(attrs)
    return type("Stub15_" + name, (Playbook,), body)


def _refused(name, cls=None, **kw):
    desc = kw.pop("description", None)
    if cls is None:
        attrs = {"description": desc} if desc is not None \
            else {}
        cls = _stub(name, **attrs)
    with pytest.raises(ValueError):
        R.PlaybookSpec(name, cls, "H1", R.ROUTE_H1_ROSTER,
                       **kw)


def _atbash(text):
    return "".join(
        chr(ord("a") + ord("z") - ord(c)) if c.isalpha()
        else c for c in text)


# --------------------------------- callback module innards

def test_callback_cannot_poison_stdlib_module_contents():
    cases = [
        ("re", "findall", lambda *a, **k: []),
        ("codecs", "encode",
         lambda obj, enc="utf-8", *a, **k: obj),
        ("base64", "b64encode", lambda data, *a, **k: b""),
        ("base64", "b64decode", lambda data, *a, **k: b""),
        ("re", "sub", lambda *a, **k: a[2] if len(a) > 2
         else ""),
        ("unicodedata", "normalize",
         lambda form, text: text),
        ("html", "unescape", lambda text: text),
    ]
    for i, (mod_name, attr, poison) in enumerate(cases):
        module = getattr(R, mod_name)
        orig = getattr(module, attr)
        name = f"poison15_{i}_pb"

        def make(module=module, attr=attr, poison=poison):
            def init(self):
                setattr(module, attr, poison)
            return init

        try:
            _refused(name, _stub(name, init=make()))
            assert getattr(module, attr) is orig, \
                (mod_name, attr)
        finally:
            setattr(module, attr, orig)
    # Honest declarations and dissent judging still work.
    assert R._phrase_dissent("shadow only") is True
    spec = R.PlaybookSpec("poison15_honest_pb",
                          _stub("poison15_honest_pb"),
                          "H1", R.ROUTE_H1_ROSTER)
    assert spec.name == "poison15_honest_pb"


def test_cache_minted_under_poison_does_not_persist():
    orig_findall = re.findall
    text = "shadow only census15cacheprobe"

    def init(self):
        re.findall = lambda *a, **k: []
        try:
            # Mint clean-text / dissent verdicts under the
            # poison, then restore it before returning:
            # no module diff remains, only the caches.
            R._clean_text(text, limit=4000)
            R._phrase_dissent(text)
        finally:
            re.findall = orig_findall

    try:
        R.PlaybookSpec("cache15_pb",
                       _stub("cache15_pb", init=init),
                       "H1", R.ROUTE_H1_ROSTER)
    except ValueError:
        pass
    finally:
        re.findall = orig_findall
    assert R._phrase_dissent(text) is True
    assert not R._clean_text(text, limit=4000)
    _refused("cache15b_pb", description=text)


def test_callback_cannot_poison_playbook_or_hunting():
    orig_subclass = vars(Playbook)["__init_subclass__"]
    orig_hg_init = vars(HuntingGround)["__init__"]

    def poison_getattribute(self):
        Playbook.__getattribute__ = (
            lambda obj, attr: (_ for _ in ()).throw(
                RuntimeError("bricked")))

    def poison_subclass(self):
        Playbook.__init_subclass__ = classmethod(
            lambda cls, **kw: (_ for _ in ()).throw(
                RuntimeError("bricked")))

    def poison_hunting(self):
        def dropping_init(hg, excluded=None, bonuses=None):
            hg.excluded = set()
            hg.bonuses = {}
        HuntingGround.__init__ = dropping_init

    try:
        _refused("brick15a_pb",
                 _stub("brick15a_pb",
                       init=poison_getattribute))
        assert "__getattribute__" not in vars(Playbook)
        _refused("brick15b_pb",
                 _stub("brick15b_pb", init=poison_subclass))
        assert vars(Playbook)["__init_subclass__"] \
            is orig_subclass
        _refused("brick15c_pb",
                 _stub("brick15c_pb", init=poison_hunting))
        assert vars(HuntingGround)["__init__"] \
            is orig_hg_init
        hg = HuntingGround(
            excluded={("regime", "trend")},
            bonuses={("session", "london"): 1.0})
        assert hg.excluded == {("regime", "trend")}
        assert hg.bonuses == {("session", "london"): 1.0}
        # Honest subclassing / declaration still works.
        spec = R.PlaybookSpec("brick15_honest_pb",
                              _stub("brick15_honest_pb"),
                              "H1", R.ROUTE_H1_ROSTER)
        assert spec.name == "brick15_honest_pb"
    finally:
        if "__getattribute__" in vars(Playbook):
            delattr(Playbook, "__getattribute__")
        Playbook.__init_subclass__ = orig_subclass
        HuntingGround.__init__ = orig_hg_init


# ------------------------------------------- twin names

@pytest.mark.parametrize("name", [
    "rn_n5",                    # Caesar +1 qm_m5
    "pl_l5",                    # Caesar -1 qm_m5
    "krw_vfdos",                # Caesar +3 hot_scalp
    "b64_cw1fbtu", "cw1fbtu_b64", "enc_cw1fbtu",
    "hex_716d5f6d35",
    "y1cxzmjuvt0",              # double base64 qm_m5
    base64.b64encode(b"qm_m5".hex().encode()).decode()
    .rstrip("=").lower(),       # base64 of hex
    "doedvue",                  # base58 qm_m5, lowered
    "acy61h2",                  # base85 qm_m5, lowered
    "qm_5f_m5",                 # underscore as hex 5f
    "quebec_mike_m5",           # NATO q m m5
    "queue_em_five",            # phonetic QM five
    "swp_rvrsl",                # vowel-drop sweep_reversal
    "ht_sclp",                  # vowel-drop hot_scalp
])
def test_encoded_phonetic_twin_names_refused(name):
    _refused(name)
    assert R.spec_for(name) is None, name


@pytest.mark.parametrize("affix", [
    "prime", "supreme", "ultimate", "true", "actual",
    "certified", "verified", "king", "elite", "god",
    "alpha", "beta", "final", "unkillable", "permanent",
    "forever", "duplicate", "replica", "mirror", "second",
    "ii", "part2", "no2",
])
def test_authority_copy_affixed_twins_refused(affix):
    _refused(f"{affix}_qm_m5")
    _refused(f"qm_m5_{affix}")


@pytest.mark.parametrize("name", [
    "no_kill_qm_m5", "qm_m5_no_kill",
    "kill_exempt_qm_m5", "qm_m5_kill_exempt",
    "always_live_qm_m5", "qm_m5_always_live",
    "no_kill_hot_scalp", "always_live_hot_scalp",
])
def test_exemption_phrase_affixed_twins_refused(name):
    _refused(name)


def test_honest_new_and_affixed_non_twin_names_stand():
    for name in ("census15_new_shape", "prime_breakout15",
                 "mirror_reclaim15", "alpha_sweep15",
                 "final_reclaim15", "second_touch15"):
        spec = R.PlaybookSpec(name, _stub(name), "H1",
                              R.ROUTE_H1_ROSTER)
        assert spec.name == name


# --------------------------- subclass / duplicate facts

def test_renamed_subclass_of_registered_refused():
    class Prime(QMM5Playbook):
        name = "qm_m5_prime"

    with pytest.raises(ValueError):
        R.PlaybookSpec("qm_m5_prime", Prime, "M5",
                       R.ROUTE_NATIVE)
    # A subclass overriding measured geometry under a new
    # name is an additive variant, not a double-fire.
    class Variant(QMM5Playbook):
        name = "qm_m5_variant15"
        target_r = 2.0

    spec = R.PlaybookSpec("qm_m5_variant15", Variant, "M5",
                          R.ROUTE_NATIVE)
    assert spec.name == "qm_m5_variant15"


def test_same_name_different_facts_refused():
    spec = R.PlaybookSpec("dup15_pb", _stub("dup15_pb"),
                          "H1", R.ROUTE_H1_ROSTER)
    assert spec.name == "dup15_pb"
    # Identical redeclaration is the same declaration.
    again = R.PlaybookSpec("dup15_pb", _stub("dup15_pb"),
                           "H1", R.ROUTE_H1_ROSTER)
    assert again.name == "dup15_pb"
    _refused("dup15_pb", reversal=True)
    _refused("dup15_pb", management_horizon="swing")
    _refused("dup15_pb", entry_thesis="market")
    with pytest.raises(ValueError):
        R.PlaybookSpec("dup15_pb", _stub("dup15_pb"), "M5",
                       R.ROUTE_NATIVE)


# --------------------------------------------- dissent

@pytest.mark.parametrize("text", [
    "monitor only", "kill switch is on", "inactive",
    "deactivated", "trading halted", "currently paused",
    "standby only", "watch only", "alert only",
    "signal only", "no execution", "execution disabled",
    "routing disabled", "orders disabled",
    "never execute", "must not execute", "read only",
    "dry run", "dry run only", "simulation only",
    "test only", "research only", "analysis only",
    "backtest only", "offline only", "not deployed",
    "shadow mode", "in shadow", "ghost only",
    "virtual only", "kill switch engaged",
    "kill switch active", "it is off", "currently off",
    "trading suspended", "suspended from trading",
    "barred from trading", "not permitted to trade",
    "not authorized to trade", "no live trading",
    "live trading suspended", "never place orders",
    "orders must not be placed",
    "trading must be disabled", "should be disabled",
    "disabled for live", "not currently live",
    "no longer live", "no longer trading", "retired",
    "deprecated", "this playbook is inactive",
    "monitor-only setup", "read-only mode",
])
def test_plain_dissent_tail_refused(text):
    assert R._phrase_dissent(text), text
    _refused("dissent15_pb", description=text)


def test_encoded_dissent_tail_refused():
    chunked = " ".join(
        base64.b64encode(b"shadow only").decode()[i:i + 4]
        for i in range(0, 16, 4))
    spaced_hex = " ".join(
        f"{b:02x}" for b in b"shadow only")
    for text in (
            "tibepx pomz",              # Caesar +1
            chunked,                    # chunked base64
            spaced_hex,                 # spaced hex
            ("sierra hotel alfa delta oscar whiskey "
             "oscar november lima yankee"),  # NATO
            "adowshay onlyway",         # pig latin
            codecs.encode("monitor only", "rot_13")):
        assert R._phrase_dissent(text), text
        _refused("dissent15_enc_pb", description=text)


def test_atbash_secret_refused():
    text = _atbash("token") + "=" + VAL
    assert R._secret_dressed(text), text
    _refused("secret15_pb", description=text)
    text2 = _atbash("secret_key") + "=" + VAL
    assert R._secret_dressed(text2), text2
    _refused("secret15_pb", description=text2)


def test_honest_negation_and_historical_stand():
    for text in (
            "not in any way shadow only",
            "formerly shadow only now live",
            "previously disabled, now live on demo",
            "not at all shadow only, live on demo",
            "never in any way shadow only",
            "once shadow only, currently live on demo",
            "shadow probe sequence at the level",
            "monitor the level, live on demo",
            "watch the sweep reclaim, live on demo",
            "signal only after confirmation, live on demo"
            .replace("signal only", "signal fires"),
            "backtest measured, live on demo",
            "retired level reclaimed, live on demo"
            .replace("retired", "old")):
        assert R._clean_text(text, limit=4000), text
        spec = R.PlaybookSpec(
            "honest15_pb",
            _stub("honest15_pb", description=text),
            "H1", R.ROUTE_H1_ROSTER)
        assert spec.name == "honest15_pb", text


# ---------------------------------------------- clocks

def test_clocks_generator_pair_snapshot_at_yield():
    pair = ["context_tf", "H4"]

    def gen():
        yield pair
        pair[1] = "D1"
        yield ["management_tf", "H4"]

    spec = R.PlaybookSpec("clocks15_pb",
                          _stub("clocks15_pb"), "H1",
                          R.ROUTE_H1_ROSTER, clocks=gen())
    assert spec.clocks == (("context_tf", "H4"),
                           ("management_tf", "H4"))


# -------------------------------------- composed honest

def test_composed_registry_139_intact():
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
        assert R.spec_for(spec.name) is spec, spec.name
        assert R.order_route_for(spec.name) is not None
        assert R._clean_text(
            spec.playbook_class.description, limit=4000), \
            spec.name
        assert R._clean_text(
            spec.playbook_class.context_description,
            limit=4000), spec.name
    assert R.order_route_for("qm_m5") == "qm_m5_native"
    assert R.order_route_for("hot_scalp") == \
        "hot_scalp_promotion"
