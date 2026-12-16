"""Census4 slice C: validity/conviction degenerate audit.

Dead conviction must never resurrect (neutral decay, supportive
evidence, re-registration, terminal stamping), forged/subclass/
uninitialized aggregates revalidate at the judging boundary,
movers/history are never aliased, and clock/age tricks (wrong
entry clock, forged validity window) fail closed.
"""
import json
import math
from datetime import datetime, timezone

from goldenswing.execution import candidate_lifecycle as CL
from goldenswing.execution import conviction as C
from goldenswing.execution import opportunity as O
from goldenswing.execution import validity as V
from goldenswing.execution.setup_lifecycle import (
    SetupLifecycleStore,
    TrackedSetup,
)

NAN, INF, HUGE = float("nan"), float("inf"), 10 ** 400
NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


# ---------------------------------------------------------- resurrection

def test_dead_state_never_resurrects_on_neutral_or_support():
    state = V.ValidityState(prior=0.6, log_odds=-3.0)
    assert not state.alive
    for _ in range(5):  # neutral decay toward 0.5 revived it
        verdict = V.rejudge(state, [V.Evidence("age", 0.0)],
                            V.EvidenceWeights())
        assert not verdict.alive
    verdict = V.rejudge(
        state, [V.Evidence("structure", 1.0, force=5.0)],
        V.EvidenceWeights())
    assert not verdict.alive
    assert state.conviction < V.KILL_CONVICTION


def test_breach_kill_is_terminal_for_the_state():
    state = V.ValidityState(prior=0.95)
    verdict = V.rejudge(
        state,
        [V.Evidence("invalidation_breach", -1.0, force=-4.0)],
        V.EvidenceWeights())
    assert not verdict.alive
    # Caller crashed before the terminal transition; the next
    # bar's supportive context must not resurrect the setup.
    verdict = V.rejudge(
        state, [V.Evidence("structure", 1.0, force=2.0)],
        V.EvidenceWeights())
    assert not verdict.alive


def test_live_state_still_recovers_above_the_floor():
    state = V.ValidityState(prior=0.6)
    V.rejudge(state, [V.Evidence("structure", -1.0)],
              V.EvidenceWeights())
    low = state.conviction
    assert low >= V.KILL_CONVICTION
    verdict = V.rejudge(state, [V.Evidence("structure", 1.0)],
                        V.EvidenceWeights())
    assert verdict.alive and verdict.conviction > low


# ------------------------------------------------- forged judging boundary

def test_subclass_state_and_weights_cannot_lie():
    class EvilState(V.ValidityState):
        @property
        def conviction(self):
            return 0.99

    class EvilWeights(V.EvidenceWeights):
        def weight(self, name):
            return 0.0

    state = EvilState(prior=0.6)
    verdict = V.rejudge(
        state,
        [V.Evidence("invalidation_breach", -1.0, force=-4.0)],
        EvilWeights())
    assert not verdict.alive
    assert verdict.conviction < V.KILL_CONVICTION


def test_uninitialized_state_and_weights_are_total():
    verdict = V.rejudge(V.ValidityState.__new__(V.ValidityState),
                        [], V.EvidenceWeights())
    assert verdict.alive  # plain prior, neutral context
    verdict = V.rejudge(
        V.ValidityState(), [V.Evidence("structure", -1.0)],
        V.EvidenceWeights.__new__(V.EvidenceWeights))
    assert math.isfinite(verdict.conviction)
    assert V.Verdict.__new__(V.Verdict).kill_detail()
    assert V.Verdict.__new__(V.Verdict).weakest()


def test_evil_history_container_cannot_crash_or_half_apply():
    class EvilList(list):
        def append(self, item):
            raise RuntimeError("boom")

    state = V.ValidityState()
    state.history = EvilList()
    verdict = V.rejudge(state, [], V.EvidenceWeights())
    assert verdict.alive
    assert type(state.history) is list and len(state.history) == 1


def test_duplicate_force_tie_fails_closed_not_order_dependent():
    for order in ((10.0, -10.0), (-10.0, 10.0)):
        state = V.ValidityState(prior=0.6)
        verdict = V.rejudge(
            state,
            [V.Evidence("structure", 0.0, force=f) for f in order],
            V.EvidenceWeights())
        assert not verdict.alive, order


def test_movers_and_history_are_never_aliased():
    state = V.ValidityState()
    verdict = V.rejudge(state, [V.Evidence("structure", -1.0)],
                        V.EvidenceWeights())
    verdict.movers[0]["contribution"] = 999.0
    assert state.last_movers[0]["contribution"] != 999.0
    hist = [{"a": 1}]
    state2 = V.ValidityState(history=hist)
    hist[0]["a"] = 99
    assert state2.history[0]["a"] == 1
    # Forged movers never reach persistence as NaN/objects.
    state.last_movers = [{"name": "x", "contribution": NAN,
                          "value": INF, "weight": "9",
                          "detail": object()}]
    json.dumps(state.to_dict(), allow_nan=False)


def test_surrogate_evidence_text_is_cleaned():
    ev = V.Evidence("structure", -1.0, "bad \ud800 detail")
    state = V.ValidityState()
    verdict = V.rejudge(state, [ev], V.EvidenceWeights())
    verdict.kill_detail().encode("utf-8")
    json.dumps(state.to_dict()).encode("utf-8")


def test_bars_judged_saturates_never_wraps():
    state = V.ValidityState(bars_judged=10 ** 9)
    V.rejudge(state, [], V.EvidenceWeights())
    V.rejudge(state, [], V.EvidenceWeights())
    assert state.bars_judged == 10 ** 9


def test_learn_neutral_evidence_counts_no_outcome():
    weights = V.EvidenceWeights()
    deltas = weights.learn([V.Evidence("structure", 0.0)],
                           conviction=0.5, outcome_valid=True)
    assert deltas == {} and weights.outcomes == 0


# ------------------------------------------------------- producer clocks

def test_rescore_zero_score_is_not_support():
    ev = {e.name: e for e in V.gather_evidence(
        {"direction": 1, "current_score": 0.0})}
    assert ev["rescore"].value < 0


def test_entry_clock_frame_never_reads_a_different_clock():
    frame = {"open": [100.0] * 10, "high": [101.0] * 10,
             "low": [89.0] * 10, "close": [90.0] * 10}
    ev = {e.name: e for e in V.gather_evidence(
        {"direction": 1, "level": 95.0, "price": 90.0, "atr": 2.0,
         "entry_tf": "M5", "frames": {"H1": frame},
         "kind": "stop"})}
    # H1 bodies must not be journaled as an M5 displacement read.
    assert "opposing_displacement" not in ev


def test_producer_cannot_mutate_context_for_later_producers():
    def vandal(ctx):
        ctx["price"] = 1.0
        ctx["direction"] = -1
        return V.Evidence("vandal", 0.0)

    V.register_producer(vandal)
    try:
        ctx = {"direction": 1, "level": 100.0,
               "invalidation": 95.0, "price": 90.0}
        ev = {e.name: e for e in V.gather_evidence(ctx)}
        assert ctx["price"] == 90.0 and ctx["direction"] == 1
        assert ev["invalidation_breach"].force == -4.0
    finally:
        V._PRODUCERS.remove(vandal)


# ------------------------------------------------------------ opportunity

def _tracker():
    tracker = O.OpportunityTracker()
    tracker.record_refusal(
        key="k", playbook="p", direction=1, entry_ref=100.0,
        invalidation=95.0, targets=[110.0], atr=2.0,
        trigger_tf="M15", alert_id="a", setup_key=None,
        bid=101.0, ask=101.2, order_type="limit", age_s=0,
        validity_window_s=None, now=NOW)
    return tracker


def test_sweep_junk_conviction_abstains_never_crashes_or_clamps():
    for conv in (HUGE, 2.0, -5.0, "0.1", True, NAN, INF):
        tracker = _tracker()
        expired = tracker.sweep(
            NOW, rejudge=lambda opp, c=conv: (c, "d"))
        assert expired == [], conv
        assert tracker.get("k").state == O.OPP_AWAITING_CONFIRMATION


def test_sweep_callback_terminal_state_is_not_overwritten():
    tracker = _tracker()

    def cb(opp):
        opp._record(O.OPP_EXPIRED, NOW, "callback terminal")
        return (0.1, "collapse")

    assert tracker.sweep(NOW, rejudge=cb) == []
    assert tracker.get("k").history[-1]["detail"] == \
        "callback terminal"


def test_rerefusal_updates_clock_targets_and_sanitizes_count():
    tracker = _tracker()
    opp = tracker.get("k")
    opp.re_evaluations = "junk"  # forged count crashed the path
    opp.expires_at = NOW          # forged clock expiry
    out = tracker.record_refusal(
        key="k", playbook="p", direction=1, entry_ref=100.0,
        invalidation=95.0, targets=[120.0], atr=9.0,
        trigger_tf="H4", alert_id="b", setup_key="new",
        bid=101.0, ask=101.2, order_type="stop", age_s=5,
        validity_window_s=None, now=NOW)
    assert out.targets == [120.0] and out.atr == 9.0
    assert out.trigger_tf == "H4" and out.setup_key == "new"
    assert out.expires_at is None
    assert isinstance(out.re_evaluations, int)


# ------------------------------------------------- candidate provenance

def test_forged_validity_window_cannot_stamp_ancient_fresh():
    eligible, code, _ = CL.assess_eligibility(
        source="live_close", touch_age_bars=10 ** 6,
        validity_window_bars=10 ** 9)
    assert not eligible and code == CL.CODE_STALE_CANDIDATE
    block = CL.provenance_block(
        key="k", formation_ts=None, touch_ts=None, created_ts=None,
        evaluated_bar_ts=None, evaluation_ts=None,
        source="live_close", touch_age_bars=99999,
        validity_window_bars=10 ** 9, eligible=True,
        eligibility_code=None)
    assert block["execution_eligible"] is False
    assert block["validity_window_bars"] is None


def test_instance_key_identity_is_canonical_and_deterministic():
    assert CL.instance_key(" p ", pattern_ts="t", direction=1,
                           level=100.0) == CL.instance_key(
        "p", pattern_ts="t", direction=1, level=100.0)
    for ts in (object(), ["t"], {"t": 1}):
        try:
            CL.instance_key("p", pattern_ts=ts, direction=1,
                            level=100.0)
        except (TypeError, ValueError):
            pass
        else:
            raise AssertionError(f"junk ts accepted: {ts!r}")


# ------------------------------------------------------- setup lifecycle

def _setup(**kw):
    base = {"setup_id": "s1", "parent_setup_id": "p1",
            "playbook": "pb", "route": "r", "direction": 1}
    base.update(kw)
    return TrackedSetup(**base)


def test_tracked_setup_conviction_aggregates_are_bounded():
    setup = _setup(conviction_log_odds=1e308,
                   conviction_prior=0.0, validity_bars=10 ** 9)
    assert setup.conviction_log_odds <= V.LOG_ODDS_MAX
    assert 0.05 <= setup.conviction_prior <= 0.95
    assert setup.validity_bars <= 10000
    setup = _setup(conviction_log_odds=-1e308,
                   conviction_prior=1.0)
    assert setup.conviction_log_odds >= -V.LOG_ODDS_MAX
    assert 0.05 <= setup.conviction_prior <= 0.95


def test_terminal_setup_never_resurrects_via_register_or_stamp(
        tmp_path):
    store = SetupLifecycleStore(tmp_path / "s.json")
    assert store.register(_setup(stage="expired"), ts="t") is False
    assert store.get("s1") is None
    assert store.register(_setup(), ts="t") is True
    assert store.transition("s1", "setup_armed", ts="t")
    assert store.transition("s1", "expired", ts="t")
    assert store.stamp_thesis("s1", "th", 1) is False
    assert store.get("s1").thesis_id is None


# ------------------------------------------------------------- conviction

def test_conviction_aggregates_must_be_consistent(monkeypatch):
    # A forged cell claiming more samples than the playbook
    # overall is not a measurement.
    forged = {
        "order_block": (
            {("asian", "d1_up"): (99999, 0.99, 5.0)},
            {},
            (173, 0.33, -0.338),
        )
    }
    monkeypatch.setattr(C, "CALIBRATION", forged)
    # Risk5c: a runtime-forged table is no measurement at
    # all (import anchor), not a fallback to its overall.
    assert C.conviction_for(
        "order_block", "asian", "d1_up") is None


def test_calibrated_table_multiplier_must_match_conviction(
        monkeypatch):
    table = {
        "n": 100, "overall_win": 0.5, "edges": [10.0, 20.0, 30.0],
        "bins": {q: {"n": 25, "win": 0.5, "conv": 0.99,
                     "mult": 10.0, "status": "calibrated"}
                 for q in ("Q1", "Q2", "Q3", "Q4")},
        "gate_passed": True, "gate": {"verdict": "pass"},
    }
    monkeypatch.setattr(C, "MEASURED_TABLES", {"inversion": table})
    result = C.calibrated_conviction("inversion", 50.0,
                                     mode="calibrated")
    assert result.multiplier == 1.0
    assert result.conviction == 0.5  # fixed passthrough
