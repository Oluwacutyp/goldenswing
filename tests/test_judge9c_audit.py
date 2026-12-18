"""Judge9 slice C audit: degenerate shapes beyond round8 in
confluence, contextmap, opportunity(+assessment), scenario_book.
Callback/property mutation mid-scan, type-dress lies, container
truncation, boundary dressing, contradictory fields, foreign
scale, restore shapes never written, secret leakage."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import pytest

from goldenswing.confluence import (
    ConfluenceConfig,
    ConfluenceEngine,
    _call_gate,
    cost_gate_ok,
    forecast_bonuses,
    map_bonuses,
    trap_bonuses,
)
from goldenswing.contextmap import (
    HuntingGround,
    context_levels,
    derive_hunting_ground,
    measure_map,
)
from goldenswing.execution.opportunity import (
    Counterfactual,
    MissedTracker,
    OpportunityTracker,
    classify,
    classify_avoidability,
    evaluate_counterfactual,
)
from goldenswing.execution.opportunity_assessment import (
    assess_opportunity,
    deduplicate_evidence,
)
from goldenswing.execution.scenario_book import (
    ScenarioBook,
    ScenarioBookStateError,
    pair_relationship,
    scenario_geometry_reason,
    targets_as_prices,
)
from goldenswing.execution.setup_lifecycle import (
    STAGE_EVALUATED,
    STAGE_FILLED,
    TrackedSetup,
)

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
SECRET = "sekret123"


def _state(session="london"):
    return NS(session=session, killzone=False, vol_regime="normal",
              trend="up", daily_bias=1,
              features=NS(phase=NS(phase="accum")),
              timestamp=NS(dayofweek=0), atr=1.0, close=100.0,
              active_fvgs=[])


# ------------------------------------------------------- contextmap
def test_measure_map_copies_without_entry_exit_count_once():
    states = [_state() for _ in range(5)]

    def mk(**kw):
        d = {"signal": NS(index=0, direction=1), "r_net": 1.0}
        d.update(kw)
        return NS(**d)

    # No entry/exit identity: 30 copies of one signal bar minted
    # a 30-sample proven cell from one trade.
    m = measure_map([mk() for _ in range(30)], states)
    assert m["session"]["london"]["n"] == 1
    m = measure_map([mk(entry_index="x", exit_index=None)
                     for _ in range(30)], states)
    assert m["session"]["london"]["n"] == 1
    # Distinct bars still count.
    outs = [NS(signal=NS(index=i, direction=1), entry_index=i,
               exit_index=i, r_net=1.0) for i in range(5)]
    assert measure_map(outs, states)["session"]["london"]["n"] == 5


def test_derive_contradictory_cell_mints_nothing():
    # avg claims +1R; total/wins/halves all say -1R.
    cell = {"n": 30, "avg_r": 1.0, "total_r": -30.0, "wins": 0,
            "half1_n": 15, "half1_avg_r": -1.0,
            "half2_n": 15, "half2_avg_r": -1.0}
    hg = derive_hunting_ground({"session": {"london": cell}}, 0.0)
    assert hg.bonuses == {} and hg.excluded == set()
    # Halves that do not account for n are not a measured cell.
    cell = {"n": 30, "avg_r": -1.0, "half1_n": 10,
            "half1_avg_r": -1.0, "half2_n": 10,
            "half2_avg_r": -1.0}
    hg = derive_hunting_ground({"session": {"london": cell}}, 0.0)
    assert hg.excluded == set()
    # Honest cell still derives.
    cell = {"n": 30, "avg_r": 1.0, "total_r": 30.0, "wins": 20,
            "half1_n": 15, "half1_avg_r": 1.0,
            "half2_n": 15, "half2_avg_r": 1.0}
    hg = derive_hunting_ground({"session": {"london": cell}}, 0.0)
    assert hg.bonuses == {("session", "london"): 4.0}


def test_truncation_never_hides_an_exclusion():
    levels = {f"junk{i}": {"n": 1, "avg_r": 0.0, "half1_n": 0,
                           "half2_n": 0}
              for i in range(4096)}
    levels["london"] = {"n": 30, "avg_r": -1.0, "half1_n": 15,
                        "half1_avg_r": -1.0, "half2_n": 15,
                        "half2_avg_r": -1.0}
    hg = derive_hunting_ground({"session": levels}, 0.0)
    assert ("session", "london") in hg.excluded
    hg = HuntingGround.from_dict({
        "excluded": [f"moon:x{i}" for i in range(4096)]
        + ["session:london"], "bonuses": {}})
    assert hg.excluded == {("session", "london")}
    # A list-shaped excluded (mutated type dress) still persists.
    hg = HuntingGround(excluded={("session", "london")})
    hg.excluded = [("session", "london")]
    assert hg.to_dict()["excluded"] == ["session:london"]


def test_secret_level_is_unknown_never_journaled():
    levels = context_levels([_state(f"token={SECRET}")], 0, 1)
    assert levels["session"] == "unknown"
    assert SECRET not in str(HuntingGround(
        bonuses={("session", f"token={SECRET}"): 4.0}).to_dict())


# ------------------------------------------------------- confluence
def test_forecast_rank_callback_cannot_relabel_other_horizon():
    class HS:
        def __init__(self, tag):
            self.tag = tag

        def rank(self, direction, index):
            other.tag = "distinct"  # same voice, relabelled mid-scan
            return 99.0

    other = NS(tag="same", rank=lambda d, i: 99.0)
    bonus, _ = forecast_bonuses(
        0, 1, NS(scores={24: HS("same"), 72: other}),
        ConfluenceConfig())
    assert bonus == ConfluenceConfig().bonus_forecast_single


def test_cost_gate_lying_targets_and_epsilon_spread():
    class LyingList(list):
        def __iter__(self):
            return iter([115])

        def __len__(self):
            return 1

    sig = NS(direction=1, invalidation=90,
             targets=LyingList([101]), kind="k")
    ok, _ = cost_gate_ok(sig, 100,
                         ConfluenceConfig(min_net_tp1_r=1.2),
                         spread_px=0.1)
    assert ok is False  # stored TP1 is 101, iteration lied 115
    # A spread in foreign units (1e-12 of entry) is not a quote.
    sig.targets = [115]
    ok, reason = cost_gate_ok(sig, 100, ConfluenceConfig(),
                              spread_px=1e-12)
    assert ok is False and "spread" in reason
    # Boundary dressing: net 0.5952 must not render as 0.60.
    sig.targets = [105.99]
    ok, reason = cost_gate_ok(
        sig, 100, ConfluenceConfig(min_net_tp1_r=0.6),
        spread_px=0.04)
    assert ok is False and "0.60" not in reason.split("=")[-1]


def test_trap_type_dress_lies_mint_no_boost():
    class LyingStr(str):
        def __hash__(self):
            return hash("trendline_retest")

        def __eq__(self, other):
            return other == "trendline_retest"

    class TF:
        def __len__(self):
            return 1

        @property
        def iloc(self):
            return [{"trap_boost_long": True}]

    ctx = NS(trap_features=TF())
    assert trap_bonuses(0, 1, LyingStr("evil"), ctx,
                        ConfluenceConfig())[0] == 0.0

    class bool_:  # a class merely NAMED bool_
        def __bool__(self):
            return True

    class TF2:
        def __len__(self):
            return 1

        @property
        def iloc(self):
            return [{"trap_boost_long": bool_()}]

    assert trap_bonuses(0, 1, "trendline_retest",
                        NS(trap_features=TF2()),
                        ConfluenceConfig())[0] == 0.0
    # Honest boost still earns.
    assert trap_bonuses(0, 1, "trendline_retest", ctx,
                        ConfluenceConfig())[0] == 4.0


def _engine():
    return ConfluenceEngine([], NS(), NS(path=""),
                            ConfluenceConfig(min_net_tp1_r=1.2))


def test_hard_line_callback_cannot_swap_geometry():
    sig = NS(direction=1, index=0, entry_ref=100, invalidation=90,
             targets=[101], kind="k")

    def mutate(signal, ctx):
        signal.targets = [115]  # cost gate judged the swap
        return True, ""

    pb = NS(name="p", session_scope="any",
            hunting_ground=NS(excluded=set(), bonuses={}),
            check_live_signal=mutate)
    ok, reason = _engine().hard_line_check(
        pb, sig, NS(states=[_state()]), spread_px=0.1)
    assert ok is False and "mutat" in reason


def test_score_live_forecast_callback_cannot_mint_base():
    sig = NS(direction=1, index=0, entry_ref=100, invalidation=90,
             targets=[115], kind="k", score=10.0)

    class HS:
        tag = "f1"

        def rank(self, direction, index):
            sig.score = 1000.0
            return 99.0

    ctx = NS(states=[_state()],
             forecast_table=NS(scores={24: HS()}))
    pb = NS(name="p", hunting_ground=NS(excluded=set(), bonuses={}))
    total, _ = _engine().score_live_signal(pb, sig, ctx)
    assert total < 100.0


def test_gate_paper_lying_edge_and_baseexception():
    class LyingStr(str):
        def __hash__(self):
            return hash("low")

        def __eq__(self, other):
            return other == "low"

    pb = NS(name="p", session_scope="any", regime_scope="range",
            requires_sweep_confirmation=True,
            requires_narrative_chain=False,
            hunting_ground=NS(excluded=set(), bonuses={}),
            check_live_signal=lambda s, c: (True, ""))
    sig = NS(direction=1, index=0, entry_ref=100, invalidation=90,
             targets=[115], kind="k")
    verdict = {"allowed": True, "direction": 1, "regime": "range",
               "sweep_confirmed_edges": [LyingStr("evil")],
               "cooldown_edges": []}
    ok, _ = _engine().gate_paper_signal(
        pb, sig, NS(states=[_state()]),
        hierarchy_verdict=verdict, spread_px=0.1)
    assert ok is False

    def boom(*a):
        raise SystemExit(3)

    ok, reason = _call_gate(boom, "tripwire")
    assert ok is False and "SystemExit" in reason

    class BoomSig:
        invalidation = 90
        targets: list = [115]  # noqa: RUF012
        kind = "k"

        @property
        def direction(self):
            raise SystemExit(3)

    ok, _ = cost_gate_ok(BoomSig(), 100, ConfluenceConfig())
    assert ok is False


def test_greedy_exit_property_mutation_books_once():
    class Mut:
        def __init__(self, idx):
            self.signal = NS(direction=1, score=10.0, index=idx,
                             kind="k")
            self.entry_index = idx
            self._exit = idx + 5
            self.hold_bars = 5
            self.r_net = 1.0
            self.exit_reason = "tp"
            self.calls = 0

        @property
        def exit_index(self):
            self.calls += 1
            # Sound/trade reads say +5; the free-from read
            # shrank it to unlock an overlapping second fill.
            return self._exit if self.calls <= 2 \
                else self.signal.index

    assert len(ConfluenceEngine._greedy([Mut(0), Mut(1)], 0)) == 1


def test_map_negative_bonus_and_journal_secret():
    pb = NS(name="p", hunting_ground=NS(
        bonuses={("session", "london"): -100.0}))
    cand = NS(outcome=NS(signal=NS(index=0, direction=1)))
    assert map_bonuses(cand, pb, NS(states=[_state()]))[0] == 0.0
    logs = []
    journal = NS(path="x", log_open=lambda **kw: logs.append(kw),
                 log_note=lambda *a, **kw: logs.append(kw),
                 log_skip=lambda **kw: logs.append(kw),
                 log_close=lambda **kw: None)
    eng = ConfluenceEngine([], NS(), journal)
    sc = NS(candidate=NS(
        playbook="p", thesis=f"token={SECRET}", base_score=10.0,
        outcome=NS(signal=NS(index=0, direction=1,
                             invalidation=99),
                   entry_index=0, exit_index=1, r_net=1.0,
                   exit_reason=f"token={SECRET}", hold_bars=1)),
        confluence=59.96, bonuses=[f"token={SECRET}"])
    eng._journal_open(NS(states=[_state()], df=None,
                         instrument="XAUUSD"), sc, 100.0)
    eng._journal_shadow(NS(), sc)
    assert SECRET not in str(logs)
    assert "60.0" not in str(logs[0]["factors"])


# ------------------------------------------------------- opportunity
def _refusal_kw(**kw):
    d = {"playbook": "p", "direction": 1, "entry_ref": 100,
         "invalidation": 99, "targets": [102], "atr": 1.0,
         "trigger_tf": "M5", "alert_id": "a", "setup_key": None,
         "bid": 100, "ask": 100.2, "order_type": "limit",
         "age_s": 0, "validity_window_s": None, "now": NOW}
    d.update(kw)
    return d


def test_sweep_callback_cannot_rewrite_opportunity():
    tracker = OpportunityTracker()
    opp = tracker.record_refusal(key="k1", **_refusal_kw())
    other = tracker.record_refusal(key="k2", **_refusal_kw())

    def rejudge(o):
        o.entry_ref, o.direction = 1.0, -1
        other.state = "expired"
        return 0.1, f"token={SECRET} collapsed"

    expired = tracker.sweep(NOW, rejudge)
    # Mutation is an unreadable verdict: restored, abstains.
    assert opp.entry_ref == 100 and opp.direction == 1
    assert SECRET not in str(opp.history)
    assert other.state == "awaiting_confirmation"
    assert expired == []


def test_classify_boundary_rendering():
    state, _valid, reason = classify(
        direction=1, invalidation=99, live_bid=100, live_ask=100.2,
        conviction=0.3499)
    assert state == "expired" and "0.35 " not in reason


def test_counterfactual_fill_bar_tp_is_ambiguous_and_r_capped():
    bars = [{"time": "2026-01-01T00:01:00+00:00", "high": 103,
             "low": 99.5, "close": 102}]
    cf = evaluate_counterfactual(
        direction=1, entry=100, stop=99, targets=[102], bars=bars,
        missed_at=NOW)
    # TP may have printed before price ever reached the limit.
    assert cf.outcome == "ambiguous"
    bars = [{"time": "2026-01-01T00:01:00+00:00", "high": 100,
             "low": 99.999, "close": 100},
            {"time": "2026-01-01T00:02:00+00:00", "high": 10000,
             "low": 100, "close": 10000}]
    cf = evaluate_counterfactual(
        direction=1, entry=100, stop=99.9989, targets=[10000],
        bars=bars, missed_at=NOW)
    assert cf.outcome == "unresolved"  # foreign-scale 9e6 R
    # Honest sequence still wins.
    bars = [{"time": "2026-01-01T00:01:00+00:00", "high": 101,
             "low": 99.5, "close": 100.5},
            {"time": "2026-01-01T00:02:00+00:00", "high": 103,
             "low": 100.5, "close": 102}]
    cf = evaluate_counterfactual(
        direction=1, entry=100, stop=99, targets=[102], bars=bars,
        missed_at=NOW)
    assert cf.outcome == "tp1_hit" and cf.realized_r > 1.5


def test_avoidability_contradictions_boundary_secret():
    for cf in (
            Counterfactual(outcome="tp1_hit", tp1_hit=True,
                           entry_filled=True, realized_r=-0.5),
            Counterfactual(outcome="stop_hit", stop_hit=True,
                           entry_filled=True, realized_r=5.0),
            Counterfactual(outcome="no_entry", tp1_hit=True,
                           realized_r=5.0),
            Counterfactual(outcome="tp2_hit", tp1_hit=True,
                           tp2_hit=True, entry_filled=True,
                           realized_r=1e308)):
        assert classify_avoidability(
            reason_code="desk.x", counterfactual=cf)[0] \
            == "pending", cf
    verdict, reason = classify_avoidability(
        reason_code="risk.geometry",
        counterfactual=Counterfactual(
            outcome="tp1_hit", tp1_hit=True, entry_filled=True,
            realized_r=1.0),
        inv_x=0.4999, tgt_x=0.9999)
    assert verdict == "correct_refusal"
    assert "invalidation 0.4999x" in reason
    assert "target 0.9999x" in reason
    _v, reason = classify_avoidability(
        reason_code=f"token={SECRET}",
        counterfactual=Counterfactual(
            outcome="tp1_hit", tp1_hit=True, entry_filled=True,
            realized_r=1.0))
    assert SECRET not in reason


def test_missed_triple_read_epsilon_and_secret():
    class LyingFloat(float):
        calls: int = 0

        def __float__(self):
            LyingFloat.calls += 1
            return 10.0 if LyingFloat.calls <= 2 else 1e308

    tracker = MissedTracker()
    miss = tracker.record_miss(
        key="k", playbook="p", direction=1, entry_ref=100,
        invalidation=99, targets=[102], atr=1.0, trigger_tf="M5",
        score=LyingFloat(10.0), reason_code="desk.x",
        reason_detail=f"token={SECRET}", missed_at=NOW)
    assert miss.score == 10.0
    assert SECRET not in str(miss.to_dict())
    # Epsilon legs: a miss that can never resolve stays open.
    miss = tracker.record_miss(
        key="k2", playbook="p", direction=1, entry_ref=100,
        invalidation=99.99999, targets=[100.00001], atr=1.0,
        trigger_tf="M5", reason_code="desk.x", missed_at=NOW)
    assert miss.state == "resolved"
    assert tracker.get("k2") is None


def test_summary_lying_avoidability_counts_nothing():
    class LyingStr(str):
        def __hash__(self):
            return hash("avoidable")

        def __eq__(self, other):
            return other == "avoidable"

    tracker = MissedTracker()
    miss = tracker.record_miss(
        key="k", playbook="p", direction=1, entry_ref=100,
        invalidation=99, targets=[102], atr=1.0, trigger_tf="M5",
        reason_code="desk.x", missed_at=NOW)
    miss.avoidability = LyingStr("evil")
    miss.counterfactual = Counterfactual(
        outcome="tp1_hit", tp1_hit=True, entry_filled=True,
        realized_r=2.0)
    summary = tracker.summary()
    assert summary["avoidable"] == 0
    assert summary["avoidable_cost_r"] == 0.0


# ------------------------------------------------------- assessment
def test_assessment_confirmation_and_foreign_scale():
    # Honest producers set confirmed without measured
    # (order4a dispatch): confirmation stands.
    a = assess_opportunity(
        playbook="p", direction=1, entry=100, invalidation=99,
        broker_stop=99, targets=[102], lower_tf_confirmed=True,
        lower_tf_measured=False)
    assert a.entry_decision == "ready"
    # Foreign-scale target R / stop-on-entry never ready,
    # never a raise.
    a = assess_opportunity(
        playbook="p", direction=1, entry=100, invalidation=100,
        broker_stop=100, targets=[10000])
    assert a.entry_decision == "invalidated"
    a = assess_opportunity(
        playbook="p", direction=1, entry=100, invalidation=99,
        broker_stop=99, targets=[102], lower_tf_confirmed=True,
        lower_tf_measured=True)
    assert a.entry_decision == "ready"


def test_assessment_stateful_reasons_and_secret():
    class Stateful(list):
        n = 0

        def __iter__(self):
            Stateful.n += 1
            return iter(["ok"]) if Stateful.n == 1 \
                else iter([f"token={SECRET}"])

        def __len__(self):
            return 1

    a = assess_opportunity(
        playbook="p", direction=1, entry=100, invalidation=99,
        broker_stop=99, targets=[102], risk_class="HIGH",
        risk_reasons=Stateful(["ok"]))
    assert SECRET not in str(a.risk_reasons)


def test_dedupe_flood_labels_and_homoglyphs():
    groups = deduplicate_evidence(
        [f"piece{i}" for i in range(256)])
    assert len(groups) <= 32
    groups = deduplicate_evidence(
        ["trendline", "tr\u03b5ndline", "trend1ine",
         "directional", "confirmation", f"token={SECRET}"])
    assert [g.name for g in groups] == ["directional_confirmation"]
    assert SECRET not in str(groups)


# ------------------------------------------------------- scenario
def _propose(book, sid="s1", **kw):
    args = {"ts": "t", "family": "f", "route": None,
            "direction": 1, "horizon": "intraday",
            "clocks": {"formation_tf": "M5"},
            "geometry": {"entry": 100, "stop": 99,
                         "targets": [102]},
            "invalidation_terms": ["close beyond"]}
    args.update(kw)
    return book.propose_scenario(sid, **args)


def test_targets_planned_objective_gap_and_order():
    with pytest.raises(ValueError):
        targets_as_prices({"planned_objective": 105})
    assert scenario_geometry_reason(
        entry=100, stop=99,
        targets={"tp1": 102, "planned_objective": 99},
        direction=1) is not None
    assert scenario_geometry_reason(
        entry=100, stop=99, targets=[110, 101], direction=1) \
        is not None
    assert scenario_geometry_reason(
        entry=100, stop=99, targets=[101, 101], direction=1) \
        is not None
    assert scenario_geometry_reason(
        entry=100, stop=99, targets=[101, 105], direction=1) \
        is None
    a = {"scenario_id": "a", "direction": 1,
         "horizon": "intraday",
         "geometry": {"entry": 100, "stop": 99, "targets": [102]},
         "clocks": {"formation_tf": "M5"}}
    b = dict(a, direction=-1,
             geometry={"entry": 100, "stop": 101,
                       "targets": [98]})
    # A scenario never competes with itself.
    assert pair_relationship(a, b)[0] == "independent"


def test_propose_secret_fields_and_contradictory_refresh():
    book = ScenarioBook()
    records = _propose(
        book, geometry={"entry": 100, "stop": 99,
                        "targets": [102],
                        "zone_id": f"token={SECRET}"},
        stage=f"token={SECRET}", situation_id=f"token={SECRET}")
    assert SECRET not in str(book.scenarios)
    assert SECRET not in str(records)
    # Re-proposal under the same id with opposite direction is
    # not a refresh: its extras must not land on the long.
    _propose(book, direction=-1,
             geometry={"entry": 100, "stop": 101,
                       "targets": [98]},
             extras={"note": "short-note"})
    assert book.scenarios["s1"]["direction"] == 1
    assert "note" not in book.scenarios["s1"]
    # Journal-only sync note is redacted too.
    book.sync_scenario("s1", ts="t2", stage=f"token={SECRET}",
                       detail=f"token={SECRET}")
    assert SECRET not in str(book.scenarios["s1"]["history"])


def _sc(sid="a", **kw):
    d = {"scenario_id": sid, "family": "f", "direction": 1,
         "state": "proposed", "clocks": {"formation_tf": "M5"},
         "geometry": {"entry": 100, "stop": 99, "targets": [102]},
         "version": 1, "history": [],
         "standing": {"p": None, "peak_p": None,
                      "state": "intact"},
         "horizon": "intraday", "evidence_groups": [],
         "counter_evidence_groups": []}
    d.update(kw)
    return d


def _state_dict(**kw):
    d = {"kind": "scenario_book_state", "version": 1, "seq": 5,
         "scenarios": {"a": _sc()}, "closed": [],
         "relationships": {}}
    d.update(kw)
    return d


def test_restore_shapes_never_written():
    bad = [
        # Directionless non-thesis with insane geometry.
        _state_dict(scenarios={"a": _sc(
            direction=0,
            geometry={"entry": 100, "stop": 101,
                      "targets": [98]})}),
        # Thesis mirror with insane directional geometry.
        _state_dict(scenarios={"a": _sc(
            family="judgment_thesis",
            geometry={"entry": 100, "stop": 101,
                      "targets": [98]})}),
        # Entered with a ticket but no frozen context: the
        # book never writes that shape.
        _state_dict(scenarios={"a": _sc(state="entered",
                                       ticket=111)}),
        # Version 999 over an empty history.
        _state_dict(scenarios={"a": _sc(version=999)}),
        # Standing p with no peak.
        _state_dict(scenarios={"a": _sc(standing={
            "p": 0.9, "peak_p": None, "state": "intact"})}),
        # Parent that exists nowhere.
        _state_dict(scenarios={"a": _sc(
            parent_scenario_id="ghost")}),
        # Secret-bearing closed record / duplicate ticket.
        _state_dict(
            scenarios={"a": _sc(state="entered", ticket=111,
                                management_context={
                                    "ticket": 111})},
            closed=[_sc("c", state="closed",
                        close_reason="expired", ticket=111,
                        note=f"token={SECRET}")]),
        # Extra top-level secret key / secret saved_ts.
        _state_dict(api_key=SECRET),
        _state_dict(saved_ts=f"token={SECRET}"),
        # Deep-nested secret past the old scan depth.
        _state_dict(scenarios={"a": _sc(management={
            "a": {"b": {"c": {"d": {"e": {"f": {
                "api_key": SECRET}}}}}}})}),
    ]
    for state in bad:
        with pytest.raises(ScenarioBookStateError):
            ScenarioBook().restore(copy.deepcopy(state))
    # Honest entered shape restores.
    book = ScenarioBook()
    book.restore(_state_dict(scenarios={"a": _sc(
        state="entered", ticket=111,
        management_context={"ticket": 111})}))
    assert book.scenarios["a"]["state"] == "entered"


def test_score_contradictory_assessment_and_note_positions_trunc():
    book = ScenarioBook()
    _propose(book)
    records = book.cycle(ts="t2", assessment={
        "scenarios": [{"name": "bullish", "p": 0.9},
                      {"name": "bearish", "p": 0.9},
                      {"name": "range", "p": 0.9}],
        "winner": "bearish", "winner_p": 0.1, "margin": 0.9,
        "direction": -1})
    # Probabilities summing to 2.7 score nothing.
    assert book.scenarios["s1"]["standing"]["p"] is None
    assert records[0]["assessment"]["probabilities"] == {}
    # Duplicate side: junk first poisons the side, honest
    # second spelling does not resurrect it.
    records = book.cycle(ts="t3", assessment={
        "scenarios": [{"name": "bullish", "p": 5},
                      {"name": "Bullish", "p": 0.9}]})
    assert book.scenarios["s1"]["standing"]["p"] is None
    # Oversized ticket list: truncation must not close a
    # position whose ticket sits past the slice.
    setup = TrackedSetup(
        setup_id="pos:1", parent_setup_id="pos:0", playbook="p",
        route="r", direction=1, entry_ref=100.0,
        invalidation=99.0, targets=[102.0], ticket=111)
    book2 = ScenarioBook()
    book2.propose_from_setup(setup, ts=1)
    book2.sync_setup(setup, ts=2, stage=STAGE_FILLED)
    book2.cycle(ts=3, open_tickets=list(range(1000, 101000))
                + [111])
    assert "pos:1" in book2.scenarios


def test_setup_secret_flood_and_alert_swap():
    setup = TrackedSetup(
        setup_id="x:1", parent_setup_id="pos:0", playbook="p",
        route="r", direction=1, entry_ref=100.0,
        invalidation=99.0, targets=[102.0], ticket=222)
    setup.alert_id = f"token={SECRET}"
    book = ScenarioBook()
    book.propose_from_setup(
        setup, ts=1, authority=f"token={SECRET}",
        evidence_groups=[f"g{i}" for i in range(300)])
    assert SECRET not in str(book.scenarios)
    assert len(book.scenarios["x:1"]["evidence_groups"]) <= 64
    book.sync_setup(setup, ts=2, stage=STAGE_FILLED)
    frozen_alert = book.scenarios["x:1"]["alert_id"]
    setup.alert_id = "other-alert"
    book.sync_setup(setup, ts=3, stage=STAGE_FILLED)
    # Entered identity is frozen with the management context.
    assert book.scenarios["x:1"]["alert_id"] == frozen_alert
    # Journal-only sync detail redacted.
    book2 = ScenarioBook()
    setup2 = TrackedSetup(
        setup_id="y:1", parent_setup_id="pos:0", playbook="p",
        route="r", direction=1, entry_ref=100.0,
        invalidation=99.0, targets=[102.0])
    book2.propose_from_setup(setup2, ts=1)
    book2.sync_setup(setup2, ts=2, stage=STAGE_EVALUATED,
                     detail=f"token={SECRET}")
    assert SECRET not in str(book2.scenarios)


def test_composed_forged_cannot_fund_a_take():
    """Copied outcomes + contradictory cell + relabelled
    forecaster + fill-bar TP + contradictory assessment,
    composed: no proven cell, one voice, ambiguous CF, no p."""
    states = [_state() for _ in range(5)]
    outs = [NS(signal=NS(index=0, direction=1), r_net=1.0)
            for _ in range(30)]
    m = measure_map(outs, states)
    assert m["session"]["london"]["n"] == 1
    hg = derive_hunting_ground(m, overall_avg_r=0.0)
    assert hg.bonuses == {}

    class HS:
        def __init__(self, tag):
            self.tag = tag

        def rank(self, direction, index):
            other.tag = "distinct"
            return 99.0

    other = NS(tag="same", rank=lambda d, i: 99.0)
    bonus, _ = forecast_bonuses(
        0, 1, NS(scores={24: HS("same"), 72: other}),
        ConfluenceConfig())
    assert bonus == ConfluenceConfig().bonus_forecast_single
    cf = evaluate_counterfactual(
        direction=1, entry=100, stop=99, targets=[102],
        bars=[{"time": "2026-01-01T00:01:00+00:00", "high": 103,
               "low": 99.5, "close": 102}], missed_at=NOW)
    assert cf.outcome == "ambiguous"
    assert classify_avoidability(
        reason_code="desk.x", counterfactual=cf)[0] == "pending"
