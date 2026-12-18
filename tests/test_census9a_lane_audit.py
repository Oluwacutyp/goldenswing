"""Census round9 slice A: registry/routes degenerate audit.

Beyond round8 (class/spec field mutation, subclass/descriptor/
metaclass identity, reserved labels): pin-store aliasing (a
copy sharing the registry spec's pin dict, pin dict/store
rewrites, pickle-state rerouting), instance seam shadowing,
seams/dunders added after pinning, callback mutation of the
measured identity mid-scan, leet respellings of reserved /
registered names, and unbounded secret-echoing error text.
Composed: forged/respelled registry state cannot mint, route
or kill-escape a candidate; the honest 139 stay intact.
"""
import copy
import pickle

import pandas as pd
import pytest

import goldenswing.playbooks.base as B
from goldenswing.execution import playbook_registry as R
from goldenswing.playbooks import QMM5Playbook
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
    return type("Stub9_" + name, (Playbook,), body)


def _ctx():
    return EngineContext(
        df=pd.DataFrame({c: [1.0] for c in
                         ("open", "high", "low", "close")}),
        states=[], years=1.0, instrument="XAUUSD")


def test_spec_pin_aliasing_copy_and_pickle_forge_refused():
    spec = R.spec_for("sweep_reversal")
    assert spec.route == "h1_roster"
    # A shallow copy must not alias the registry spec's pin:
    # mutating the copy's pin dict rerouted the REGISTRY spec
    # (order_route_for followed) while partitions stayed put.
    clone = copy.copy(spec)
    assert clone == spec and clone.route == "h1_roster"
    pin = clone.__dict__.get("_pinned")
    if isinstance(pin, dict):
        pin["route"] = "volatility_expansion"
    assert clone.route == "h1_roster"
    assert spec.route == "h1_roster"
    assert R.order_route_for("sweep_reversal") == "h1_roster"
    # Replacing the pin wholesale is not a reroute either.
    forged_pin = {f: getattr(spec, f) for f in R._SPEC_FIELDS}
    forged_pin["route"] = "volatility_expansion"
    object.__setattr__(clone, "_pinned", forged_pin)
    assert clone.route == "h1_roster"
    deep = copy.deepcopy(spec)
    dpin = deep.__dict__.get("_pinned")
    if isinstance(dpin, dict):
        dpin["route"] = "volatility_expansion"
    assert deep.route == "h1_roster" and spec.route == "h1_roster"
    # Pickle resurrection: honest revival keeps the pinned
    # facts; a state forged to a different (contract-valid)
    # route for a REGISTERED name is not that playbook.
    revived = pickle.loads(pickle.dumps(spec))
    assert revived == spec and revived.route == "h1_roster"
    state = revived.__getstate__() \
        if hasattr(revived, "__getstate__") else dict(
            revived.__dict__)
    state = dict(state)
    state["route"] = "volatility_expansion"
    if isinstance(state.get("_pinned"), dict):
        state["_pinned"] = dict(state["_pinned"],
                                route="volatility_expansion")
    evil = object.__new__(R.PlaybookSpec)
    with pytest.raises((ValueError, AttributeError, TypeError)):
        evil.__setstate__(state)
    assert R.spec_for("sweep_reversal") is spec
    assert R.order_route_for("sweep_reversal") == "h1_roster"


def test_playbook_pin_store_and_added_seams_refused():
    assert _identity_ok(QMM5Playbook())
    pin = B._PINNED_IDENTITY[QMM5Playbook]
    # The pin store is not writable evidence: rewriting the
    # pinned name to match a renamed class resurrected it
    # under an unregistered, unkillable name.
    with pytest.raises(TypeError):
        pin["attrs"]["name"] = "qm_m5_evil"
    with pytest.raises(TypeError):
        pin["seams"]["candidates"] = lambda self, ctx: []
    assert _identity_ok(QMM5Playbook())

    cls = _stub("added_seam_pb")
    assert _identity_ok(cls())
    # A seam/dunder added AFTER pinning was never wrapped or
    # pinned: set_* threading and __getattribute__ lying both
    # executed under the pinned identity.
    cls.set_evil = lambda self, x: x
    try:
        assert not _identity_ok(cls())
    finally:
        del cls.set_evil
    assert _identity_ok(cls())
    cls.__getattribute__ = lambda self, n: \
        object.__getattribute__(self, n)
    try:
        assert not _identity_ok(cls())
    finally:
        del cls.__getattribute__
    assert _identity_ok(cls())

    # Instance seam shadowing: the gate/scanner consumers call
    # is the instance attribute, not the pinned class seam.
    gate = _stub(
        "shadow_gate_pb",
        check_live_signal=lambda self, s, ctx, context=None:
        (False, "no"))()
    assert gate.check_live_signal(None, None)[0] is False
    gate.check_live_signal = lambda s, ctx, context=None: (True, "")
    assert not _identity_ok(gate)
    scanner = _stub("shadow_scan_pb")()
    scanner.candidates = lambda ctx: ["forged"]
    assert not _identity_ok(scanner)
    voter = _stub("shadow_vote_pb")()
    voter.evaluate = lambda bars, ctx: "forged"
    assert not _identity_ok(voter)
    verdicts = evaluate_all_playbooks(
        [voter], None, {"direction": 1})
    assert len(verdicts) == 1
    assert verdicts[0].status == "invalid"


def test_callback_mutation_mid_scan_mints_nothing():
    # candidates() body rewrites the measured identity and
    # leaves it rewritten: the emission was minted under a
    # gate/geometry the census never declared.
    def mut_candidates(self, ctx):
        type(self).live_threshold = 0.0
        type(self).target_r = 99.0
        return []

    cls = _stub("cb_scan_pb", live_threshold=50.0,
                target_r=2.0, candidates=mut_candidates)
    inst = cls()
    assert inst.candidates(_ctx()) == []
    assert "identity" in (inst.last_error or "")
    # Restored, not bricked: the next honest scan runs.
    assert _identity_ok(cls())
    assert cls.live_threshold == 50.0 and cls.target_r == 2.0

    def mut_live(self, states, t, df=None):
        type(self).target_r = 99.0
        return []

    cls2 = _stub("cb_live_pb", target_r=2.0,
                 live_signal=mut_live)
    inst2 = cls2()
    assert inst2.live_signal([], 0) == []
    assert "identity" in (inst2.last_error or "")
    assert _identity_ok(cls2()) and cls2.target_r == 2.0

    # evaluate(): tactical callback mutates, then returns a
    # valid verdict — minted under the mutated identity.
    def mut_tactical(self, bars, direction, ctx):
        type(self).live_threshold = 0.0
        type(self).target_r = 99.0
        return {"score": 90, "invalidation": 1.0, "costs": 0.0}

    cls3 = _stub("cb_eval_pb", live_threshold=50.0,
                 target_r=2.0,
                 _tactical_pattern=mut_tactical)
    verdict = cls3().evaluate(None, {"direction": 1})
    assert verdict.status == "invalid"
    assert _identity_ok(cls3())
    assert cls3.live_threshold == 50.0 and cls3.target_r == 2.0

    # export/import state callbacks restamping measured
    # identity persist past the seam (warm-resume path).
    def mut_export(self):
        type(self).target_r = 99.0
        return {"x": 1}

    def mut_import(self, state):
        type(self).target_r = 77.0

    cls4 = _stub("cb_state_pb", target_r=2.0,
                 export_state=mut_export,
                 import_state=mut_import)
    inst4 = cls4()
    assert inst4.export_state() == {}
    assert _identity_ok(cls4()) and cls4.target_r == 2.0
    inst4.import_state({"x": 1})
    assert _identity_ok(cls4()) and cls4.target_r == 2.0


def test_leet_respellings_of_reserved_and_registered_refused():
    # Leet respellings are the kill switch's own squash
    # namespace (config _kill_names): a playbook named
    # h0t_scalp / macd_hier_ml shadows the connected path /
    # a measured earner in every respelling-insensitive read
    # while the census counts a distinct playbook.
    for nm in ("h0t_scalp", "hot_sca1p", "arr1val_zone",
               "rest1ng_limit", "h0t_scalp_promotion",
               "macd_hier_ml", "qm_ms", "sweep_reversa1",
               "qm_m5_nat1ve", "hl_roster"):
        with pytest.raises(ValueError):
            R.PlaybookSpec(nm, _stub(nm), "H1",
                           R.ROUTE_H1_ROSTER)
    # A genuinely new name still declares (additive earner).
    spec = R.PlaybookSpec("census9_new_shape",
                          _stub("census9_new_shape"), "H1",
                          R.ROUTE_H1_ROSTER)
    assert spec.name == "census9_new_shape"
    # Boundary dressing: 48-char name declares, 49 refuses;
    # respelled chart studies are one study declared twice.
    long_name = "a" * 48
    assert R.PlaybookSpec(long_name, _stub(long_name), "H1",
                          R.ROUTE_H1_ROSTER).name == long_name
    with pytest.raises(ValueError):
        R.PlaybookSpec("a" * 49, _stub("a" * 49), "H1",
                       R.ROUTE_H1_ROSTER)
    with pytest.raises(ValueError):
        R.PlaybookSpec("study_twin_pb", _stub("study_twin_pb"),
                       "H1", R.ROUTE_H1_ROSTER,
                       chart_studies=("atr_band", "atr_b4nd"))


def test_error_text_never_echoes_junk_values():
    class Huge:
        def __repr__(self):
            return "SECRET_TOKEN_VALUE" + "x" * 100_000

    junk = _stub("junk_gate_pb", regime_scope=Huge())
    with pytest.raises(ValueError) as caught:
        R.PlaybookSpec("junk_gate_pb", junk, "H1",
                       R.ROUTE_H1_ROSTER)
    assert len(str(caught.value)) < 500
    assert "SECRET_TOKEN_VALUE" not in str(caught.value)

    ok = _stub("junk_route_pb")
    for kwargs in ({"route": Huge()},
                   {"native_tf": Huge()},
                   {"entry_thesis": Huge()},
                   {"management_horizon": Huge()},
                   {"chase_skip_atr": Huge()},
                   {"clocks": (("context_tf", Huge()),)}):
        args = {"name": "junk_route_pb", "playbook_class": ok,
                "native_tf": "H1", "route": R.ROUTE_H1_ROSTER}
        args.update(kwargs)
        with pytest.raises(ValueError) as caught:
            R.PlaybookSpec(**args)
        assert len(str(caught.value)) < 500
        assert "SECRET_TOKEN_VALUE" not in str(caught.value)
    with pytest.raises(ValueError) as caught:
        R.management_policy_for_horizon(Huge())
    assert "SECRET_TOKEN_VALUE" not in str(caught.value)
    assert len(str(caught.value)) < 500


def test_composed_forged_state_cannot_route_or_kill_escape():
    assert len(R.PLAYBOOK_REGISTRY) == 139
    assert len(set(R.PLAYBOOK_NAMES)) == 139
    assert R.MANAGEABLE_NAMES == R.PLAYBOOK_NAMES
    # Encoded / homoglyph / leet / boundary respellings of a
    # registered name never route, never decay-exempt, and
    # are not the manageable (killable) name.
    for nm in ("qm_ms", "qm%5fm5", "%71m_m5", "qm+m5",
               "qm.m5", "qm_m5\x00", "qm_m5\n", "ｑm_m5",
               "qm＿m5", "qm_m5\u200b", b"qm_m5",
               "qm_m5_native", " qm_m5", "QM_M5"):
        assert R.spec_for(nm) is None, nm
        assert R.order_route_for(nm) is None, nm
        assert R.decay_exempt(nm) is False, nm
        assert nm not in R.MANAGEABLE_NAMES
    # Honest registry: every spec is the registry object,
    # routes/clocks derive exactly, identity holds.
    for spec in R.PLAYBOOK_REGISTRY:
        assert R.spec_for(spec.name) is spec
        want = (f"{spec.name}_native"
                if spec.route == R.ROUTE_NATIVE else spec.route)
        assert R.order_route_for(spec.name) == want
        assert R.native_tf_of(spec.name) == spec.native_tf
        assert R.trigger_tf_of(spec.name) == (
            spec.trigger_tf or spec.native_tf)
        assert _identity_ok(spec.playbook_class()), spec.name
    assert R.order_route_for("qm_m5") == "qm_m5_native"
    assert R.decay_exempt("qm_m5") is True
