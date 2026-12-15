"""Validity lane 2: corrupt reads are absent, never support,
never a force kill, never learned from."""
import math

from goldenswing.execution import validity as V

NAN, INF = float("nan"), float("inf")


def _names(ctx):
    return {e.name: e for e in V.gather_evidence(ctx)}


def test_nan_price_never_force_kills():
    ev = _names({"direction": 1, "level": 100.0,
                 "invalidation": 95.0, "price": NAN, "atr": 2.0,
                 "zone": (98.0, 102.0), "target": 110.0})
    assert "invalidation_breach" not in ev
    assert "level_integrity" not in ev
    state = V.ValidityState(prior=0.6)
    verdict = V.rejudge(state, list(ev.values()),
                        V.EvidenceWeights())
    assert verdict.alive


def test_negative_atr_fabricates_no_support():
    ev = _names({"direction": 1, "level": 100.0,
                 "invalidation": 95.0, "price": 90.0,
                 "atr": -2.0, "zone": (98.0, 102.0)})
    # Scale reads abstain; the close-through-invalidation
    # fact needs no ATR and must not be suppressed by it.
    assert set(ev) == {"invalidation_breach"}
    assert ev["invalidation_breach"].force == -4.0


def test_direction_exactly_pm1():
    for d in (0, 2, 1.9, True, "1", NAN, None):
        ev = _names({"direction": d, "level": 100.0,
                     "invalidation": 95.0, "price": 90.0,
                     "atr": 2.0, "zone": (98.0, 102.0),
                     "regime_direction": 1})
        assert "invalidation_breach" not in ev
        assert "regime" not in ev


def test_corrupt_bars_void_frame_reads():
    frame = {"close": [100.0] * 39 + [INF],
             "high": [101.0] * 60, "low": [99.0] * 60,
             "open": [100.0] * 60}
    ev = _names({"direction": 1, "atr": 2.0, "entry_tf": "H4",
                 "frames": {"H4": frame}})
    assert "bias_alignment" not in ev
    assert "opposing_displacement" not in ev


def test_evidence_and_state_total_on_junk():
    assert V.Evidence("x", True).value == 0.0
    assert V.Evidence("x", "bad", force="bad").force == 0.0
    assert V.Evidence(["x"], 0.5).name == "unknown"
    assert V.Evidence("x", 0.0, force=1e308).force == V.FORCE_MAX
    assert V.ValidityState(prior="bad").prior == 0.6
    assert V.ValidityState(prior=True).prior == 0.6
    assert V.ValidityState(log_odds="bad").alive
    assert V.ValidityState(bars_judged="x").to_dict()[
        "bars_judged"] == 0
    assert V.ValidityState.from_score(True).prior == 0.6


def test_learn_exact_shapes_only():
    for kw in ({"lr": NAN}, {"lr": INF}, {"lr": -1.0},
               {"outcome_valid": "false"}):
        w = V.EvidenceWeights()
        args = {"conviction": 0.5, "outcome_valid": True}
        args.update(kw)
        assert w.learn([V.Evidence("a", 1.0)], **args) == {}
        assert w.outcomes == 0
    assert V.EvidenceWeights().learn(
        None, conviction=0.5, outcome_valid=True) == {}
    assert V.EvidenceWeights().learn(
        ["junk"], conviction=0.5, outcome_valid=True) == {}


def test_rejudge_total_and_force_not_diluted():
    state = V.ValidityState(prior=0.9)
    verdict = V.rejudge(state, [
        V.Evidence("invalidation_breach", -1.0, force=-4.0),
        V.Evidence("invalidation_breach", 0.0)],
        V.EvidenceWeights())
    assert not verdict.alive
    assert V.rejudge(V.ValidityState(), None, None).alive
    assert V.rejudge(V.ValidityState(), [object()], None).alive
    assert math.isfinite(state.log_odds)


def test_gather_total_on_junk_ctx():
    assert V.gather_evidence(None) == []
    assert V.gather_evidence({"direction": 1,
                              "extra": "junk"}) == [
        e for e in V.gather_evidence({"direction": 1})]
    for ctx in ({"direction": 1, "touches": 1.9},
                {"direction": 1, "hour_utc": 24},
                {"direction": 1, "regime_direction": 2},
                {"direction": 1, "bars_in_zone": -1},
                {"direction": 1, "age_bars": "3"}):
        assert V.gather_evidence(ctx) == []


def test_inverted_zone_and_wrong_side_invalidation_absent():
    ev = _names({"direction": 1, "level": 100.0, "price": 100.0,
                 "zone": (102.0, 98.0), "atr": 2.0})
    assert "level_integrity" not in ev
    ev = _names({"direction": 1, "level": 100.0, "price": 90.0,
                 "invalidation": 105.0, "atr": 2.0})
    assert "invalidation_breach" not in ev


def test_opportunity_sweep_nan_conviction_abstains():
    from datetime import datetime, timezone

    from goldenswing.execution.opportunity import Opportunity, OpportunityTracker
    tracker = OpportunityTracker()
    from goldenswing.execution.opportunity import OPP_AWAITING_CONFIRMATION
    opp = Opportunity(key="k", playbook="p", direction=1,
                      entry_ref=100.0, invalidation=95.0,
                      targets=[110.0], atr=2.0, trigger_tf="H1",
                      alert_id="a", setup_key=None,
                      state=OPP_AWAITING_CONFIRMATION)
    tracker._live["k"] = opp
    now = datetime.now(timezone.utc)
    assert tracker.sweep(now, rejudge=lambda o: (NAN, "x")) == []
    assert tracker.sweep(now, rejudge=lambda o: "junk") == []
    assert tracker.sweep(
        now, rejudge=lambda o: (_ for _ in ()).throw(
            RuntimeError())) == []
    expired = tracker.sweep(now, rejudge=lambda o: (0.1, "dead"))
    assert expired == [opp]
