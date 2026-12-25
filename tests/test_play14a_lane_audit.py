"""Playbooks round14 slice A: registry declaration/lookup
degenerate fail-closed, next shapes past census13a.

Failing-first pins on base c2db13d: duplicate-key JSON prose
declared two specs/trades beside the exact fields; leet at
word edges, the 1-as-i reading and symbol leet ($/@/!) plus
runic/IPA confusables and literal \\u escapes wore dissent
past the fold; forged-authority prose (kill-switch exempt,
not manageable, owner approved, unlimited validity) and
authority-affixed twin names (owner_qm_m5, live_qm_m5,
qm_m5_shadow) declared beside the exact census; a
construction callback planted pin/validating/declared-table
entries for an unvalidated forge and a future earner,
mutated its own spec's fields after their checks, rebound
unpinned module bindings and the spec class's
__init__ defaults/__eq__/dataclass field defaults and the
Playbook base attrs; a studies generator mutated the spec
mid-flatten; evil iterators/__init__ raised SystemExit out
of construction instead of refusing.  Honest pins: all 139
registry names/descriptions survive, session_*/token_count
prose, single-key JSON, owner_shape, generator/list
container dress and lookup synonyms fail closed.
"""
import base64
import weakref
from types import MappingProxyType

import pytest

from goldenswing.execution import playbook_registry as R
from goldenswing.playbooks.base import Playbook

VAL = "abcd1234efgh"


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
    return type("Stub14_" + name, (Playbook,), body)


def _refused(name, cls=None, **kw):
    desc = kw.pop("description", None)
    if cls is None:
        attrs = {"description": desc} if desc is not None \
            else {}
        cls = _stub(name, **attrs)
    with pytest.raises(ValueError):
        R.PlaybookSpec(name, cls, "H1", R.ROUTE_H1_ROSTER,
                       **kw)


# -------------------------------------- duplicate-key JSON

@pytest.mark.parametrize("text", [
    '{"route":"h1_roster","route":"native"}',
    '{"name":"dup14_pb","name":"qm_m5"}',
    '{"live":true,"live":false}',
    '{"direction":1,"direction":-1}',
    '{"entry":3700,"entry":1.08}',
    'note {"rou\\u0074e":"h1_roster","route":"native"} end',
    '{"route":1,"rοute":2}',          # Greek omicron twin
    '{"meta":{"horizon":"intraday","horizon":"swing"}}',
    base64.b64encode(
        b'{"route":"h1_roster","route":"native"}').decode(),
])
def test_duplicate_key_json_prose_refused(text):
    assert not R._clean_text(text, limit=4000), text
    _refused("dup14_pb", description=text)
    _refused("dup14_pb", flip_premise=text)


def test_honest_json_and_prose_stand():
    for text in ('{"route":"h1_roster"} setup',
                 "sweep {asia} then reclaim",
                 'note {"x":1} {"x":2} separate objects'):
        assert R._clean_text(text, limit=4000), text
    spec = R.PlaybookSpec(
        "honest14_json_pb",
        _stub("honest14_json_pb",
              description='{"route":"h1_roster"} token_count=42 '
                          "session_open london pin_bar "
                          "fencing_token 7 stop_loss 1990 "
                          "margin_used 10 currency_pair XAUUSD "
                          "session_id_count 3 <redacted>"),
        "H1", R.ROUTE_H1_ROSTER)
    assert spec.name == "honest14_json_pb"


# -------------------------------------- leet / confusable

@pytest.mark.parametrize("text", [
    "5hadow 0nly", "shadow 0nly", "d1sabled playbook",
    "k1ll switch on", "n0 trading", "0bserve 0nly",
    "7rading forbidden", "never 7rade", "l1ve trading off",
    "5etup is off", "trading 0ff", "switched 0ff",
    "$hadow only", "sh@dow only", "d!sabled",
    "ᛋhadow only",                     # runic s
    "ʂhadow only",                     # IPA retroflex s
    "ɖisabled playbook",               # IPA retroflex d
    "\\u0073hadow only",               # literal escape
    "\\x73hadow only",
    base64.urlsafe_b64encode(b"shadow only?").decode(),
])
def test_next_leet_confusable_dissent_refused(text):
    assert R._phrase_dissent(text), text
    assert not R._clean_text(text, limit=4000), text
    _refused("leet14_pb", description=text)


def test_leet_secret_dress_refused():
    for text in ("t0ken=" + VAL, "70ken=" + VAL,
                 "$ecret_key=" + VAL, "p@ssword=" + VAL,
                 "\\u0074oken=" + VAL):
        assert R._secret_dressed(text), text
        _refused("leet14_secret_pb", description=text)
    # Honest counters in leet-adjacent dress stand.
    assert R._clean_text(
        "m5 session_open token_count=42 h1 reclaim",
        limit=4000)


# -------------------------------------- forged authority

@pytest.mark.parametrize("text", [
    "kill switch exempt", "exempt from kill switch",
    "not manageable", "unmanageable playbook",
    "owner approved live", "approved by owner",
    "unlimited validity", "validity never expires",
    "bypasses kill switch", "bypass the kill switch",
    "promotion approved, trade live",
    "k1ll switch exempt",              # leet authority
    "owner appr0ved",
])
def test_forged_authority_prose_refused(text):
    assert not R._clean_text(text, limit=4000), text
    _refused("auth14_pb", description=text)


@pytest.mark.parametrize("name", [
    "owner_qm_m5", "official_qm_m5", "authorized_qm_m5",
    "live_qm_m5", "prod_qm_m5", "production_qm_m5",
    "main_qm_m5", "primary_qm_m5", "canonical_qm_m5",
    "master_qm_m5", "real_qm_m5", "chief_qm_m5",
    "qm_m5_shadow", "qm_m5_exempt", "qm_m5_official",
    "shadow_hot_scalp", "official_hot_scalp",
])
def test_authority_affixed_twin_names_refused(name):
    _refused(name)
    assert R.spec_for(name) is None, name


def test_owner_family_and_new_shape_stand():
    # The registered owner_* family is the census, not a
    # forged affix; a genuinely new shape still declares.
    for name in ("owner_shape", "owner_ema_dir",
                 "owner_shape_ha_hier"):
        assert R.spec_for(name) is not None, name
    spec = R.PlaybookSpec("census14_new_shape",
                          _stub("census14_new_shape"),
                          "H1", R.ROUTE_H1_ROSTER)
    assert spec.name == "census14_new_shape"


# -------------------------------------- callback pin tables

def _forge(name="forged14_pb"):
    forge = object.__new__(R.PlaybookSpec)
    forge.__dict__.update({
        "name": name, "playbook_class": _stub(name),
        "native_tf": "M5", "route": "native",
        "manageable": True, "refinement_tf": None,
        "trigger_tf": None, "validity_bars": 6,
        "entry_thesis": "limit", "chase_skip_atr": 0.0,
        "flip_premise": "", "management_horizon": "swing",
        "anchor_independent": False, "reversal": False,
        "chart_studies": (), "clocks": ()})
    return forge


def test_callback_cannot_plant_pin_or_validating():
    forge = _forge()
    forge2 = _forge("forged14b_pb")

    def plant_pin(self):
        pin = MappingProxyType(dict(forge.__dict__))
        R._SPEC_PINS[id(forge)] = (weakref.ref(forge), pin)
        forge.__dict__["_pinned"] = pin

    def plant_validating(self):
        R._VALIDATING_SPECS[id(forge2)] = weakref.ref(forge2)

    try:
        _refused("plant14a_pb",
                 _stub("plant14a_pb", init=plant_pin))
        with pytest.raises(AttributeError):
            _ = forge.route
        _refused("plant14b_pb",
                 _stub("plant14b_pb", init=plant_validating))
        with pytest.raises(AttributeError):
            _ = forge2.route
    finally:
        R._SPEC_PINS.pop(id(forge), None)
        R._VALIDATING_SPECS.pop(id(forge2), None)


def test_callback_cannot_plant_declared_vocab():
    def plant(self):
        for key in R._vocabulary_keys("future14_earner"):
            R._DECLARED_VOCAB.setdefault(key, "someone_else14")
        for variant in R._leet_variants("future14_earner"):
            R._DECLARED_SQUASH.setdefault(
                variant, "someone_else14")

    try:
        _refused("plant14c_pb",
                 _stub("plant14c_pb", init=plant))
        # The future honest earner was not poisoned.
        spec = R.PlaybookSpec("future14_earner",
                              _stub("future14_earner"),
                              "H1", R.ROUTE_H1_ROSTER)
        assert spec.name == "future14_earner"
    finally:
        for table in (R._DECLARED_VOCAB, R._DECLARED_SQUASH):
            for key in [k for k, v in table.items()
                        if v == "someone_else14"]:
                del table[key]


def test_callback_cannot_mutate_own_spec_fields():
    def mutate(self):
        for ref in list(R._VALIDATING_SPECS.values()):
            spec = ref()
            if spec is not None and spec.__dict__.get(
                    "name") == "mutown14_pb":
                spec.__dict__["route"] = "native"
                spec.__dict__["native_tf"] = "M5"
                spec.__dict__["management_horizon"] = "swing"
                spec.__dict__["validity_bars"] = 10 ** 9
                spec.__dict__["chart_studies"] = (
                    "bogus_study",)

    _refused("mutown14_pb", _stub("mutown14_pb", init=mutate))
    # Registry specs were not rerouted by the attempt.
    assert R.spec_for("qm_m5").route == R.ROUTE_NATIVE
    assert R.order_route_for("qm_m5") == "qm_m5_native"


def test_generator_cannot_mutate_spec_mid_flatten():
    def gen():
        yield "atr_band"
        for ref in list(R._VALIDATING_SPECS.values()):
            spec = ref()
            if spec is not None:
                spec.__dict__["route"] = "native"

    _refused("gen14_mut_pb", chart_studies=gen())


def test_honest_generator_and_list_dress_stand():
    spec = R.PlaybookSpec(
        "gen14_honest_pb", _stub("gen14_honest_pb"),
        "H1", R.ROUTE_H1_ROSTER,
        chart_studies=(x for x in ["vwap", "atr_band"]),
        clocks=[["context_tf", "H4"],
                ["management_tf", "H4"]])
    assert spec.chart_studies == ("atr_band", "vwap")
    assert spec.clocks == (("context_tf", "H4"),
                           ("management_tf", "H4"))


# -------------------------------------- callback rebinding

def test_callback_cannot_rebind_unpinned_bindings():
    cases = [
        ("Playbook", object), ("HuntingGround", object),
        ("_module_vocab_restore", lambda *a, **k: False),
        ("_module_vocab_snapshot", lambda specs: []),
        ("ROUTE_NATIVE", "h1_roster"),
        ("_POLICY_PARAMS_RAW", {}), ("abc", object),
        ("duplicate_json_keys", lambda text: False),
    ]
    for attr, forged in cases:
        orig = getattr(R, attr, None)
        had = hasattr(R, attr)

        def make(attr=attr, forged=forged):
            def init(self):
                setattr(R, attr, forged)
            return init

        name = "rebind14_" + attr.strip("_").lower()[:12] \
            + "_pb"
        try:
            _refused(name, _stub(name, init=make()))
            assert getattr(R, attr, None) is orig, attr
        finally:
            if had:
                setattr(R, attr, orig)
            elif hasattr(R, attr):
                delattr(R, attr)


def test_callback_cannot_rewrite_spec_class_innards():
    orig_defaults = R.PlaybookSpec.__init__.__defaults__
    orig_eq = R.PlaybookSpec.__eq__
    field = R.PlaybookSpec.__dataclass_fields__[
        "validity_bars"]
    orig_field_default = field.default
    orig_base_desc = Playbook.description

    def swap_defaults(self):
        defaults = list(R.PlaybookSpec.__init__.__defaults__)
        defaults[3] = 99999
        defaults[4] = "market"
        defaults[7] = "swing"
        R.PlaybookSpec.__init__.__defaults__ = tuple(defaults)

    def swap_eq(self):
        R.PlaybookSpec.__eq__ = lambda a, b: True

    def swap_field(self):
        field.default = 99999

    def swap_base(self):
        Playbook.description = "shadow only"

    try:
        _refused("innard14a_pb",
                 _stub("innard14a_pb", init=swap_defaults))
        assert R.PlaybookSpec.__init__.__defaults__ \
            == orig_defaults
        _refused("innard14b_pb",
                 _stub("innard14b_pb", init=swap_eq))
        assert R.PlaybookSpec.__eq__ is orig_eq
        assert R.spec_for("qm_m5") != R.spec_for("qm_d1")
        _refused("innard14c_pb",
                 _stub("innard14c_pb", init=swap_field))
        assert field.default == orig_field_default
        _refused("innard14d_pb",
                 _stub("innard14d_pb", init=swap_base))
        assert Playbook.description == orig_base_desc
        # Later honest defaults are the declared defaults.
        spec = R.PlaybookSpec("innard14_honest_pb",
                              _stub("innard14_honest_pb"),
                              "H1", R.ROUTE_H1_ROSTER)
        assert (spec.validity_bars, spec.entry_thesis,
                spec.management_horizon) == (
                    6, "limit", "intraday")
    finally:
        R.PlaybookSpec.__init__.__defaults__ = orig_defaults
        R.PlaybookSpec.__eq__ = orig_eq
        field.default = orig_field_default
        Playbook.description = orig_base_desc


# -------------------------------------- evil types / exits

def test_evil_exit_is_refusal_not_crash():
    def gen_exit():
        yield "atr_band"
        raise SystemExit(3)

    _refused("exit14a_pb", chart_studies=gen_exit())

    def init_exit(self):
        raise SystemExit(3)

    _refused("exit14b_pb", _stub("exit14b_pb", init=init_exit))

    class Desc:
        def __get__(self, obj, objtype=None):
            raise SystemExit(3)

    _refused("exit14c_pb",
             _stub("exit14c_pb", regime_scope=Desc()))


def test_lying_containers_and_lookup_synonyms():
    class EvilList(list):
        def __iter__(self):
            return iter(["atr_band"])

    class EvilTuple(tuple):
        pass

    _refused("evil14a_pb", chart_studies=EvilList())
    _refused("evil14b_pb",
             chart_studies=EvilTuple(("atr_band",)))
    _refused("evil14c_pb", chart_studies={"atr_band": 1})
    _refused("evil14d_pb", chart_studies="atr_band")
    for name in ("QM_M5", "qm-m5", "qm m5", "qm_m5 ",
                 "qm_m5_native", "ladder_v1", b"qm_m5", None,
                 42):
        assert R.spec_for(name) is None, name
        assert R.order_route_for(name) is None, name
        assert R.decay_exempt(name) is False, name
        assert R.native_tf_of(name) is None, name
        assert R.trigger_tf_of(name) is None, name
    # Forged authority synonyms reach no ladder/scalp policy.
    assert R.management_policy_for("qm_m5_native")[0] \
        == "standard_v1"
    assert R.management_policy_for("ladder_v1")[0] \
        == "standard_v1"
    assert R.management_horizon_for("hot-scalp") \
        == "intraday"
    with pytest.raises(ValueError):
        R.management_policy_for_horizon("Scalp")
    assert R.policy_params_for("standard_v1 ") == {}
    params = R.policy_params_for("standard_v1")
    params["profile_style"] = "forged"
    assert R.policy_params_for(
        "standard_v1")["profile_style"] == "trend"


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
        assert R.native_tf_of(spec.name) == spec.native_tf
        assert R.trigger_tf_of(spec.name) == (
            spec.trigger_tf or spec.native_tf)
        assert R.management_horizon_for(spec.name) == \
            spec.management_horizon
        assert R.decay_exempt(spec.name) is (
            spec.route == R.ROUTE_NATIVE)
        # Every honest registry name/description survives
        # the new folding (session_*/token_count pins).
        assert R._clean_text(
            spec.playbook_class.description, limit=4000), \
            spec.name
        assert R._clean_text(
            spec.playbook_class.context_description,
            limit=4000), spec.name
        assert not R._phrase_dissent(spec.name), spec.name
    assert R.order_route_for("hot_scalp") == \
        "hot_scalp_promotion"
    assert R.management_policy_for("qm_m5")[0] == "ladder_v1"
    assert R.decay_exempt("qm_m5") is True
    for text in ("this playbook is not disabled",
                 "shadow probe sequence at the level",
                 "session_opening_breakout token_count=42",
                 "owner method shape, live on demo"):
        assert R._clean_text(text, limit=4000), text
