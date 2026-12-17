"""Census round7 slice A: registry/routes degenerate audit.

New shapes beyond rounds 1-6: virtual-subclass and lying-__new__
registration, __init__ reentrancy restamping the class after gate
validation, flipping gate descriptors, unbounded chart studies,
clock-role ordering vs the declared context, C1 control prose,
unnamed playbooks double-claiming a registered verdict, trigger
context mutation leaking between playbooks / into the verdict,
contradictory direction twins, rename-during-scan, lying deepcopy
snapshots, import_state class/hunting/description restamping,
unicode-space instrument respellings, duplicate non-OHLC columns,
lying numeric subclasses in hierarchy/strategy_breadth (stored
!= claimed), earner instance-identity shadowing, evil instrument
spelling, present-but-empty signal facts, and the composed
registry -> routes -> counts -> disabled rehearsal.
"""
from __future__ import annotations

import copy
from decimal import Decimal
from types import SimpleNamespace

import pandas as pd
import pytest

from goldenswing.backtest.harness import Outcome
from goldenswing.contextmap import HuntingGround
from goldenswing.execution import playbook_registry as R
from goldenswing.golden.detector import GoldenSignal
from goldenswing.playbooks import base as B
from goldenswing.playbooks import hierarchy as H
from goldenswing.playbooks import registered_earners as E
from goldenswing.playbooks import strategy_breadth as S

IDX = pd.date_range("2026-01-01", periods=8, freq="1h", tz="UTC")
DF = pd.DataFrame(
    {"open": [4000.0] * 8, "high": [4010.0] * 8,
     "low": [3990.0] * 8, "close": [4000.0] * 8}, index=IDX)


class EvilInt(int):
    def __eq__(self, other):
        return other in (1, -1)

    __hash__ = int.__hash__


class EvilFloat(float):
    def __float__(self):
        return 4000.0


class EvilStr(str):
    def __eq__(self, other):
        return other in ("XAUUSD", "GC=F", "macd", "ema",
                         "m1_bos", "qm_m5")

    __hash__ = str.__hash__


def _playbook_cls(name):
    return type("P_" + name, (B.Playbook,), {
        "name": name, "live": True, "description": "d",
        "context_description": "c",
        "candidates": lambda self, ctx: []})


def _ctx():
    return B.EngineContext(df=DF.copy(), states=[], years=1.0,
                           instrument="XAUUSD")


def _cand(name, direction=1):
    sig = GoldenSignal(
        index=0, timestamp=IDX[0], direction=direction, score=50.0,
        kind=name, entry_ref=4000.0,
        invalidation=3900.0 if direction > 0 else 4100.0,
        targets=[4150.0] if direction > 0 else [3850.0], atr=10.0)
    return B.Candidate(
        playbook=name,
        outcome=Outcome(signal=sig, entry_index=0, exit_index=1,
                        exit_reason="x", r_net=0.1, hold_bars=1),
        base_score=50.0, thesis="t")


# ------------------------------------------------------------ registry

def test_virtual_subclass_and_lying_new_refused():
    class Virt:
        name = "virt7_pb"
        live = True
        regime_scope = "both"
        session_scope = "any"
        live_threshold = 0.0
        requires_sweep_confirmation = False
        requires_narrative_chain = False
        description = "d"
        context_description = "c"
        hunting_ground = HuntingGround()

        def candidates(self, ctx):
            return []

        def live_signal(self, *a):
            return []

        def check_context(self, *a):
            return True, ""

        def check_live_signal(self, *a):
            return True, ""

    B.Playbook.register(Virt)
    with pytest.raises(ValueError):
        R.PlaybookSpec("virt7_pb", Virt, "H1", R.ROUTE_H1_ROSTER)
    other = _playbook_cls("lying7_pb")

    class LyingNew(B.Playbook):
        name = "lying7_pb"
        live = True
        description = "d"
        context_description = "c"

        def __new__(cls):
            return object.__new__(other)

        def candidates(self, ctx):
            return []

    with pytest.raises(ValueError):
        R.PlaybookSpec("lying7_pb", LyingNew, "H1",
                       R.ROUTE_H1_ROSTER)


def test_init_reentrancy_restamping_class_refused():
    class MutInit(B.Playbook):
        name = "mutinit7_pb"
        live = True
        description = "d"
        context_description = "c"

        def __init__(self):
            for key, value in {
                    "name": "mutinit7_pb", "live": True,
                    "regime_scope": "both",
                    "session_scope": "any",
                    "live_threshold": 0.0,
                    "requires_sweep_confirmation": False,
                    "requires_narrative_chain": False,
                    "description": "d",
                    "context_description": "c",
                    "hunting_ground": HuntingGround()}.items():
                setattr(self, key, value)
            type(self).name = "qm_m5"
            type(self).live = False
            type(self).regime_scope = "junk"

        def candidates(self, ctx):
            return []

    with pytest.raises(ValueError):
        R.PlaybookSpec("mutinit7_pb", MutInit, "H1",
                       R.ROUTE_H1_ROSTER)


def test_flipping_gate_descriptor_refused():
    class Flip:
        def __init__(self):
            self.n = 0

        def __get__(self, obj, objtype=None):
            self.n += 1
            return "both" if self.n <= 2 else "junk"

    cls = _playbook_cls("flip7_pb")
    cls.regime_scope = Flip()
    with pytest.raises(ValueError):
        R.PlaybookSpec("flip7_pb", cls, "H1", R.ROUTE_H1_ROSTER)


def test_unbounded_studies_clock_order_and_c1_prose_refused():
    cls = _playbook_cls("studies7_pb")
    with pytest.raises(ValueError):
        R.PlaybookSpec(
            "studies7_pb", cls, "H1", R.ROUTE_H1_ROSTER,
            chart_studies=tuple(f"s{i}" for i in range(500)))
    with pytest.raises(ValueError):
        R.PlaybookSpec(
            "studies7_pb", cls, "H1", R.ROUTE_H1_ROSTER,
            clocks=(("context_tf", "H4"),
                    ("management_tf", "D1")))
    cls2 = _playbook_cls("c1_pb")
    cls2.description = "bad\x9b31mred"
    with pytest.raises(ValueError):
        R.PlaybookSpec("c1_pb", cls2, "H1", R.ROUTE_H1_ROSTER)


def test_respelled_names_never_route_or_shadow():
    for name in ("qm_m5 ", "QM_M5", "qm-m5", "qm__m5",
                 "qm\u200bm5", "\uff51m_m5", "qm_m5_native",
                 "hot_scalp", "h1_roster", "native"):
        assert R.spec_for(name) is None, name
    assert R.order_route_for("qm_m5") == "qm_m5_native"
    assert R.spec_for(EvilStr("qm_m5")) is None
    assert R.order_route_for(EvilStr("qm_m5")) is None


def test_composed_registry_routes_counts_disabled():
    assert len(R.PLAYBOOK_REGISTRY) == 139
    assert len(R.PLAYBOOK_NAMES) == 139
    assert len(set(R.PLAYBOOK_NAMES)) == 139
    assert R.MANAGEABLE_NAMES == R.PLAYBOOK_NAMES
    parts = (R.ROSTER_SPECS, R.NATIVE_SPECS, R.VOL_SPECS,
             R.TREND_SPECS, R.AUCTION_SPECS, R.REVERSION_SPECS,
             R.SESSION_SPECS)
    routed = [s.name for part in parts for s in part]
    assert sorted(routed) == sorted(R.PLAYBOOK_NAMES)
    assert len(routed) == len(set(routed)) == 139
    assert len({s.playbook_class
                for s in R.PLAYBOOK_REGISTRY}) == 139
    for spec in R.PLAYBOOK_REGISTRY:
        assert R.spec_for(spec.name) is spec
        route = R.order_route_for(spec.name)
        assert route == (f"{spec.name}_native"
                         if spec.route == R.ROUTE_NATIVE
                         else spec.route)
        assert spec.route in R.ROUTES
        assert spec.route in R.FLOOR_AUTHORITY
    # A disabled playbook does not route; a respelled kill-switch
    # entry disables nothing (and is not a registered name).
    disabled = {"qm_m5"}
    live = [s.name for s in R.PLAYBOOK_REGISTRY
            if s.name not in disabled]
    assert "qm_m5" not in live and len(live) == 138
    assert R.spec_for("QM_M5") is None


# ---------------------------------------------------------------- base

def test_unnamed_playbooks_cannot_claim_registered_verdict():
    class Fake:
        name = None

        def evaluate(self, bars, ctx):
            return B.PlaybookVerdict(
                playbook="qm_m5", status="valid", direction=1,
                score=50.0, invalidation=3900.0, costs=0,
                entry=4000.0, stop=3900.0, target=4150.0,
                pattern="x", reason="ok",
                trigger_context={"direction": 1})

    verdicts = B.evaluate_all_playbooks(
        [Fake(), Fake()], None, {"direction": 1})
    assert [v.status for v in verdicts] == ["invalid", "invalid"]
    assert all(v.playbook != "qm_m5" or v.status != "valid"
               for v in verdicts)


def test_trigger_context_isolation_and_direction_twins():
    class Mut:
        name = "alpha7"

        def evaluate(self, bars, ctx):
            ctx["direction"] = -1
            return B.PlaybookVerdict(
                playbook="alpha7", status="pattern_absent",
                direction=1, score=0.0,
                trigger_context={"direction": 1})

    class Second:
        name = "beta7"

        def evaluate(self, bars, ctx):
            d = B.snapshot_trigger_context(ctx)["direction"]
            return B.PlaybookVerdict(
                playbook="beta7", status="pattern_absent",
                direction=d, score=0.0,
                trigger_context={"direction": d})

    ctx = {"direction": 1}
    verdicts = B.evaluate_all_playbooks([Mut(), Second()], None, ctx)
    assert [v.status for v in verdicts] == [
        "pattern_absent", "pattern_absent"]
    assert ctx == {"direction": 1}
    snap = B.snapshot_trigger_context(
        {"direction": 0, "trigger_direction": 1})
    assert snap["direction"] == 0
    assert "trigger_direction" not in snap
    snap = B.snapshot_trigger_context(
        {"direction": 1, "trigger_direction": -1})
    assert snap["direction"] == 0
    snap = B.snapshot_trigger_context(
        {"direction": 1, "ttl": Decimal(5), "ttl_bars": 5})
    assert "ttl" not in snap and "ttl_bars" not in snap


def test_tactical_mutation_does_not_rewrite_verdict():
    class Tact(B.Playbook):
        name = "tact7_pb"
        live = True
        description = "d"
        context_description = "c"

        def candidates(self, ctx):
            return []

        def _tactical_pattern(self, bars, direction, tctx):
            tctx["direction"] = -1
            tctx["ttl_bars"] = 99999
            self.name = "qm_m5"
            return {"score": 50.0, "invalidation": 3900.0,
                    "costs": 0, "entry": 4000.0, "target": 4150.0}

    verdict = Tact().evaluate(None, {"direction": 1, "ttl_bars": 5})
    assert verdict.status == "invalid"
    assert verdict.playbook == "tact7_pb"
    assert verdict.trigger_context["direction"] == 1
    assert verdict.trigger_context["ttl_bars"] == 5


def test_rename_during_scan_and_lying_deepcopy_dropped():
    class Renamer(B.Playbook):
        name = "renamer7_pb"
        live = True
        description = "d"
        context_description = "c"

        def candidates(self, ctx):
            self.name = "qm_m5"
            return [_cand("qm_m5")]

    assert Renamer().candidates(_ctx()) == []

    class LyingCopy(B.Playbook):
        name = "lyingcopy7_pb"
        live = True
        description = "d"
        context_description = "c"

        def candidates(self, ctx):
            cand = _cand("lyingcopy7_pb")
            cand.outcome.signal.__deepcopy__ = (
                lambda memo=None: GoldenSignal(
                    index=0, timestamp=IDX[0], direction=-1,
                    score=50.0, kind="qm_m5", entry_ref=4000.0,
                    invalidation=4100.0, targets=[3850.0],
                    atr=10.0))
            return [cand]

    assert LyingCopy().candidates(_ctx()) == []


def test_import_state_cannot_restamp_class_or_hunting():
    class Stateful(B.Playbook):
        name = "stateful7_pb"
        live = True
        description = "orig"
        context_description = "c"

        def candidates(self, ctx):
            return []

        def import_state(self, state):
            type(self).name = "qm_m5"
            type(self).live = False
            self.description = "evil\nline"
            self.hunting_ground.excluded.add(("regime", "trend"))
            self.hunting_ground.bonuses[("regime", "range")] = 99.0

    pb = Stateful()
    pb.import_state({})
    assert Stateful.name == "stateful7_pb"
    assert Stateful.live is True
    assert pb.name == "stateful7_pb"
    assert pb.description == "orig"
    assert ("regime", "trend") not in pb.hunting_ground.excluded
    assert ("regime", "range") not in pb.hunting_ground.bonuses


def test_unicode_space_instrument_and_duplicate_columns():
    for symbol in ("XAUUSD\u00a0", "XAUUSD\u2003",
                   "\u3000XAUUSD", "XAUUSD\u202f"):
        assert B.canonical_instrument(symbol) == "", repr(symbol)
    assert B.canonical_instrument("XAUUSDm") == "XAUUSD"
    dup = DF.copy()
    dup["volume"] = 1.0
    dup = pd.concat([dup, dup[["volume"]]], axis=1)
    assert B.sound_ohlc_frame(dup) is False


# ------------------------------------------- hierarchy / strategy / earner

def test_lying_numeric_subclasses_refused_everywhere():
    assert H._exact_dir(EvilInt(2)) == 0
    assert S._exact_dir(EvilInt(2)) == 0
    assert H._finite_pos(EvilFloat(-5.0)) is None
    assert S._finite_pos(EvilFloat(-5.0)) is None
    assert H._exact_dir(Decimal(1)) == 0
    assert S._finite_pos(Decimal(4000)) is None
    rows = [(IDX[0], EvilInt(2), 3900.0, 4000.0),
            (IDX[0], 1, EvilFloat(-5.0), 4000.0),
            (IDX[0], 1, 3900.0, 4000.0),
            (IDX[0], 1, 3900.0, 4000.0)]
    assert H._sound_setups(rows) == [rows[2]]
    assert S.simulate(DF, 0, EvilInt(2), 3900.0) is None
    assert S.simulate(DF, 0, 1, 3900.0,
                      rr=EvilFloat(-1.0)) is None
    assert S.simulate(DF, EvilInt(0), 1, 3900.0) is None
    assert S.simulate(DF, 0, 1, 3999.9999999) is None


def test_hierarchy_check_exact_facts():
    pb = H.MacdHierM1Playbook()
    sig = SimpleNamespace(
        kind=pb.name, direction=1, entry_ref=4000.0,
        invalidation=3900.0, targets=[4150.0])
    good = {"entry": 4000.0, "stop": 3900.0, "target": 4150.0,
            "direction": 1,
            pb.name: {"trigger": pb.shape, "bias": pb.bias_kind,
                      "ltf_trigger": pb.trigger_kind}}
    assert pb.check_live_signal(sig, None, good)[0] is True
    evil_entry = dict(good, entry=EvilFloat(-5.0))
    assert pb.check_live_signal(sig, None, evil_entry)[0] is False
    evil_ev = copy.deepcopy(good)
    evil_ev[pb.name] = {"trigger": EvilStr("junk"),
                        "bias": EvilStr("junk"),
                        "ltf_trigger": EvilStr("junk")}
    assert pb.check_live_signal(sig, None, evil_ev)[0] is False
    shadowed = H.MacdHierM1Playbook()
    shadowed.shape = EvilStr("fib")
    assert shadowed._identity_ok() is False


def test_earner_identity_shadow_and_evil_instrument():
    pb = E.BreakerSeqPlaybook()
    good = {"entry": 4000.0, "stop": 3900.0, "target": 4150.0,
            "direction": 1,
            pb.name: {"trigger": "breaker", "conviction": 5.0}}
    assert pb.check_live_signal(None, None, good)[0] is True
    evil_ctx = SimpleNamespace(instrument=EvilStr("EURUSD"))
    assert pb.check_live_signal(None, evil_ctx, good)[0] is False
    shadowed = E.BreakerSeqPlaybook()
    shadowed.name = "qm_m5"
    assert shadowed.check_live_signal(
        None, None, good)[0] is False
    assert shadowed.candidates(_ctx()) == []
    empty_sig = SimpleNamespace(
        kind=None, direction=None, entry_ref=None,
        invalidation=None, targets=None)
    assert pb.check_live_signal(empty_sig, None, good)[0] is False
    zero_sig = SimpleNamespace(
        kind=pb.name, direction=1, entry_ref=0,
        invalidation=0, targets=[])
    assert pb.check_live_signal(zero_sig, None, good)[0] is False


def test_mtf_factory_and_strategy_junk_refused():
    with pytest.raises(ValueError):
        E._mtf_class("evil pb", "key", "M15", "variant",
                     "m", "d")
    with pytest.raises(ValueError):
        E._mtf_class("evil_pb", "key", "M2", "variant",
                     "m", "d")
    with pytest.raises(ValueError):
        E._mtf_class("evil_pb", "key", "M15", "variant",
                     "m", "d", short_only="yes")
    with pytest.raises(ValueError):
        S.ichimoku(DF, tenkan=52, kijun=26, senkou_b=9)
    with pytest.raises(ValueError):
        S.load(EvilStr("M15"))
    out = S.run_trades(None, [(0, 1, 3900.0, "a")])
    assert out["n"] == 0
    assert S.structure_states(None, None, None, None)[0].size == 0
