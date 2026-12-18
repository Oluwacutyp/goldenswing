"""Order4 slice A audit: runner dispatch/signal gating, entry-gate
dedup identity, geometry/friction forged assessments, opportunity
assessment/tracker validation, executor validate holes.

Failing-first against base 52480f5: duplicate dispatch in run_bars,
executed counted on refusal, NaN/string/huge score + stale/future
index + bad direction reaching emit, truthy auto_dispatch, note_for
negative/bool/float index, empty-trigger dedup bypass, forged
geometry pass, hostile __float__/iterable raising, epsilon ATR,
unbounded targets, opportunity ready on junk geometry / forged
risk, tracker valid_at_execution=True on unreadable inputs,
unhashable keys raising, market order_price junk, wrong-side
targets, entry_ref=0 side blindness, non-ascii symbol, forged
epsilon friction, tiny-price friction.
"""
import math
from datetime import datetime, timezone
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

NAN = float("nan")
INF = float("inf")
NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)


class Hostile:
    def __float__(self):
        raise RuntimeError("boom")

    def __repr__(self):
        raise RuntimeError("boom-repr")


# ---------------------------------------------------------------- runner
# Order9a: placed truth carries the real handler shape
# (callbacks.py: lots @ price, ticket); a bare "✅ EXECUTE ok"
# is a phantom message and must not count as executed.
PLACED_MSG = ("✅ Execute LONG XAUUSD: 0.01 lots @ ~3700.0, "
              "stop 3690.0, risk 10 USD (ticket 7001).")


def _runner_stub(auto_execute=False, dispatch_msg=PLACED_MSG):
    import goldenswing.execution.runner as R
    r = object.__new__(R.LiveRunner)
    # Real config, not a namespace: run_bars/run_* re-validate the
    # cfg fail-closed on entry (config4c), so the fake must carry
    # validate() and every field the runner reads.
    r.cfg = R.RunnerConfig(instrument="XAUUSD", mode="swing",
                           min_score=60.0,
                           forecast_bundle_path=None,
                           hierarchy_required=False)
    # Mutate AFTER construction so junk auto_execute reaches the
    # _emit_alert exact-bool gate unvalidated (defense in depth);
    # entry points that re-validate coerce it back to False.
    r.cfg.auto_execute = auto_execute
    r._alerts = {}
    r.service = SimpleNamespace(
        process=lambda *a, **k: SimpleNamespace(alert_id="A1"))
    r.handler = SimpleNamespace(register_context=lambda *a, **k: None)
    calls = []

    def dispatch(data, alerts, owner_ok=False):
        calls.append(data)
        return SimpleNamespace(handled=True, message=dispatch_msg)

    r.registry = SimpleNamespace(dispatch=dispatch)
    r.journal = SimpleNamespace(log_note=lambda *a, **k: None)
    return r, calls


def _sig(**kw):
    d = {"score": 80.0, "index": 5, "direction": 1, "kind": "continuation",
             "entry_ref": 3700.0, "invalidation": 3690.0}
    d.update(kw)
    return SimpleNamespace(**d)


def _state():
    return SimpleNamespace(last_structure_event=None)


def _df(n=60):
    return pd.DataFrame(
        {"open": [3700.0] * n, "high": [3701.0] * n,
         "low": [3699.0] * n, "close": [3700.0] * n},
        index=pd.date_range("2026-12-15", periods=n, freq="h",
                            tz="UTC"))


@pytest.mark.parametrize("junk", ["false", "junk", 1, NAN, [True]])
def test_emit_auto_dispatch_exact_bool_only(junk):
    r, calls = _runner_stub(auto_execute=False)
    alert = r._emit_alert(_df(), _state(), _sig(), None, None,
                          auto_dispatch=junk)
    assert alert is not None
    assert calls == []


@pytest.mark.parametrize("junk", ["true", 1, NAN])
def test_emit_cfg_auto_execute_exact_bool_only(junk):
    r, calls = _runner_stub(auto_execute=junk)
    r._emit_alert(_df(), _state(), _sig(), None, None)
    assert calls == []


def test_runner_config_auto_execute_exact_bool_only():
    from goldenswing.execution.runner import RunnerConfig
    for junk in ("true", "false", 1, NAN, None):
        assert RunnerConfig(auto_execute=junk).validate() \
            .auto_execute is False
    assert RunnerConfig(auto_execute=True).validate() \
        .auto_execute is True


@pytest.mark.parametrize("kw", [
    {"score": NAN}, {"score": INF}, {"score": 1000.0},
    {"score": "80"}, {"score": True}, {"score": None},
    {"score": -1.0}, {"index": -1}, {"index": 9999},
    {"index": NAN}, {"index": 1.5}, {"index": True},
    {"index": "5"}, {"direction": 0}, {"direction": 2},
    {"direction": True}, {"direction": "1"}, {"direction": NAN},
])
def test_emit_junk_signal_never_emits_or_dispatches(kw):
    r, calls = _runner_stub(auto_execute=True)
    assert r._emit_alert(_df(), _state(), _sig(**kw),
                         None, None) is None
    assert calls == [] and r._alerts == {}


def _run_bars(monkeypatch, dispatch_msg, sig=None):
    import goldenswing.backtest.data as BD
    import goldenswing.execution.runner as R
    import goldenswing.features.engine as FE
    monkeypatch.setattr(FE, "read_and_featurize",
                        lambda df, peers: [_state()] * len(df))
    monkeypatch.setattr(BD, "load_peers", dict)
    monkeypatch.setattr(R, "_load_scorer",
                        lambda path, states: (None, "none"))
    r, calls = _runner_stub(auto_execute=True,
                            dispatch_msg=dispatch_msg)
    r.cfg.use_confluence = True
    r.cfg.journal_path = "journal.jsonl"
    r.paper = SimpleNamespace(
        advance=lambda bar: None, positions=list,
        account_state=lambda: SimpleNamespace(balance=10000.0))
    r.journal = SimpleNamespace(
        log_note=lambda *a, **k: None,
        performance=lambda: SimpleNamespace(
            aggregate=dict))
    r._build_handler = lambda executor: None
    sig = sig or _sig(index=5)
    cand = SimpleNamespace(base_score=80.0, signal_index=5,
                           outcome=SimpleNamespace(signal=sig))
    rep = SimpleNamespace(
        live_metrics={"trades": 0, "return_pct": 0.0, "pf": 0.0},
        scored={"pb": [SimpleNamespace(candidate=cand)]})
    r._get_engine = lambda: SimpleNamespace(run=lambda ctx: rep)
    r._get_playbooks = lambda: [SimpleNamespace(
        name="pb", live=True, live_threshold=60.0)]
    out = r.run_bars(_df(), max_bars=60, peers={})
    return out, calls


def test_run_bars_dispatches_once_and_counts_ok(monkeypatch):
    out, calls = _run_bars(monkeypatch, PLACED_MSG)
    assert len(calls) == 1
    assert out["alerts"] == 1 and out["executed"] == 1


def test_run_bars_refusal_not_counted_executed(monkeypatch):
    out, calls = _run_bars(monkeypatch, "⛔ EXECUTE refused — guard")
    assert len(calls) == 1
    assert out["alerts"] == 1 and out["executed"] == 0


@pytest.mark.parametrize("kw", [{"score": NAN}, {"score": "80"},
                                {"index": 0}, {"index": 9999},
                                {"direction": 0}])
def test_run_bars_junk_signal_gated(monkeypatch, kw):
    out, calls = _run_bars(monkeypatch, PLACED_MSG,
                           sig=_sig(**{"index": 5, **kw}))
    assert calls == [] and out["alerts"] == 0
    assert out["executed"] == 0


def _paper_bar(monkeypatch, sig, dispatch_msg=PLACED_MSG,
               t=50, floor=60.0):
    import goldenswing.execution.runner as R
    import goldenswing.features.engine as FE
    monkeypatch.setattr(FE, "read_and_featurize",
                        lambda df, peers: [_state()] * len(df))
    monkeypatch.setattr(R, "_load_scorer",
                        lambda path, states: (None, "none"))
    r, calls = _runner_stub(dispatch_msg=dispatch_msg)
    r.paper = SimpleNamespace(advance=lambda bar: None,
                              positions=list)
    pb = SimpleNamespace(name="pb",
                         live_signal=lambda states, t, df: [sig])
    engine = SimpleNamespace(
        gate_paper_signal=lambda pb, sig, ctx,
        hierarchy_verdict=None: (True, ""),
        score_live_signal=lambda pb, sig, ctx: (80.0, []))
    stats = {"gated": 0, "signals": 0, "alerts": 0, "executed": 0,
             "shadow": 0, "hierarchy_blocked": 0}
    r._paper_loop_bar(_df(), t, [pb], engine, None, {"pb"}, floor,
                      0, stats, {}, 1.0)
    return stats, calls


def test_paper_loop_counts_only_ok_dispatch(monkeypatch):
    stats, calls = _paper_bar(monkeypatch, _sig(index=50))
    assert len(calls) == 1 and stats["executed"] == 1
    stats, calls = _paper_bar(monkeypatch, _sig(index=50),
                              dispatch_msg="⛔ EXECUTE refused")
    assert len(calls) == 1 and stats["executed"] == 0
    assert stats["alerts"] == 1


@pytest.mark.parametrize("kw", [
    {"score": NAN}, {"score": INF}, {"score": 1000.0},
    {"score": "80"}, {"score": True}, {"index": 0},
    {"index": 9999}, {"index": -5}, {"index": NAN},
    {"direction": 0}, {"direction": "junk"},
])
def test_paper_loop_junk_signal_gated_no_raise(monkeypatch, kw):
    stats, calls = _paper_bar(
        monkeypatch, _sig(**{"index": 50, **kw}))
    assert calls == [] and stats["alerts"] == 0
    assert stats["executed"] == 0


def test_paper_loop_junk_score_floor_no_raise(monkeypatch):
    stats, _calls = _paper_bar(monkeypatch, _sig(index=50),
                              floor="junk")
    assert stats["executed"] == 1  # cfg floor stands


def test_note_for_exact_index_and_direction():
    from goldenswing.execution.runner import ForecasterScorer
    scorer = object.__new__(ForecasterScorer)
    scorer.probs = {"up": np.array([0.1, 0.5, 0.9]),
                    "dn": np.array([0.9, 0.5, 0.1])}
    ok = scorer.note_for(SimpleNamespace(direction=1, index=0))
    assert ok is not None and ok.prob_direction == 0.1
    ok = scorer.note_for(SimpleNamespace(direction=-1, index=2))
    assert ok is not None and ok.prob_direction == 0.1
    for direction, index in [(1, -1), (1, 3), (1, True), (1, 1.5),
                             (1, NAN), (1, "0"), (0, 0), (2, 0),
                             (True, 0), ("junk", 0), (NAN, 0),
                             (None, 0)]:
        assert scorer.note_for(SimpleNamespace(
            direction=direction, index=index)) is None
    assert scorer.note_for(SimpleNamespace()) is None
    assert scorer.note_for(None) is None


# ------------------------------------------------------------ entry gates
def test_entry_gate_empty_trigger_guards_fingerprint():
    from goldenswing.execution.entry_gates import EntryGate
    now = 1765800000.0
    g = EntryGate()
    g.record_open(now, "fp")  # empty trigger
    assert g.check_new_entry(now + 1, "fp") == (False, "duplicate")
    # pinned contract: a NAMED trigger after an identity-less
    # record is identifiable as a new event
    assert g.check_new_entry(now + 1, "fp",
                             trigger_key="t2")[0] is True
    # a different fingerprint is a different setup
    assert g.check_new_entry(now + 1, "other",
                             trigger_key="t2")[0] is True


def test_entry_gate_empty_trigger_check_guarded_by_record():
    from goldenswing.execution.entry_gates import EntryGate
    now = 1765800000.0
    g = EntryGate()
    g.record_open(now, "fp", trigger_key="t1")
    # identity-less check cannot prove a new event
    assert g.check_new_entry(now + 1, "fp") == (False, "duplicate")
    # new trigger at same levels is a re-form, still allowed
    assert g.check_new_entry(now + 1, "fp",
                             trigger_key="t2")[0] is True
    # same trigger, different fingerprint: different setup
    assert g.check_new_entry(now + 1, "other",
                             trigger_key="t1")[0] is True


def test_entry_gate_empty_fingerprint_guards_trigger():
    from goldenswing.execution.entry_gates import EntryGate
    now = 1765800000.0
    g = EntryGate()
    g.record_open(now, "fp", trigger_key="t1")
    # identity-less fingerprint check cannot prove a new setup
    assert g.check_new_entry(now + 1, "",
                             trigger_key="t1") == (False, "duplicate")
    assert g.check_new_entry(now + 1, "other",
                             trigger_key="t1")[0] is True


# ---------------------------------------------------------------- geometry
def _geo(**kw):
    from goldenswing.execution.geometry_floor import assess_geometry
    d = {"entry": 3700.0, "invalidation": 3690.0, "targets": [3720.0],
             "direction": 1, "atr": 10.0}
    d.update(kw)
    return assess_geometry(**d)


def test_geometry_sane_still_passes():
    assert _geo().refused is False
    assert _geo(targets=None).refused is False
    assert _geo(targets=3720.0).refused is False


def test_geometry_forged_assessment_refused():
    from goldenswing.execution.geometry_floor import (
        GeometryAssessment,
        floor_verdict_line,
    )
    for kw in ({"refused": False},
               {"refused": 0},
               {"refused": "false"},
               {"refused": False, "inv_x": 0.01, "tgt_x": 0.01,
                "atr": 10.0, "inv_distance": 0.1,
                "tgt_distance": 0.1},
               {"refused": False, "inv_x": 5.0, "tgt_x": 5.0},
               {"refused": False, "inv_x": 1.0, "tgt_x": 2.0,
                "atr": 10.0, "inv_distance": 1.0,
                "tgt_distance": 20.0},  # inv ratio inconsistent
               {"refused": False, "inv_x": 1.0, "tgt_x": 2.0,
                "atr": 1e-9, "inv_distance": 1e-9,
                "tgt_distance": 2e-9},  # epsilon consistent
               ):
        geo = GeometryAssessment(**kw)
        assert geo.refused is True, kw
        assert geo.reason_code == "risk.geometry"
        assert "Refused" in floor_verdict_line(geo)
    legit = GeometryAssessment(
        refused=False, atr=10.0, inv_distance=10.0,
        tgt_distance=20.0, range_distance=30.0, inv_x=1.0,
        tgt_x=2.0, range_x=3.0)
    assert legit.refused is False


def test_geometry_hostile_inputs_never_raise():
    assert _geo(entry=Hostile()).refused is True
    assert _geo(atr=Hostile()).refused is True
    assert _geo(targets=[Hostile()]).refused is True

    class HostileIter:
        def __iter__(self):
            raise RuntimeError("boom")

    assert _geo(targets=HostileIter()).refused is True


def test_geometry_epsilon_atr_and_magnitude_caps():
    # epsilon ATR minting huge x-multiples
    assert _geo(atr=1e-12).refused is True
    assert _geo(entry=3700.0, invalidation=3699.9999999,
                targets=[3700.0000001], atr=1e-9).refused is True
    # magnitude caps
    assert _geo(entry=10000001.0, invalidation=9999990.0,
                targets=[10000100.0], atr=10.0).refused is True
    assert _geo(targets=[1e308]).refused is True
    assert _geo(atr=1e308).refused is True
    # tiny prices
    assert _geo(entry=0.0001, invalidation=9e-05,
                targets=[0.0002], atr=1e-05).refused is True
    # bounded targets
    assert _geo(targets=[3720.0] * 100).refused is True


# ---------------------------------------------------------------- friction
def test_friction_forged_epsilon_and_tiny_price():
    from goldenswing.execution.friction_gate import (
        FrictionAssessment,
        assess_entry_friction,
    )
    forged = FrictionAssessment(refused=False, spread_price=1e-6,
                                stop_distance=1e-5, ratio=0.1)
    assert forged.refused is True
    legit = FrictionAssessment(refused=False, spread_price=0.24,
                               stop_distance=10.0, ratio=0.024)
    assert legit.refused is False
    # tiny-price geometry: epsilon spread/stop at a 0.001 entry
    a = assess_entry_friction(entry=0.001, stop=0.0009,
                              spread_price=1e-6)
    assert a.refused is True
    a = assess_entry_friction(entry=0.00005, stop=0.00004,
                              spread_price=1e-6)
    assert a.refused is True
    # sane still passes
    a = assess_entry_friction(entry=3700.0, stop=3690.0,
                              spread_price=0.24)
    assert a.refused is False


# ------------------------------------------------------- opportunity assess
def _assess(**kw):
    from goldenswing.execution.opportunity_assessment import assess_opportunity
    d = {"playbook": "pb", "direction": 1, "entry": 3700.0,
             "invalidation": 3690.0, "broker_stop": 3688.0,
             "targets": [3720.0]}
    d.update(kw)
    return assess_opportunity(**d)


def test_assessment_sane_ready():
    a = _assess()
    assert a.entry_decision == "ready"
    assert a.direction == 1 and a.targets == [3720.0]
    # targetless + unknown invalidation level stay legitimate
    a = _assess(targets=[], invalidation=0.0)
    assert a.entry_decision == "ready"


@pytest.mark.parametrize("kw", [
    {"direction": 0}, {"direction": 2}, {"direction": True},
    {"direction": "1"}, {"direction": 1.9}, {"direction": NAN},
    {"entry": NAN}, {"entry": INF}, {"entry": "3700"},
    {"entry": -3700.0}, {"entry": 1e308}, {"entry": 0.0},
    {"invalidation": 3710.0}, {"invalidation": NAN},
    {"broker_stop": 3710.0}, {"broker_stop": NAN},
    {"broker_stop": 3700.0}, {"targets": [NAN]},
    {"targets": [3690.0]}, {"targets": "3720"},
    {"targets": [3720.0] * 100}, {"playbook": None},
    {"playbook": 123}, {"playbook": ""},
    {"lower_tf_measured": True, "lower_tf_confirmed": "false"},
    {"lower_tf_measured": "false", "lower_tf_confirmed": False},
    {"lower_tf_measured": 1, "lower_tf_confirmed": 0},
    {"first_touch_declared": "false"},
])
def test_assessment_junk_never_ready_no_raise(kw):
    a = _assess(**kw)
    assert a.entry_decision != "ready"
    assert a.risk_class in ("LOW", "MEDIUM", "HIGH")
    assert math.isfinite(a.entry) and math.isfinite(a.broker_stop)
    assert all(math.isfinite(t) for t in a.targets)


def test_assessment_confirmation_contract_preserved():
    a = _assess(lower_tf_measured=True, lower_tf_confirmed=False)
    assert a.entry_decision == "wait_for_confirmation"
    a = _assess(lower_tf_measured=True, lower_tf_confirmed=True)
    assert a.entry_decision == "ready"
    a = _assess(lower_tf_measured=False, lower_tf_confirmed=False)
    assert a.entry_decision == "ready"


def test_assessment_risk_forge():
    # caller-minted LOW over geometry the classifier calls HIGH
    # (tp1 inside the R floor) must not stand
    a = _assess(targets=[3701.0], risk_class="LOW", risk_reasons=[])
    assert a.risk_class == "HIGH"
    # junk class / reasons never ride through verbatim
    a = _assess(risk_class="junk", risk_reasons=["x"])
    assert a.risk_class in ("MEDIUM", "HIGH")
    a = _assess(risk_class="LOW", risk_reasons="junk")
    assert a.risk_class in ("MEDIUM", "HIGH")
    a = _assess(risk_class="LOW", risk_reasons=[123, None])
    assert a.risk_class in ("MEDIUM", "HIGH")
    # a genuine desk HIGH with reasons is preserved
    a = _assess(risk_class="HIGH", risk_reasons=["htf_disagrees"])
    assert a.risk_class == "HIGH"
    assert "htf_disagrees" in a.risk_reasons


def test_deduplicate_evidence_junk():
    from goldenswing.execution.opportunity_assessment import deduplicate_evidence
    assert deduplicate_evidence("trendline") == []
    groups = deduplicate_evidence(
        ["trendline", "fib_flip", None, 123, ""])
    assert len(groups) == 1
    assert groups[0].kind == "directional"
    assert deduplicate_evidence(None) == []


# ------------------------------------------------------ opportunity tracker
def _classify(**kw):
    from goldenswing.execution.opportunity import classify
    d = {"direction": 1, "invalidation": 3690.0, "live_bid": 3695.0,
             "live_ask": 3695.24}
    d.update(kw)
    return classify(**d)


def test_classify_sane_and_breach():
    state, valid, _ = _classify()
    assert state == "awaiting_confirmation" and valid is True
    state, valid, _ = _classify(live_bid=3689.0)
    assert state == "expired" and valid is False


@pytest.mark.parametrize("kw", [
    {"live_bid": NAN}, {"live_bid": None}, {"live_bid": "junk"},
    {"live_bid": True}, {"live_bid": -5.0},
    {"invalidation": NAN}, {"invalidation": INF},
    {"direction": 0}, {"direction": 2}, {"direction": True},
    {"direction": "1"}, {"direction": NAN},
    {"conviction": NAN}, {"conviction": INF},
    {"conviction": "junk"}, {"conviction": 2.0},
    {"conviction": -1.0}, {"conviction": True},
])
def test_classify_unreadable_never_valid(kw):
    _state, valid, _reason = _classify(**kw)
    assert valid is False


def test_classify_junk_evidence_fields_no_raise():
    state, _valid, _ = _classify(conviction=0.1,
                                re_evaluations="junk",
                                age_s="junk")
    assert state == "expired"


def _record(tracker, **kw):
    d = {"key": "k1", "playbook": "pb", "direction": 1,
             "entry_ref": 3700.0, "invalidation": 3690.0,
             "targets": [3720.0], "atr": 10.0, "trigger_tf": "M15",
             "alert_id": "A1", "setup_key": "s1", "bid": 3695.0,
             "ask": 3695.24, "order_type": "limit", "age_s": 60.0,
             "validity_window_s": 3600.0, "now": NOW}
    d.update(kw)
    return tracker.record_refusal(**d)


def test_tracker_sane_record_awaiting_valid():
    from goldenswing.execution.opportunity import OpportunityTracker
    opp = _record(OpportunityTracker())
    assert opp.state == "awaiting_confirmation"
    assert opp.valid_at_execution is True


@pytest.mark.parametrize("kw", [
    {"bid": NAN}, {"invalidation": NAN}, {"direction": 0},
    {"direction": "1"}, {"direction": True},
    {"entry_ref": NAN}, {"entry_ref": "3700"}, {"atr": NAN},
    {"atr": "junk"}, {"targets": "3720"}, {"targets": [NAN]},
    {"targets": [3690.0]}, {"now": "junk"}, {"key": None},
    {"key": 123}, {"key": ""}, {"playbook": None},
    {"entry_ref": 3680.0},  # invalidation wrong side of entry
])
def test_tracker_junk_record_never_valid_no_raise(kw):
    from goldenswing.execution.opportunity import OpportunityTracker
    tracker = OpportunityTracker()
    opp = _record(tracker, **kw)
    assert opp.valid_at_execution is not True
    assert opp.state == "expired" or kw.get("bid") is not None \
        and math.isnan(kw["bid"])


def test_tracker_unhashable_key_no_raise():
    from goldenswing.execution.opportunity import OpportunityTracker
    tracker = OpportunityTracker()
    opp = _record(tracker, key=["unhashable"])
    assert opp.valid_at_execution is not True
    assert tracker.get(["unhashable"]) is None
    assert tracker.link_candidate(["unhashable"]) is None
    assert tracker.get(None) is None


def test_tracker_mismatched_geometry_same_key_not_merged():
    from goldenswing.execution.opportunity import OpportunityTracker
    tracker = OpportunityTracker()
    first = _record(tracker)
    assert first.state == "awaiting_confirmation"
    second = _record(tracker, entry_ref=3800.0,
                     invalidation=3790.0, targets=[3820.0],
                     bid=3795.0, ask=3795.24)
    assert second.valid_at_execution is not True
    # the original opportunity is untouched
    assert tracker.get("k1").entry_ref == 3700.0
    assert tracker.get("k1").re_evaluations == 0


# ---------------------------------------------------------------- executor
def _req(**kw):
    from goldenswing.execution.executor import OrderRequest
    d = {"symbol": "XAUUSD", "direction": 1, "volume": 0.01,
             "stop_loss": 3690.0, "entry_ref": 3700.0,
             "take_profit": 3720.0, "targets": [3720.0]}
    d.update(kw)
    return OrderRequest(**d)


def _validate(**kw):
    from goldenswing.execution.executor import validate_order_request
    return validate_order_request(_req(**kw))


def test_executor_sane_passes():
    assert _validate() is None
    assert _validate(order_kind="limit", order_price=3680.0,
                     stop_loss=3670.0) is None


@pytest.mark.parametrize("price", [NAN, INF, -5.0, True, "3700",
                                   1e-9])
def test_executor_market_order_price_junk_refused(price):
    refusal = _validate(order_price=price)
    assert refusal is not None and not refusal.ok


@pytest.mark.parametrize("targets", [[3690.0], [3700.0],
                                     [3700.0000001], [3720.0, 3695.0]])
def test_executor_targets_side_and_epsilon(targets):
    refusal = _validate(targets=targets)
    assert refusal is not None and not refusal.ok


def test_executor_entry_ref_absent_side_checks():
    # long with stop above TP and no entry reference
    refusal = _validate(entry_ref=0.0, stop_loss=3710.0,
                        take_profit=3690.0, targets=[])
    assert refusal is not None and not refusal.ok
    # long target below stop, no entry reference
    refusal = _validate(entry_ref=0.0, targets=[1.0],
                        take_profit=None)
    assert refusal is not None and not refusal.ok
    # pending with no effective price at all
    refusal = _validate(order_kind="limit", order_price=0.0,
                        entry_ref=0.0, stop_loss=3710.0)
    assert refusal is not None and not refusal.ok
    # coherent stop/TP relationship without entry_ref still passes
    assert _validate(entry_ref=0.0) is None
    assert _validate(entry_ref=0.0, direction=-1,
                     stop_loss=3710.0, take_profit=3680.0,
                     targets=[3680.0]) is None


def test_executor_ascii_symbol_only():
    refusal = _validate(symbol="ééééé")
    assert refusal is not None and not refusal.ok
    assert _validate(symbol="XAUUSDm") is None
    assert _validate(symbol="EURUSD.x") is None
