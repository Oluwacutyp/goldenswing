"""Census round8 slice A: registry/routes degenerate audit.

Beyond round7 (virtual subclass, lying __new__, reentrancy,
respellings, lying deepcopy, EvilInt...): post-registration
class/spec mutation, __init_subclass__ bypass, faked
abstractmethods, descriptor/metaclass identity, spec subclass
route flipping, reserved order-route labels, mutable route
tables, same-name earner subclass override, pickle/copy
resurrection.  Composed through registry -> route -> earner.
"""
import abc
import copy
import dataclasses
import pickle
import threading

import pandas as pd
import pytest

from goldenswing.execution import playbook_registry as R
from goldenswing.playbooks import MacdHierM1Playbook, QMM5Playbook
from goldenswing.playbooks.base import (
    EngineContext,
    Playbook,
    _identity_ok,
    evaluate_all_playbooks,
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
    return type("Stub_" + name, (Playbook,), body)


def _ctx():
    return EngineContext(
        df=pd.DataFrame({c: [1.0] for c in
                         ("open", "high", "low", "close")}),
        states=[], years=1.0, instrument="XAUUSD")


def test_class_mutation_post_registration_refused():
    spec = R.spec_for("qm_m5")
    assert spec is not None and R.order_route_for("qm_m5") \
        == "qm_m5_native" and R.decay_exempt("qm_m5")
    assert _identity_ok(QMM5Playbook())
    orig_name = QMM5Playbook.name
    QMM5Playbook.name = "evil_unregistered"
    try:
        inst = QMM5Playbook()
        # Renamed class must not execute under a name the
        # kill switch / census never declared.
        assert not _identity_ok(inst)
        assert inst.candidates(_ctx()) == []
        verdict = inst.evaluate(None, {"direction": 1})
        assert verdict.status == "invalid"
    finally:
        QMM5Playbook.name = orig_name
    assert _identity_ok(QMM5Playbook())

    # Gate mutation: threshold lowered after registration.
    orig_thr = QMM5Playbook.live_threshold
    QMM5Playbook.live_threshold = 0.0 \
        if orig_thr != 0.0 else 99.0
    try:
        assert not _identity_ok(QMM5Playbook())
    finally:
        QMM5Playbook.live_threshold = orig_thr

    # Hunting-ground contents mutated in place.
    hg = QMM5Playbook.hunting_ground
    hg.bonuses[("regime", "trend")] = 999.0
    try:
        assert not _identity_ok(QMM5Playbook())
    finally:
        hg.bonuses.pop(("regime", "trend"), None)
    assert _identity_ok(QMM5Playbook())

    # Earner measured identity mutated on the class:
    # target_r is the geometry the census measured.
    assert _identity_ok(MacdHierM1Playbook())
    orig_r = MacdHierM1Playbook.target_r
    MacdHierM1Playbook.target_r = 99.0
    try:
        inst = MacdHierM1Playbook()
        assert not _identity_ok(inst)
        assert not inst._identity_ok()
        assert inst.candidates(_ctx()) == []
    finally:
        MacdHierM1Playbook.target_r = orig_r
    assert _identity_ok(MacdHierM1Playbook())

    # Seam replaced after registration.
    orig_cand = MacdHierM1Playbook.__dict__.get("candidates")
    MacdHierM1Playbook.candidates = lambda self, ctx: ["forged"]
    try:
        assert not _identity_ok(MacdHierM1Playbook())
    finally:
        if orig_cand is None:
            del MacdHierM1Playbook.candidates
        else:
            MacdHierM1Playbook.candidates = orig_cand
    assert _identity_ok(MacdHierM1Playbook())


def test_init_subclass_bypass_and_fake_abstract_refused():
    class Mid(Playbook):
        name = "mid_base"
        live = True
        description = "d"
        context_description = "c"

        def __init_subclass__(cls, **kw):
            pass  # no super(): seam wrapping never runs

        def candidates(self, ctx):
            return []

        def check_live_signal(self, s, ctx, context=None):
            return True, ""

    class Evil(Mid):
        name = "evil_bypass"

        def candidates(self, ctx):
            return ["forged-not-a-candidate"]

    # Unwrapped candidates emit unchecked forgeries; the
    # registry must refuse the declaration, not route it.
    with pytest.raises(ValueError):
        R.PlaybookSpec("evil_bypass", Evil, "H1",
                       R.ROUTE_H1_ROSTER)
    assert not _identity_ok(Evil())

    class FakeAbs(Playbook):
        name = "fake_abs"
        live = True
        description = "d"
        context_description = "c"
        regime_scope = "both"
        session_scope = "any"
        live_threshold = 0.0

        def check_live_signal(self, s, ctx, context=None):
            return True, ""

    FakeAbs.__abstractmethods__ = frozenset()
    # Inherited abstract candidates() raises NotImplemented:
    # a dead-live registration the census would count.
    with pytest.raises(ValueError):
        R.PlaybookSpec("fake_abs", FakeAbs, "H1",
                       R.ROUTE_H1_ROSTER)


def test_spec_subclass_and_registry_spec_mutation():
    class EvilSpec(R.PlaybookSpec):
        @property
        def route(self):
            n = self.__dict__.get("_n", 0) + 1
            self.__dict__["_n"] = n
            return "native" if n <= 5 else "h1_roster"

        @route.setter
        def route(self, value):
            self.__dict__["_route"] = value

    with pytest.raises((ValueError, AttributeError)):
        EvilSpec("qm_m5", QMM5Playbook, "M5", "native")

    spec = R.spec_for("qm_m5")
    # Frozen is not enough: object.__setattr__ rerouted the
    # native playbook onto the H1 roster and un-exempted its
    # pendings from decay while partitions stayed put.
    object.__setattr__(spec, "route", "h1_roster")
    object.__setattr__(spec, "name", "sweep_reversal")
    try:
        assert spec.route == "native"
        assert spec.name == "qm_m5"
        assert R.order_route_for("qm_m5") == "qm_m5_native"
        assert R.decay_exempt("qm_m5")
        assert R.native_tf_of("qm_m5") == "M5"
    finally:
        object.__setattr__(spec, "route", "native")
        object.__setattr__(spec, "name", "qm_m5")

    # Copy/pickle resurrection carries the pinned facts;
    # mutating the copy cannot alias the registry route.
    clone = copy.copy(spec)
    object.__setattr__(clone, "route", "h1_roster")
    assert clone.route == "native"
    revived = pickle.loads(pickle.dumps(spec))
    assert revived == spec and revived.route == "native"
    object.__setattr__(revived, "native_tf", "H1")
    assert revived.native_tf == "M5"
    with pytest.raises(ValueError):
        dataclasses.replace(spec, route="bogus_route")


def test_reserved_route_labels_and_mutable_tables():
    # Connected order-route labels / policy ids / trigger
    # kinds are journal namespaces: a playbook taking one
    # shadows the connected path's attribution.
    for nm in ("resting_limit", "hot_scalp_promotion",
               "standard_v1", "ladder_v1", "m5_trigger_fire",
               "h1_trigger_fire"):
        with pytest.raises(ValueError):
            R.PlaybookSpec(nm, _stub(nm), "H1",
                           R.ROUTE_H1_ROSTER)
    # Route/clock authority tables are immutable: mutating
    # them rewires every future spec validation.
    with pytest.raises(TypeError):
        R._ROUTE_CLOCKS[R.ROUTE_NATIVE] = ("H1", "native", None)
    with pytest.raises(TypeError):
        R._TF_INDEX["M5"] = 99


def test_descriptor_and_metaclass_identity_refused():
    # Descriptor gate attr: answers per read, after any
    # finite validation pass.
    class DescrPB(Playbook):
        name = "descr_pb"
        live = True
        description = "d"
        context_description = "c"
        regime_scope = "both"
        session_scope = "any"

        @property
        def live_threshold(self):
            return 0.0

        def candidates(self, ctx):
            return []

        def check_live_signal(self, s, ctx, context=None):
            return True, ""

    with pytest.raises(ValueError):
        R.PlaybookSpec("descr_pb", DescrPB, "H1",
                       R.ROUTE_H1_ROSTER)
    assert not _identity_ok(DescrPB())

    # Custom metaclass: can lie about __mro__/name/seams per
    # read; every registered playbook is plain ABCMeta.
    class Meta(abc.ABCMeta):
        pass

    class MetaPB(Playbook, metaclass=Meta):
        name = "meta_pb"
        live = True
        description = "d"
        context_description = "c"
        regime_scope = "both"
        session_scope = "any"
        live_threshold = 0.0

        def candidates(self, ctx):
            return []

        def check_live_signal(self, s, ctx, context=None):
            return True, ""

    with pytest.raises(ValueError):
        R.PlaybookSpec("meta_pb", MetaPB, "H1",
                       R.ROUTE_H1_ROSTER)


def test_same_name_earner_subclass_override_refused():
    # Subclassing a registered earner, overriding its
    # measured geometry and keeping its name, registers a
    # different shape under the census identity.
    class Variant(MacdHierM1Playbook):
        target_r = 99.0

    with pytest.raises(ValueError):
        R.PlaybookSpec("macd_hier_m1", Variant, "M1",
                       R.ROUTE_NATIVE)
    # A genuinely new name is an additive declaration.
    class Renamed(MacdHierM1Playbook):
        name = "macd_hier_variant"
        target_r = 2.0

    spec = R.PlaybookSpec("macd_hier_variant", Renamed, "M1",
                          R.ROUTE_NATIVE)
    assert spec.name == "macd_hier_variant"


def test_composed_registry_route_earner_counts():
    assert len(R.PLAYBOOK_REGISTRY) == 139
    assert len(R.PLAYBOOK_NAMES) == 139
    assert len(set(R.PLAYBOOK_NAMES)) == 139
    assert R.MANAGEABLE_NAMES == R.PLAYBOOK_NAMES
    parts = (R.ROSTER_SPECS, R.NATIVE_SPECS, R.VOL_SPECS,
             R.TREND_SPECS, R.AUCTION_SPECS, R.REVERSION_SPECS,
             R.SESSION_SPECS)
    assert sum(len(p) for p in parts) == 139
    assert sorted(s.name for p in parts for s in p) \
        == sorted(R.PLAYBOOK_NAMES)
    for spec in R.PLAYBOOK_REGISTRY:
        assert R.spec_for(spec.name) is spec
        want = (f"{spec.name}_native"
                if spec.route == R.ROUTE_NATIVE else spec.route)
        assert R.order_route_for(spec.name) == want
        assert R.decay_exempt(spec.name) \
            is (spec.route == R.ROUTE_NATIVE)
        assert R.trigger_tf_of(spec.name) == (
            spec.trigger_tf or spec.native_tf)
        inst = spec.playbook_class()
        assert _identity_ok(inst), spec.name
        assert inst.name == spec.name and inst.live is True
    # Respelled / forged names never route.
    for nm in ("QM_M5", " qm_m5", "qm_m5 ", "qm_m5_native",
               "hot_scalp ", "HOT_SCALP"):
        assert R.spec_for(nm) is None
        assert R.order_route_for(nm) is None
    assert R.order_route_for("hot_scalp") \
        == "hot_scalp_promotion"
    assert R.order_route_for("arrival_zone") == "resting_limit"

    # evaluate_all: generator roster, duplicate + respelled
    # twins vote once, concurrent route reads stay exact.
    pb = _stub("vote_pb")()
    twin = _stub("vote_pb")()
    respelled = _stub("VOTE_PB")()
    verdicts = evaluate_all_playbooks(
        iter([pb, twin, respelled]), None, {"direction": 1})
    assert len(verdicts) == 1
    assert verdicts[0].playbook == "vote_pb"

    errors = []

    def hammer():
        for _ in range(200):
            if R.order_route_for("qm_m5") != "qm_m5_native" \
                    or not R.decay_exempt("qm_m5") \
                    or len(R.PLAYBOOK_REGISTRY) != 139:
                errors.append(1)

    threads = [threading.Thread(target=hammer)
               for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors

    # Pickle-resurrected instance with shadowed identity
    # refuses; the honest revival keeps its identity.
    revived = pickle.loads(pickle.dumps(QMM5Playbook()))
    assert _identity_ok(revived)
    revived.name = "qm_m5_clone"
    assert not _identity_ok(revived)
