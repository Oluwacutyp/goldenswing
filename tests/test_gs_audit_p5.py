"""GoldenSwing audit P5 — learning and research governance.

Pins, failing-first on base a25345c1:
- the gates are predeclared (named, versioned, frozen) before any
  evaluation runs; a shuffled split fails the chronological check;
- a forecast that fails a gate is NOT used live (blocked, never
  shadow — no shadow state exists) and a forecast that passes all
  gates IS used live on demo;
- the independent label check reproduces the self-audit's labels
  from raw journal + bars and flags a label it cannot reproduce;
- a deliberately leaked feature (a frame/state dated after the
  decision instant) fails the look-ahead test — the builder
  refuses it.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from goldenswing.execution.audit_validation import validate_labels
from goldenswing.execution.self_audit import audit_cycle, new_state
from goldenswing.forecast.features import build_feature_frame
from goldenswing.forecast.governance import (
    GATE_SET_VERSION,
    GATES,
    chronological_split,
    evaluate_gates,
    live_use_decision,
    validate_split,
)
from goldenswing.forecast.lookahead import check_cutoff
from goldenswing.forecast.mtf import build_mtf_frame
from goldenswing.reader.state import MarketState

T0 = "2026-11-03T00:00:00Z"


def _now(s: str):
    return pd.Timestamp(s)


# ---------------------------------------------------------- governance

def test_gates_are_predeclared_and_versioned():
    assert GATE_SET_VERSION == "p5-gates-v1"
    assert GATES.oos_min_auc == 0.55
    assert GATES.oos_min_holdout_n == 50
    assert GATES.oos_horizon == 24
    assert GATES.cal_max_ece == 0.10
    assert GATES.cal_min_n == 60
    assert GATES.friction_max_ratio == 0.10
    assert GATES.friction_min_n == 10
    assert GATES.stability_chunks == 3
    assert GATES.stability_min_auc == 0.55
    # Frozen: the contract cannot be moved after it is written.
    # (FrozenInstanceError subclasses AttributeError.)
    with pytest.raises(AttributeError):
        GATES.cal_max_ece = 0.20


def test_chronological_split_is_by_time():
    train, hold = chronological_split(1000, holdout_frac=0.20, horizon=24)
    assert len(train) + len(hold) <= 1000
    assert train.max() < hold.min()
    # The horizon purge: no train row's label window reaches the holdout.
    assert (train + 24 < hold.min()).all()
    validate_split(train, hold, horizon=24)  # no raise


def test_shuffled_split_fails_validation():
    rng = np.random.default_rng(0)
    perm = rng.permutation(1000)
    train, hold = perm[:800], perm[800:]
    with pytest.raises(ValueError, match="chronological"):
        validate_split(train, hold, horizon=24)


def _good_metrics():
    return {
        "oos": {"n_holdout": 120, "auc_up": 0.62, "auc_dn": 0.58,
                "horizon": 24},
        "calibration": {"n": 101, "ece": 0.07},
        "friction": {"n_signals": 40, "n_refused": 3,
                     "hit_rate": 0.60},
        "stability": {"chunks": [{"n": 40, "auc": 0.60},
                                 {"n": 40, "auc": 0.57},
                                 {"n": 40, "auc": 0.61}],
                      "pooled_auc": 0.59},
    }


def test_failing_calibration_gate_blocks_live_use():
    m = _good_metrics()
    # The audit's own number: ECE ~0.14 against the 0.10 ceiling.
    m["calibration"] = {"n": 101, "ece": 0.14}
    verdict = evaluate_gates(system="forecast-mtf-v1", **m)
    assert verdict["gate_set_version"] == GATE_SET_VERSION
    assert verdict["gates"]["calibration"]["verdict"] == "FAIL"
    assert verdict["live_allowed"] is False
    assert verdict["status"] == "blocked"
    assert "calibration" in verdict["blockers"]
    # No shadow state exists anywhere in the verdict.
    assert verdict["status"] in ("live", "blocked")
    assert "shadow" not in str(verdict).lower()
    assert live_use_decision(verdict) == "blocked"


def test_passing_gates_put_it_live_on_demo():
    verdict = evaluate_gates(system="forecast-mtf-v1",
                             **_good_metrics())
    assert all(g["verdict"] == "PASS"
               for g in verdict["gates"].values())
    assert verdict["live_allowed"] is True
    assert verdict["status"] == "live"
    assert verdict["blockers"] == []
    assert live_use_decision(verdict) == "live"


def test_unmeasured_gate_blocks_live_use():
    m = _good_metrics()
    m["friction"] = None  # no spread data measured
    verdict = evaluate_gates(system="forecast-mtf-v1", **m)
    assert verdict["gates"]["friction"]["verdict"] == "UNMEASURED"
    assert verdict["live_allowed"] is False
    assert verdict["status"] == "blocked"
    assert "friction" in verdict["blockers"]


def test_stability_fails_on_a_bad_chunk():
    m = _good_metrics()
    m["stability"]["chunks"][1]["auc"] = 0.48  # one bad window
    verdict = evaluate_gates(system="forecast-mtf-v1", **m)
    assert verdict["gates"]["stability"]["verdict"] == "FAIL"
    assert verdict["live_allowed"] is False


# ---------------------------------------------------------- look-ahead

def _frames(n=80, start="2026-09-09T00:00:00Z", future_bar=False):
    # 80 hourly bars: enough for the MTF warmup (~63 bars) to
    # leave usable rows. Last real bar: 2026-09-12T07:00:00Z.
    idx = pd.date_range(start, periods=n, freq="h")
    close = 3900.0 + np.arange(n, dtype=float)
    h1 = pd.DataFrame({"open": close - 1.0, "high": close + 2.0,
                       "low": close - 2.0, "close": close}, index=idx)
    if future_bar:
        # One bar dated AFTER the decision instant.
        extra = pd.DataFrame(
            {"open": [3910.0], "high": [3912.0], "low": [3908.0],
             "close": [3910.0]},
            index=pd.DatetimeIndex([idx[-1] + pd.Timedelta(hours=5)]))
        h1 = pd.concat([h1, extra])
    return {"H1": h1}


def test_check_cutoff_refuses_future_timestamp():
    as_of = pd.Timestamp("2026-09-09T10:00:00Z")
    check_cutoff(pd.DatetimeIndex(["2026-09-09T09:00:00Z"]), as_of,
                 what="H1")
    with pytest.raises(ValueError, match="look-ahead"):
        check_cutoff(pd.DatetimeIndex(
            ["2026-09-09T09:00:00Z", "2026-09-09T11:00:00Z"]),
            as_of, what="H1")


def test_leaked_mtf_frame_fails():
    frames = _frames(future_bar=True)
    # as_of is the last REAL bar's CLOSE (open-stamped frames,
    # mtf-v3): only the leaked bar closes after it.
    as_of = pd.Timestamp("2026-09-12T08:00:00Z")
    with pytest.raises(ValueError, match="look-ahead"):
        build_mtf_frame(frames, as_of=as_of)


def test_clean_mtf_frame_builds():
    frames = _frames()
    # Decision instant = last bar's close (open stamp + 1h).
    as_of = pd.Timestamp("2026-09-12T08:00:00Z")
    X = build_mtf_frame(frames, as_of=as_of)
    assert len(X) > 0


def _state(ts, index=0):
    return MarketState(index=index, timestamp=pd.Timestamp(ts),
                       close=3900.0, atr=10.0, trend="up", bias=1)


def test_leaked_state_fails():
    opinions = pd.DataFrame({"det_score": [0.0, 0.0],
                             "det_dir": [0, 0], "det_sweep": [0.0, 0.0]})
    states = [_state("2026-09-09T08:00:00Z", 0),
              _state("2026-09-09T12:00:00Z", 1)]  # after as_of
    with pytest.raises(ValueError, match="look-ahead"):
        build_feature_frame(
            states, opinions,
            as_of=pd.Timestamp("2026-09-09T09:00:00Z"))


def test_clean_states_build():
    opinions = pd.DataFrame({"det_score": [0.0, 0.0],
                             "det_dir": [0, 0], "det_sweep": [0.0, 0.0]})
    states = [_state("2026-09-09T07:00:00Z", 0),
              _state("2026-09-09T08:00:00Z", 1)]
    X = build_feature_frame(
        states, opinions, as_of=pd.Timestamp("2026-09-09T09:00:00Z"))
    assert len(X) == 2


# ------------------------------------------- independent label validation

def _evaluation(decision, outcome="candidate_emitted", ts=T0):
    return {"type": "evaluation", "kind": "playbook_eval", "ts": ts,
            "playbook": "qm_m5", "outcome": outcome,
            "candidate": {"direction": 1, "entry": 3900.0,
                          "stop": 3890.0, "targets": [3950.0]},
            "decision": decision}


def _judgment(ts, decision, order_result="filled",
              reads=("displacement", "acceptance", "follow_through",
                     "htf_bias"), expected_r=0.4, confidence=0.5):
    return {
        "type": "judgment", "ts": ts, "playbook": "qm_m5",
        "gate_result": "accepted", "gate_order_result": order_result,
        "candidate": {"direction": 1, "entry": 3900.0,
                      "stop": 3890.0, "targets": [3950.0]},
        "judgment": {
            "decision": decision, "expected_r": expected_r,
            "confidence": confidence,
            "structure": {"reads": [{"name": name, "direction": 1,
                                     "note": f"{name} favours LONG"}
                                    for name in reads]}}}


def _recon(ts, realized_r, move):
    return {"type": "judgment_reconciliation", "judged_ts": ts,
            "playbook": "qm_m5", "horizon_h": 4,
            "realized_r": realized_r, "move": move,
            "entry": 3900.0, "hit": realized_r > 0}


def _bars(spec):
    base = pd.Timestamp(T0)
    return [{"ts": str(base + pd.Timedelta(hours=h)), "high": hi,
             "low": lo} for h, hi, lo in spec]


def _window():
    """One window exercising all five categories, engine and
    independent check agreeing by construction."""
    records = [
        # missed: candidate died refused (non-execution reason).
        _evaluation({"result": "refused",
                     "reason_code": "judgment.abstain"}),
        # wrong: a take that lost (stop hit first, hour 1).
        _judgment(T0, "take"),
        _recon(T0, -1.2, -12.0),
        # wrong: an abstain that would have won (target first, hr 3).
        _judgment("2026-11-03T02:00:00Z", "abstain"),
        _recon("2026-11-03T02:00:00Z", 1.5, 15.0),
        # weak: executed on a thin vector (1 known read), no recon.
        _judgment("2026-11-03T04:00:00Z", "take",
                  reads=("htf_bias",)),
        # premature exit A1: target first touched AFTER the exit.
        {"type": "signal", "signal_id": "A1", "targets": [3950.0]},
        {"type": "open", "alert_id": "A1", "ticket": 11,
         "playbook": "qm_m5", "direction": 1, "entry": 3900.0,
         "ts": T0},
        {"type": "close", "alert_id": "A1", "ticket": 11,
         "ts": "2026-11-03T01:00:00Z", "exit": 3910.0,
         "r_net": 0.5},
        # not premature A2: target touched WHILE held.
        {"type": "signal", "signal_id": "A2", "targets": [3940.0]},
        {"type": "open", "alert_id": "A2", "ticket": 12,
         "playbook": "qm_m5", "direction": 1, "entry": 3900.0,
         "ts": T0},
        {"type": "close", "alert_id": "A2", "ticket": 12,
         "ts": "2026-11-03T01:00:00Z", "exit": 3910.0,
         "r_net": 0.5},
        # execution: a fill that differs materially from intent.
        {"type": "open", "ticket": 21, "alert_id": "A3",
         "playbook": "qm_m5", "slippage": 5.0, "stop_distance": 10.0,
         "intended_entry": 3900.0, "entry": 3905.0},
        # execution: refused at the order path.
        _evaluation({"result": "refused",
                     "order_result": "refused_in_order_path",
                     "reason_code": "risk.friction"}),
    ]
    bars = _bars([
        (0, 3945.0, 3902.0),   # A2 target (3940) touched while held;
                               # take's target (3950) not touched
        (1, 3902.0, 3889.0),   # take's stop hit (low 3889 < 3890)
        (2, 3905.0, 3900.0),
        (3, 3952.0, 3904.0),   # abstain's target hit; A1's target
                               # first touched after its exit
        (4, 3955.0, 3910.0),
        (5, 3960.0, 3912.0),
        (6, 3958.0, 3915.0),
    ])
    return records, bars


def test_independent_check_reproduces_labels():
    records, bars = _window()
    st = new_state()
    rec = audit_cycle(state=st, records=records, bars=bars,
                      now=_now("2026-11-03T06:00:00Z"))
    assert rec is not None
    report = validate_labels(records, bars, rec,
                             now=_now("2026-11-03T06:00:00Z"))
    for cat in ("missed_opportunities", "wrong_judgments",
                "weak_setups", "premature_exits",
                "execution_failures"):
        assert report["categories"][cat]["agreement"] is True, cat
    assert report["categories"]["missed_opportunities"][
        "independent_found"] == 2  # both refusals died before
    # the order path (the friction refusal is ALSO an execution
    # failure — the categories overlap by design)
    assert report["categories"]["wrong_judgments"][
        "independent_found"] == 2
    assert report["categories"]["weak_setups"][
        "independent_found"] == 1
    assert report["categories"]["premature_exits"][
        "independent_found"] == 1
    assert report["categories"]["execution_failures"][
        "independent_found"] == 2


def test_independent_check_flags_unreproducible_label():
    records, bars = _window()
    st = new_state()
    rec = audit_cycle(state=st, records=records, bars=bars,
                      now=_now("2026-11-03T06:00:00Z"))
    # Tamper: the engine claims one more wrong judgment than the
    # raw journal + bars reproduce.
    rec["categories"]["wrong_judgments"]["found"] = 3
    rec["categories"]["wrong_judgments"]["items"].append(
        {"ts": "2026-11-03T09:00:00Z", "playbook": "qm_m5",
         "decision": "take", "realized_r": -2.0})
    report = validate_labels(records, bars, rec,
                             now=_now("2026-11-03T06:00:00Z"))
    wrong = report["categories"]["wrong_judgments"]
    assert wrong["agreement"] is False
    assert wrong["engine_found"] == 3
    assert wrong["independent_found"] == 2
    assert len(wrong["unreproducible"]) == 1


def test_wrong_judgment_recomputed_from_bars():
    # Take that lost: stop hit first. Abstain that would have
    # won: target hit first. Both recomputed from the bars alone.
    records, bars = _window()
    st = new_state()
    rec = audit_cycle(state=st, records=records, bars=bars,
                      now=_now("2026-11-03T06:00:00Z"))
    report = validate_labels(records, bars, rec,
                             now=_now("2026-11-03T06:00:00Z"))
    wrong = report["categories"]["wrong_judgments"]
    assert wrong["independent_found"] == 2
    keys = {(i["ts"], i["decision"])
            for i in wrong["independent_items"]}
    assert (T0, "take") in keys
    assert ("2026-11-03T02:00:00Z", "abstain") in keys


def test_premature_exit_recomputed_from_bars():
    records, bars = _window()
    st = new_state()
    rec = audit_cycle(state=st, records=records, bars=bars,
                      now=_now("2026-11-03T06:00:00Z"))
    report = validate_labels(records, bars, rec,
                             now=_now("2026-11-03T06:00:00Z"))
    exits = report["categories"]["premature_exits"]
    assert exits["independent_found"] == 1
    assert exits["independent_items"][0]["alert_id"] == "A1"
