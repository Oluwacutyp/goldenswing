"""Census round12 slice A: registry/routes degenerate audit.

Beyond round11 (plain-English expansions, wrapper twins,
type dress, credential dress, shared-state callback
mutation): plain-English PHRASE dissent beside exact facts
(a live spec whose prose says "this playbook is disabled"
/ "shadow only" / "do not route", and a kill entry wearing
the same phrase — negations stand, "not disabled" stays
live), affix/currency twins (usd_qm_m5, qm_m5_xau,
qm_m5_2, entry2-style digit stems) declaring and killing
nothing, generator/set/container dress dropping dissent
(kill entries, hunting-ground exclusions, measured
outcomes) or judged by iteration order, callback
clearing/rebinding of the registry/kill/contextmap
vocabularies mid-check minting twins and routes, plain-
phrase secrets (recovery/seed phrase words, passcode/otp/
cvv/iban with bare values) leaking through registry
prose, and huge-int crashes.  Composed: the honest 139
stay intact, every twin routes to nobody and kills its
playbook, honest counter/session/margin facts stand.
"""
from types import SimpleNamespace

import pandas as pd
import pytest

from goldenswing import contextmap as C
from goldenswing.contextmap import DIMENSIONS, HuntingGround
from goldenswing.execution import mt5_config as MC
from goldenswing.execution import playbook_registry as R
from goldenswing.execution.mt5_config import _clean, _kill_names
from goldenswing.playbooks.base import EngineContext, Playbook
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
    return type("Stub12_" + name, (Playbook,), body)


def _ctx():
    return EngineContext(
        df=pd.DataFrame({c: [2000.0] for c in
                         ("open", "high", "low", "close")}),
        states=[SimpleNamespace(
            trend="up", bias=1,
            pools=[SimpleNamespace(price=1990.0)])],
        years=1.0, instrument="XAUUSD")


def _sig():
    return SimpleNamespace(
        direction=1, index=0, entry_ref=2000.0,
        invalidation=1990.0, broker_stop=0.0,
        targets=[2010.0], kind="k", score=50.0, atr=1.0,
        timestamp=None, entry_zone=None, factors=None,
        live_context={"entry": 2000.0}, sweep_index=None)


# Affix/currency twin -> the playbook it respells.
_TWINS = {
    "usd_qm_m5": "qm_m5",
    "qm_m5_xau": "qm_m5",
    "qm_m5_usd": "qm_m5",
    "gold_qm_m5": "qm_m5",
    "xauusd_qm_m5": "qm_m5",
    "qm_m5_2": "qm_m5",
    "qm_m5_v2": "qm_m5",
    "qm_m52": "qm_m5",
    "qm_m5_copy": "qm_m5",
    "sweep_reversal2": "sweep_reversal",
    "sweep_reversal_2": "sweep_reversal",
    "eur_sweep_reversal": "sweep_reversal",
    "sweep_reversal_gold": "sweep_reversal",
    "usd_hot_scalp": None,
    "hot_scalp_2": None,
    "arrival_zone_xau": None,
    "entry2": None,
}


def test_affix_currency_twins_refused_and_kill():
    for nm, kills in _TWINS.items():
        with pytest.raises(ValueError):
            R.PlaybookSpec(nm, _stub(nm), "H1",
                           R.ROUTE_H1_ROSTER)
        assert R.spec_for(nm) is None, nm
        assert R.order_route_for(nm) is None, nm
        if kills is not None:
            assert _kill_names(nm) == (kills,), nm
    # Currency/affix dress on a genuinely new shape is
    # still an additive earner, and an affixed variant
    # (qm_m5_hier) keeps its own identity.
    spec = R.PlaybookSpec("usd_index_breakout12",
                          _stub("usd_index_breakout12"),
                          "H1", R.ROUTE_H1_ROSTER)
    assert spec.name == "usd_index_breakout12"
    assert _kill_names("qm_m5_hier") == ("qm_m5_hier",)
    assert _kill_names("rsi_50_hier_m1") == \
        ("rsi_50_hier_m1",)


def test_phrase_dissent_prose_refused_negation_stands():
    for text in (
            "this playbook is disabled",
            "shadow only",
            "shadow only, never orders",
            "not allowed to trade",
            "do not route this playbook",
            "do not trade this setup",
            "disabled playbook",
            "trading disabled for this playbook",
            "this playbook is not live"):
        with pytest.raises(ValueError):
            R.PlaybookSpec(
                "phrase12_pb",
                _stub("phrase12_pb", description=text),
                "H1", R.ROUTE_H1_ROSTER)
        with pytest.raises(ValueError):
            R.PlaybookSpec(
                "phrase12_pb",
                _stub("phrase12_pb",
                      context_description=text),
                "H1", R.ROUTE_H1_ROSTER)
    with pytest.raises(ValueError):
        R.PlaybookSpec(
            "phrase12_pb", _stub("phrase12_pb"), "H1",
            R.ROUTE_H1_ROSTER,
            flip_premise="this playbook is disabled")
    # Negations stand: not-disabled is live, and honest
    # shadow-probe prose (the registered families' own
    # words) is not dissent.
    for text in (
            "this playbook is not disabled",
            "never disabled, live on demo",
            "not shadow only, live on demo",
            "no shadow tier, live on demo",
            "shadow probe sequence at the level",
            "fires when the killzone is off"):
        spec = R.PlaybookSpec(
            "phrase12_pb",
            _stub("phrase12_pb", description=text),
            "H1", R.ROUTE_H1_ROSTER)
        assert spec.name == "phrase12_pb", text


def test_kill_phrase_and_container_dress():
    for entry in (
            "qm_m5 is disabled",
            "disable qm_m5",
            "qm_m5 shadow only",
            "do not route qm_m5",
            "qm_m5 not allowed to trade",
            "qm_m5: disabled",
            "disabled: qm_m5",
            "quasimodo_m5 is disabled",
            "usd_qm_m5 is disabled"):
        assert _kill_names(entry) == ("qm_m5",), entry
    # Negated dissent kills nobody.
    for entry in (
            "qm_m5 is not disabled",
            "qm_m5 not shadow only",
            "never disable qm_m5",
            "qm_m5 is live"):
        assert _kill_names(entry) == (), entry
    cleaned = _clean({"disabled_playbooks":
                      ["qm_m5 is disabled"]})
    assert cleaned["disabled_playbooks"] == ["qm_m5"]
    cleaned = _clean({"disabled_playbooks":
                      ["qm_m5 is not disabled"]})
    assert cleaned["disabled_playbooks"] == []
    # Container dress flattens bounded, order-free.
    for entry in (
            {"qm_m5", "sweep_reversal"},
            frozenset({"qm_m5"}),
            ["qm_m5"],
            ("qm_m5",),
            [["qm_m5"], {"sweep_reversal"}],
            {"qm_m5": True},
            (x for x in ["qm_m5", "sweep_reversal"])):
        killed = _kill_names(entry)
        assert "qm_m5" in killed, entry
        assert list(killed) == sorted(
            killed, key=R.PLAYBOOK_NAMES.index), entry
    assert _kill_names({"qm_m5", "sweep_reversal"}) == \
        _kill_names({"sweep_reversal", "qm_m5"})
    # Overflow / unreadable container fails closed: a
    # kill beyond the scan cannot be proven absent.
    assert set(_kill_names(x for x in range(300))) == \
        set(R.PLAYBOOK_NAMES)
    assert set(_kill_names(
        [[[[[["qm_m5"]]]]]])) == set(R.PLAYBOOK_NAMES)

    def _boom():
        yield "qm_m5"
        raise RuntimeError("boom")

    assert set(_kill_names(_boom())) == \
        set(R.PLAYBOOK_NAMES)


def test_container_dress_contextmap_and_spec():
    # Exclusions are dissent: set/generator dress must
    # not drop them on restore or persist.
    for raw in ({"session:london"},
                frozenset({"session:london"}),
                (x for x in ["session:london"]),
                ["session:london"]):
        hg = HuntingGround.from_dict(
            {"excluded": raw, "bonuses": {}})
        assert hg.excluded == {("session", "london")}, raw
    hg = HuntingGround(
        excluded=(x for x in [("session", "london")]),
        bonuses={})
    assert hg.to_dict()["excluded"] == ["session:london"]
    hg = HuntingGround(
        excluded={("session", "london")},
        bonuses={(("session", "london")): 2.0})
    assert hg.to_dict()["bonuses"] == {"session:london": 2.0}
    # Measured outcomes in generator dress still measure.
    states = [SimpleNamespace(session="london")
              for _ in range(30)]
    outcomes = [SimpleNamespace(
        signal=SimpleNamespace(index=i, direction=1),
        r_net=1.0, entry_index=i, exit_index=i)
        for i in range(30)]
    measured = C.measure_map(
        (o for o in outcomes), (s for s in states))
    assert measured["session"]["london"]["n"] == 30
    assert C.context_levels(
        (s for s in states), 0, 1)["session"] == "london"
    # Spec container dress flattens deterministically;
    # overflow refuses instead of truncating.
    spec = R.PlaybookSpec(
        "container12_pb", _stub("container12_pb"), "H1",
        R.ROUTE_H1_ROSTER,
        chart_studies={"bollinger", "atr_band"},
        clocks={("context_tf", "H4")})
    assert spec.chart_studies == ("atr_band", "bollinger")
    assert spec.clocks == (("context_tf", "H4"),)
    spec = R.PlaybookSpec(
        "container12_pb", _stub("container12_pb"), "H1",
        R.ROUTE_H1_ROSTER,
        chart_studies=(x for x in ["atr_band"]),
        clocks=(x for x in [("context_tf", "H4")]))
    assert spec.chart_studies == ("atr_band",)
    assert spec.clocks == (("context_tf", "H4"),)
    with pytest.raises(ValueError):
        R.PlaybookSpec(
            "container12_pb", _stub("container12_pb"),
            "H1", R.ROUTE_H1_ROSTER,
            chart_studies=(x for x in ["atr_band"] * 200))


def test_callback_vocab_clearing_restored_and_refused():
    synonyms = dict(R._SYNONYM_TOKENS)
    declared = dict(R._DECLARED_VOCAB)
    dimensions = dict(DIMENSIONS)

    # Construction callback clearing the vocabularies
    # must not mint the twin it respells.
    class EvilInit(Playbook):
        name = "quasimodo_m5"
        live = True
        description = "d"
        context_description = "c"
        regime_scope = "both"
        session_scope = "any"
        live_threshold = 0.0

        def __init__(self):
            R._SYNONYM_TOKENS.clear()
            R._DECLARED_VOCAB.clear()
            R._DECLARED_SQUASH.clear()

        def candidates(self, ctx):
            return []

        def check_live_signal(self, s, ctx, context=None):
            return True, ""

    with pytest.raises(ValueError):
        R.PlaybookSpec("quasimodo_m5", EvilInit, "H1",
                       R.ROUTE_H1_ROSTER)
    assert R._SYNONYM_TOKENS == synonyms
    assert R._DECLARED_VOCAB == declared

    # Construction callback planting a fake declared
    # entry for its own twin keys is the same mint.
    class PlantInit(Playbook):
        name = "qm_m5_playbook"
        live = True
        description = "d"
        context_description = "c"
        regime_scope = "both"
        session_scope = "any"
        live_threshold = 0.0

        def __init__(self):
            for key in R._vocabulary_keys(self.name):
                R._DECLARED_VOCAB[key] = self.name

        def candidates(self, ctx):
            return []

        def check_live_signal(self, s, ctx, context=None):
            return True, ""

    with pytest.raises(ValueError):
        R.PlaybookSpec("qm_m5_playbook", PlantInit, "H1",
                       R.ROUTE_H1_ROSTER)
    assert R._DECLARED_VOCAB == declared

    # A check body clearing the kill index / dimensions /
    # declared vocabulary approves nothing and leaves
    # every vocabulary intact for the next playbook.
    def mut_check(self, s, ctx, context=None):
        MC._KILL_BY_VOCAB.clear()
        MC._KILL_BY_SQUASH.clear()
        DIMENSIONS.clear()
        R._DECLARED_VOCAB.clear()
        return True, ""

    verdict, _reason = _stub(
        "cb12_check_pb",
        check_live_signal=mut_check)().check_live_signal(
            _sig(), _ctx())
    assert verdict is False
    assert _kill_names("quasimodo_m5") == ("qm_m5",)
    assert DIMENSIONS == dimensions
    assert R._DECLARED_VOCAB == declared

    # A scan body rebinding a registry helper drops its
    # emission and the helper is restored.
    original = R._vocabulary_keys

    def mut_candidates(self, ctx):
        R._vocabulary_keys = lambda n: frozenset()
        return []

    inst = _stub("cb12_cand_pb",
                 candidates=mut_candidates)()
    assert inst.candidates(_ctx()) == []
    assert inst.last_error
    assert R._vocabulary_keys is original

    # Honest scan/check over the same seams still passes.
    assert _stub("cb12_honest_pb")().candidates(_ctx()) == []
    verdict, _reason = _stub(
        "cb12_honest2_pb")().check_live_signal(
            _sig(), _ctx())
    assert verdict is True


def test_plain_phrase_secrets_and_honest_pins():
    for text in (
            "recovery phrase alpha bravo charlie",
            "seed phrase alpha bravo",
            "the iban DE89370400440532013000",
            "card cvv 123",
            "otp 123456",
            "passcode 1234",
            "pin 1234"):
        assert secret_shaped(text), text
        with pytest.raises(ValueError):
            R.PlaybookSpec(
                "secret12_pb",
                _stub("secret12_pb", description=text),
                "H1", R.ROUTE_H1_ROSTER)
    # Honest pins stand: counters, session/margin/
    # currency/stop facts are not credentials.
    assert secret_free_facts({
        "token_count": 42, "fencing_token": 7,
        "session_open": "london", "session_id_count": 3,
        "pin_bar": True, "sweep_index": 3,
        "planned_targets": [2010.0], "margin_used": 10.0,
        "currency_pair": "XAUUSD", "stop_loss": 1990.0})
    assert not secret_shaped("token_count=42")
    assert not secret_shaped("pin bar at support")
    # A fencing token wearing a string value is still
    # credential material, not a counter.
    assert not secret_free_facts(
        {"fencing_token": "deadbeefcafe1234"})
    assert not secret_free_facts(
        {"recovery_phrase": "alpha bravo"})


def test_huge_int_fail_closed():
    # A huge cell count crashed derive with OverflowError
    # instead of refusing the cell.
    hg = C.derive_hunting_ground(
        {"session": {"london": {
            "n": 10 ** 400, "avg_r": 1.0,
            "half1_n": 10 ** 400, "half2_n": 0,
            "half1_avg_r": 1.0, "half2_avg_r": None}}},
        0.0)
    assert hg.excluded == set() and hg.bonuses == {}
    assert C.context_levels([], 10 ** 400, 1) == {}
    assert _kill_names(10 ** 10000) == ()
    assert _kill_names([10 ** 10000, "qm_m5"]) == ("qm_m5",)
    with pytest.raises(ValueError):
        R.PlaybookSpec(
            "huge12_pb", _stub("huge12_pb"), "H1",
            R.ROUTE_H1_ROSTER,
            clocks=tuple(("context_tf", "H4")
                         for _ in range(10000)))


def test_composed_registry_intact():
    assert len(R.PLAYBOOK_REGISTRY) == 139
    assert len(set(R.PLAYBOOK_NAMES)) == 139
    assert R.MANAGEABLE_NAMES == R.PLAYBOOK_NAMES
    for spec in R.PLAYBOOK_REGISTRY:
        assert R.spec_for(spec.name) is spec
        assert _kill_names(spec.name) == (spec.name,)
        assert R.order_route_for(spec.name) is not None
    assert R.order_route_for("qm_m5") == "qm_m5_native"
    assert R.order_route_for("hot_scalp") == \
        "hot_scalp_promotion"
    assert R.management_policy_for("qm_m5")[0] == "ladder_v1"
    assert R.decay_exempt("qm_m5") is True
