"""Census round10 slice A: registry/routes degenerate audit.

Beyond round9 (leet respellings, pin aliasing, callback
identity mutation left in place, secret-echoing errors):
synonym / compound / plural / reversed-token / stem /
rot13 / reversed-string vocabulary twins of reserved and
registered names, unknown chart studies, a registered name
redeclared with different facts (constructor / replace /
pickle-reduce) and unpinned forged spec objects, secret
dress in registry prose and restored state, and callback
mutation of shared facts (signal live_context, forecast
table) that persisted past a refused verdict.  Composed:
the honest 139 stay intact and every respelled lookup
routes to nobody.
"""
import copy
import dataclasses
import pickle
from types import SimpleNamespace

import pandas as pd
import pytest

from goldenswing.contextmap import BONUS_TIER_2, HuntingGround
from goldenswing.execution import playbook_registry as R
from goldenswing.execution.mt5_config import _kill_names
from goldenswing.playbooks.base import (
    EngineContext,
    Playbook,
    _identity_ok,
)
from goldenswing.playbooks.signal_sanity import secret_fact_key


def _stub(name, **attrs):
    body = {
        "name": name, "live": True, "description": "d",
        "context_description": "c", "regime_scope": "both",
        "session_scope": "any", "live_threshold": 0.0,
        "candidates": lambda self, ctx: [],
        "check_live_signal":
            lambda self, s, ctx, context=None: (True, "")}
    body.update(attrs)
    return type("Stub10_" + name, (Playbook,), body)


def _ctx():
    return EngineContext(
        df=pd.DataFrame({c: [1.0] for c in
                         ("open", "high", "low", "close")}),
        states=[], years=1.0, instrument="XAUUSD")


def test_vocabulary_twins_of_reserved_and_registered_refused():
    # Compound (separator dropped) is the kill switch's own
    # squash namespace; plural / reversed-token / synonym /
    # stem / rot13 / reversed-string spellings are one
    # playbook wearing a second census entry, killable and
    # attributable only under the respelling.
    for nm in (
            # compound
            "hotscalp", "arrivalzone", "restinglimit",
            "h1roster", "sweepreversal", "qmm5",
            # plural
            "hot_scalps", "arrival_zones", "resting_limits",
            "h1_rosters", "sweep_reversals", "qm_m5s",
            "ladder_v1s",
            # reversed tokens
            "scalp_hot", "zone_arrival", "limit_resting",
            "roster_h1", "reversal_sweep", "m5_qm",
            # synonym / stem
            "hot_scalping", "scalping_hot", "hot_scalper",
            "arrival_area", "resting_order", "limit_block",
            # encoded: rot13 and reversed string are the
            # snake_case encodings a declaration can wear
            "ubg_fpnyc", "placs_toh", "fjrrc_erirefny",
            "lasrever_peews"):
        with pytest.raises(ValueError):
            R.PlaybookSpec(nm, _stub(nm), "H1",
                           R.ROUTE_H1_ROSTER)
    # A genuinely new name still declares (additive earner),
    # and an affixed variant is a variant, not a twin.
    spec = R.PlaybookSpec("census10_new_shape",
                          _stub("census10_new_shape"), "H1",
                          R.ROUTE_H1_ROSTER)
    assert spec.name == "census10_new_shape"
    # The kill entry wearing the same vocabulary still kills
    # the playbook it respells (fail-closed side).
    assert _kill_names("sweep_reversals") == ("sweep_reversal",)
    assert _kill_names("reversal_sweep") == ("sweep_reversal",)
    assert _kill_names("sweepreversal") == ("sweep_reversal",)
    assert _kill_names("ꞯᴍ_ᴍ5") == ("qm_m5",)
    assert _kill_names("qm_m5s") == ("qm_m5",)
    # Vocabulary fields are exact: synonym / plural /
    # reversed / small-caps / encoded spellings of a route,
    # thesis, horizon, clock or scope declare nothing.
    ok = _stub("vocab_field_pb")
    for kwargs in (
            {"route": "native_route"}, {"route": "roster_h1"},
            {"route": "ᴺᴬᵀᴵᵛᴱ"}, {"route": "native%5froute"},
            {"native_tf": "h1"}, {"native_tf": "1h"},
            {"native_tf": "60"}, {"entry_thesis": "limits"},
            {"entry_thesis": "resting_limit"},
            {"entry_thesis": "market_order"},
            {"management_horizon": "scalps"},
            {"management_horizon": "scalping"},
            {"management_horizon": "day"},
            {"clocks": (("trigger", "H1"),)},
            {"clocks": (("trigger_tfs", "H1"),)}):
        args = {"name": "vocab_field_pb", "playbook_class": ok,
                "native_tf": "H1", "route": R.ROUTE_H1_ROSTER}
        args.update(kwargs)
        with pytest.raises(ValueError):
            R.PlaybookSpec(**args)
    for attrs in ({"regime_scope": "trends"},
                  {"regime_scope": "range_trend"},
                  {"session_scope": "londons"},
                  {"session_scope": "ᴸᴼᴺᴰᴼᴺ"}):
        with pytest.raises(ValueError):
            R.PlaybookSpec("vocab_scope_pb",
                           _stub("vocab_scope_pb", **attrs),
                           "H1", R.ROUTE_H1_ROSTER)
    # Chart studies: an unknown / plural / compound /
    # reversed study is a dead declaration, like a route
    # typo; the registry tuple mirrors the chart registry.
    from goldenswing.charts.signal_model import STUDY_KINDS
    assert set(R.CHART_STUDIES) == set(STUDY_KINDS)
    for studies in (("atr_bands",), ("atrband",),
                    ("band_atr",), ("rsi",), ("nge_onaq",)):
        with pytest.raises(ValueError):
            R.PlaybookSpec("study_vocab_pb",
                           _stub("study_vocab_pb"), "H1",
                           R.ROUTE_H1_ROSTER,
                           chart_studies=studies)
    declared = R.PlaybookSpec(
        "study_vocab_pb", _stub("study_vocab_pb"), "H1",
        R.ROUTE_H1_ROSTER, chart_studies=("atr_band",))
    assert declared.chart_studies == ("atr_band",)


def test_registered_redeclaration_and_unpinned_forge_refused():
    spec = R.spec_for("sweep_reversal")
    assert spec.route == "h1_roster"
    # The pickle forge round9 refused, through the front
    # door: constructor / dataclasses.replace redeclaring a
    # registered name on a different (contract-valid) route
    # or horizon is not that playbook.
    with pytest.raises(ValueError):
        dataclasses.replace(spec, route=R.ROUTE_NATIVE)
    with pytest.raises(ValueError):
        dataclasses.replace(spec, management_horizon="scalp")
    with pytest.raises(ValueError):
        dataclasses.replace(spec, validity_bars=999)
    with pytest.raises(ValueError):
        R.PlaybookSpec("sweep_reversal", spec.playbook_class,
                       "H1", R.ROUTE_NATIVE, reversal=True)
    # Identical redeclaration is the same declaration
    # (copy / replace / revival stay honest).
    same = dataclasses.replace(spec)
    assert same == spec and same.route == "h1_roster"
    assert pickle.loads(pickle.dumps(spec)) == spec
    # An unpinned object wearing the registry spec's dict
    # with a forged route answers nothing: field reads,
    # copy and deepcopy all refuse instead of minting a
    # pinned forged spec.
    evil = object.__new__(R.PlaybookSpec)
    evil.__dict__.update(spec.__dict__)
    evil.__dict__["route"] = "native"
    with pytest.raises(AttributeError):
        assert evil.route is not None
    with pytest.raises((ValueError, AttributeError)):
        copy.copy(evil)
    with pytest.raises((ValueError, AttributeError)):
        copy.deepcopy(evil)
    assert R.spec_for("sweep_reversal") is spec
    assert R.order_route_for("sweep_reversal") == "h1_roster"


def test_secret_dress_in_prose_and_state_refused():
    # Registry prose is journalled/messaged verbatim: a
    # credential wearing synonym / plural / compound /
    # small-caps / reversed / encoded dress in a
    # description or flip premise declares nothing.
    secrets = (
        "token=SECRETVALUE123",
        "passphrase=SECRETVALUE123",
        "passcode=SECRETVALUE123",
        "tokens=SECRETVALUE123",
        "secret_key=SECRETVALUE123",
        "auth_token_value=SECRETVALUE123",
        "ᴛᴏᴋᴇɴ=SECRETVALUE123",
        "nekot=SECRETVALUE123",
        "token SECRETVALUE123",
        "dG9rZW49U0VDUkVUVkFMVUUxMjM=",
    )
    for text in secrets:
        with pytest.raises(ValueError):
            R.PlaybookSpec(
                "secret_prose_pb",
                _stub("secret_prose_pb", description=text),
                "H1", R.ROUTE_H1_ROSTER)
        with pytest.raises(ValueError):
            R.PlaybookSpec(
                "secret_prose_pb", _stub("secret_prose_pb"),
                "H1", R.ROUTE_H1_ROSTER, flip_premise=text)
    # Honest prose naming a token level is not a credential.
    honest = R.PlaybookSpec(
        "secret_prose_pb",
        _stub("secret_prose_pb",
              description="token resistance at the zone edge"),
        "H1", R.ROUTE_H1_ROSTER)
    assert honest.name == "secret_prose_pb"
    # Restored / exported state: secret keys wearing the
    # same dress reset whole, never reach the body, and
    # are never persisted.
    for key in ("tokens", "passphrase", "passcode",
                "api_token", "secret_key", "session_token",
                "ᴛᴏᴋᴇɴ", "nekot", "gbxra"):
        assert secret_fact_key(key), key
    seen = {}

    def import_state(self, state):
        seen.update(state)

    def export_state(self):
        return {"passphrase": "SECRETVALUE123"}

    cls = _stub("secret_state_pb", import_state=import_state,
                export_state=export_state)
    inst = cls()
    inst.import_state({"tokens": "SECRETVALUE123", "x": 1})
    assert seen == {}
    assert inst.export_state() == {}


def test_callback_mutation_of_shared_facts_restored():
    # A check body rewriting the signal's live_context in
    # place: the verdict already refused, but the poisoned
    # facts persisted for every later reader (the snapshot
    # aliased the dict it claimed to restore).
    def mut_check(self, signal, ctx, context=None):
        signal.live_context["entry"] = 9999.0
        signal.live_context["nested"]["x"] = "poison"
        signal.targets.append(9999.0)
        return True, ""

    cls = _stub("cb_facts_pb", check_live_signal=mut_check)
    sig = SimpleNamespace(
        direction=1, index=0, entry_ref=2000.0,
        invalidation=1990.0, broker_stop=0.0,
        targets=[2010.0], kind="k", score=50.0, atr=1.0,
        timestamp=None, entry_zone=None, factors=None,
        live_context={"entry": 2000.0,
                      "nested": {"x": "ok"}},
        sweep_index=None)
    verdict, _reason = cls().check_live_signal(sig, None)
    assert verdict is False
    assert sig.live_context == {"entry": 2000.0,
                                "nested": {"x": "ok"}}
    assert sig.targets == [2010.0]
    # A scan body rewriting the shared forecast table
    # poisons every later playbook's confluence read.
    def mut_candidates(self, ctx):
        ctx.forecast_table["x"] = 1
        ctx.forecast_table["scores"][72] = "poison"
        return []

    cls2 = _stub("cb_forecast_pb", candidates=mut_candidates)
    ctx = _ctx()
    ctx.forecast_table = {"scores": {72: "honest"}}
    assert cls2().candidates(ctx) == []
    assert ctx.forecast_table == {"scores": {72: "honest"}}
    # Same through the check seam's context.
    def mut_ctx_check(self, signal, ctx, context=None):
        ctx.forecast_table["scores"][72] = "poison"
        return True, ""

    cls3 = _stub("cb_ctx_forecast_pb",
                 check_live_signal=mut_ctx_check)
    verdict, _reason = cls3().check_live_signal(sig, ctx)
    assert verdict is False
    assert ctx.forecast_table == {"scores": {72: "honest"}}


def test_boundary_dressing_exact():
    # Name boundary: 48 declares, 49 refuses (round9), and
    # a boundary-length compound twin still refuses.
    long_name = "b" * 48
    assert R.PlaybookSpec(long_name, _stub(long_name), "H1",
                          R.ROUTE_H1_ROSTER).name == long_name
    with pytest.raises(ValueError):
        R.PlaybookSpec("b" * 49, _stub("b" * 49), "H1",
                       R.ROUTE_H1_ROSTER)
    ok = _stub("boundary_pb")
    base = {"name": "boundary_pb", "playbook_class": ok,
            "native_tf": "H1", "route": R.ROUTE_H1_ROSTER}
    assert R.PlaybookSpec(
        **base, validity_bars=100_000).validity_bars == 100_000
    assert R.PlaybookSpec(
        **base, chase_skip_atr=2.0).chase_skip_atr == 2.0
    for kwargs in ({"validity_bars": 100_001},
                   {"validity_bars": 6.0},
                   {"chase_skip_atr": 2.0001},
                   {"chase_skip_atr": -0.0 - 1e-9}):
        with pytest.raises(ValueError):
            R.PlaybookSpec(**base, **kwargs)
    # Every known study at once declares; one more
    # (unknown) study refuses.
    all_studies = R.PlaybookSpec(
        **base, chart_studies=tuple(R.CHART_STUDIES))
    assert len(all_studies.chart_studies) == len(R.CHART_STUDIES)
    with pytest.raises(ValueError):
        R.PlaybookSpec(
            **base,
            chart_studies=tuple(R.CHART_STUDIES) + ("rsi",))
    # Hunting bonus boundary: the measured top tier
    # declares, an epsilon above it fabricates score.
    dim = next(iter(__import__(
        "goldenswing.contextmap", fromlist=["DIMENSIONS"]
    ).DIMENSIONS))
    at_cap = _stub(
        "boundary_hunt_pb",
        hunting_ground=HuntingGround(
            excluded=set(), bonuses={(dim, "x"): BONUS_TIER_2}))
    assert R.PlaybookSpec(
        "boundary_hunt_pb", at_cap, "H1",
        R.ROUTE_H1_ROSTER).name == "boundary_hunt_pb"
    over_cap = _stub(
        "boundary_hunt_pb",
        hunting_ground=HuntingGround(
            excluded=set(),
            bonuses={(dim, "x"): BONUS_TIER_2 + 1e-9}))
    with pytest.raises(ValueError):
        R.PlaybookSpec("boundary_hunt_pb", over_cap, "H1",
                       R.ROUTE_H1_ROSTER)


def test_composed_registry_routes_and_vocabulary_lookups():
    assert len(R.PLAYBOOK_REGISTRY) == 139
    assert len(set(R.PLAYBOOK_NAMES)) == 139
    assert R.MANAGEABLE_NAMES == R.PLAYBOOK_NAMES
    # Synonym / compound / plural / reversed / small-caps /
    # encoded spellings of a registered or connected name
    # never route, never decay-exempt, and are not the
    # manageable (killable) name.
    for nm in ("qm_m5s", "m5_qm", "qmm5", "ꞯᴍ_ᴍ5",
               "dz_z5", "5m_mq", "hot_scalps", "scalp_hot",
               "hot_scalping", "ubg_fpnyc", "placs_toh",
               "aG90X3NjYWxw", "686f745f7363616c70",
               "hot%5fscalp"):
        assert R.spec_for(nm) is None, nm
        assert R.order_route_for(nm) is None, nm
        assert R.decay_exempt(nm) is False, nm
        assert R.native_tf_of(nm) is None, nm
        assert R.trigger_tf_of(nm) is None, nm
        assert nm not in R.MANAGEABLE_NAMES
    # Honest registry: every spec is the registry object,
    # routes/clocks derive exactly, identity holds, and
    # every declared study is a known chart study.
    for spec in R.PLAYBOOK_REGISTRY:
        assert R.spec_for(spec.name) is spec
        want = (f"{spec.name}_native"
                if spec.route == R.ROUTE_NATIVE else spec.route)
        assert R.order_route_for(spec.name) == want
        assert set(spec.chart_studies) <= set(R.CHART_STUDIES)
        assert _identity_ok(spec.playbook_class()), spec.name
    assert R.order_route_for("qm_m5") == "qm_m5_native"
    assert R.order_route_for("hot_scalp") == \
        "hot_scalp_promotion"
    assert R.management_policy_for("qm_m5")[0] == "ladder_v1"
    assert R.decay_exempt("qm_m5") is True
