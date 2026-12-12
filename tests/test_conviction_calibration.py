"""Strategy-specific historical conviction calibration (P2, 2026-12-11).

Tests for execution/conviction.py's score-bin rung
(``calibrated_conviction``) and for the desk + runner reading it.

Grounding — every number below is measured, never invented:
- Desk quartiles (n=2147, 2026-12-11 export, $0.24 net spread):
  edges [32.50, 37.68, 43.20]; Q1 n=537 win 0.3203, Q2 n=535 win
  0.3589, Q3 n=538 win 0.4108, Q4 n=537 win 0.3985.  Overall win
  0.3721.  Holdout gate FAIL (Brier 0.2281 vs 0.2297 WIN, separation
  +0.094 vs +0.164 LOSE).
- qm_m15 quartiles (n=99): edges [36.96, 41.15, 46.15]; Q1 n=25
  win 0.3600, Q2 n=24 win 0.7083.  Holdout gate FAIL (Brier 0.2734
  vs 0.2549 LOSE).
- levels_qm (n=23): flat table — Q4 win 0.667 <= Q1 win 0.667,
  every bin n<20.
- The Dec-11 16:45 levels candidate scored 33.221 (probe reproduced
  exactly) — desk Q2 (32.50–37.68), n=535.
- The Dec-11 15:15 inversion setup scored 39.039 in the probe,
  38.911 in the population run (same setup, same geometry — 0.128
  of frame-construction difference; both fall in inversion Q2).
- Inversion quartiles (n=2680): edges [36.98, 40.93, 45.66]; Q1
  n=670 win 0.4493, Q2 n=670 win 0.5269, Q3 n=670 win 0.5537,
  Q4 n=670 win 0.5687.  Overall win 0.5246, exp +0.264.  Holdout
  gate PASS (Brier 0.2481 vs 0.2635 WIN, separation +0.352 vs
  +0.335 WIN) — the ONLY strategy that passes.

Re-measured 2026-12-11 on main ``ee37304`` (Wilder ATR + fixed
desk route): the qm/inversion tables below are the NEW measured
values; the desk entry still describes the PRE-FIX construction
(n=2147) — the fixed-route population (n=23) is too small to
calibrate, so the desk table is kept as evidence with a note,
not replaced with noise.

The gate result is the test's point: a gate-FAILED strategy must
still return the FIXED passthrough in "calibrated" mode — a
failed calibration can never go live by flipping the config —
while the gate-PASSED strategy (inversion) returns its measured
bin value.  The calibrated branch for a failed strategy is pinned
by flipping its gate flag in-test (restored after), never by
editing the measured table.
"""
from __future__ import annotations

import pytest

from goldenswing.execution.conviction import (
    MEASURED_TABLES,
    calibrated_conviction,
)

# ---------------------------------------------------------- fixed passthrough

def test_fixed_mode_is_score_over_100_with_bin_and_n():
    r = calibrated_conviction("levels_h4_sup_buy", 35.2)
    assert r is not None
    assert r.bin_label == "Q2"  # 32.50 <= 35.2 < 37.68
    assert r.n == 535
    assert r.conviction == pytest.approx(0.352)
    assert r.multiplier == 1.0
    assert "fixed" in r.status


def test_1645_case_scores_q2_with_measured_n():
    # The Dec-11 16:45 levels candidate: score 33.221, desk Q2.
    r = calibrated_conviction("levels_h4_sup_buy", 33.221)
    assert r is not None
    assert r.bin_label == "Q2"
    assert r.n == 535
    assert r.conviction == pytest.approx(33.221 / 100.0)
    assert r.multiplier == 1.0


def test_1515_case_scores_inversion_q2_calibrated():
    # The Dec-11 15:15 inversion setup scored 38.911 in the
    # population run (probe: 39.039 — same setup, same geometry,
    # 0.128 of frame-construction difference; both fall in Q2).
    # Inversion PASSED the holdout gate, so calibrated mode
    # returns the MEASURED bin value, not the passthrough.
    r = calibrated_conviction("inversion", 38.911)
    assert r is not None
    assert r.bin_label == "Q2"  # 36.98 <= 38.911 < 40.93
    assert r.n == 670
    assert r.conviction == pytest.approx(38.911 / 100.0)
    assert r.multiplier == 1.0
    rc = calibrated_conviction("inversion", 38.911, mode="calibrated")
    assert rc is not None
    assert rc.bin_label == "Q2"
    assert rc.conviction == pytest.approx(0.5268)
    assert rc.multiplier == pytest.approx(1.0041)
    assert rc.n == 670
    assert rc.status == "calibrated"


def test_unmeasured_playbook_is_fixed_passthrough():
    r = calibrated_conviction("no_such_playbook", 50.0)
    assert r is not None
    assert r.bin_label == "unmeasured"
    assert r.n == 0
    assert r.conviction == pytest.approx(0.50)
    assert r.multiplier == 1.0


def test_none_score_returns_none():
    assert calibrated_conviction("levels_h4_sup_buy", None) is None
    assert calibrated_conviction("qm_m15", None) is None


def test_bin_edges_are_quartile_boundaries():
    # Score exactly on an edge belongs to the upper bin.
    assert calibrated_conviction(
        "levels_h4_sup_buy", 32.50).bin_label == "Q2"
    assert calibrated_conviction(
        "levels_h4_sup_buy", 43.20).bin_label == "Q4"
    assert calibrated_conviction(
        "levels_h4_sup_buy", 32.49).bin_label == "Q1"


# ------------------------------------------------- gate-failed stays fixed

def test_calibrated_mode_still_fixed_when_gate_failed():
    # Desk: gate FAIL — "calibrated" must NOT apply the measured
    # 0.3595 conviction; it returns the passthrough and says why.
    r = calibrated_conviction("levels_h4_sup_buy", 35.2,
                              mode="calibrated")
    assert r is not None
    assert r.conviction == pytest.approx(0.352)
    assert r.multiplier == 1.0
    assert "holdout gate FAIL" in r.status


def test_calibrated_mode_still_fixed_for_qm_m15():
    r = calibrated_conviction("qm_m15", 39.1, mode="calibrated")
    assert r is not None
    assert r.bin_label == "Q2"
    assert r.conviction == pytest.approx(0.391)
    assert r.multiplier == 1.0
    assert "holdout gate FAIL" in r.status


def test_flat_table_never_applies_measured_values():
    # levels_qm is flat (Q4 win <= Q1 win) AND every bin n<20.
    r = calibrated_conviction("levels_qm", 38.8, mode="calibrated")
    assert r is not None
    assert r.conviction == pytest.approx(0.388)
    assert r.multiplier == 1.0


# ------------------------------------------------------- calibrated branch

def test_calibrated_branch_applies_measured_bin_when_gate_passes():
    # Flip the gate flag in-test only (restored after) to pin the
    # branch the shipped gate-failed tables never take.
    table = MEASURED_TABLES["qm_m15"]
    old = table["gate_passed"]
    table["gate_passed"] = True
    try:
        r = calibrated_conviction("qm_m15", 32.65, mode="calibrated")
        assert r is not None
        assert r.bin_label == "Q1"
        assert r.conviction == pytest.approx(0.4679)
        assert r.multiplier == pytest.approx(0.8126)
        assert r.n == 25
        r2 = calibrated_conviction("qm_m15", 49.46, mode="calibrated")
        assert r2.bin_label == "Q4"
        assert r2.conviction == pytest.approx(0.6079)
        assert r2.multiplier == pytest.approx(1.0558)
    finally:
        table["gate_passed"] = old


def test_inversion_gate_passed_table_is_live_in_calibrated_mode():
    # Inversion is the ONE strategy whose holdout gate passed —
    # no flag-flipping needed: calibrated mode returns the
    # measured bin values straight from the shipped table.
    q1 = calibrated_conviction("inversion", 32.90, mode="calibrated")
    assert q1.bin_label == "Q1"
    assert q1.conviction == pytest.approx(0.452)
    assert q1.multiplier == pytest.approx(0.8615)
    assert q1.n == 670
    assert q1.status == "calibrated"
    q4 = calibrated_conviction("inversion", 50.37, mode="calibrated")
    assert q4.bin_label == "Q4"
    assert q4.conviction == pytest.approx(0.5671)
    assert q4.multiplier == pytest.approx(1.0809)
    assert q4.n == 670
    # ...while fixed mode still returns the passthrough.
    q4f = calibrated_conviction("inversion", 50.37)
    assert q4f.conviction == pytest.approx(0.5037)
    assert q4f.multiplier == 1.0


def test_calibrated_branch_small_bin_is_uncalibrated():
    # levels_qm Q1 has n=6 < 20: even with the gate flipped, the
    # bin falls back to the strategy overall win rate.
    table = MEASURED_TABLES["levels_qm"]
    old = table["gate_passed"]
    table["gate_passed"] = True
    try:
        r = calibrated_conviction("levels_qm", 34.24, mode="calibrated")
        assert r is not None
        assert r.bin_label == "Q1"
        assert r.conviction == pytest.approx(0.6957)
        assert r.multiplier == 1.0
        assert "uncalibrated" in r.status
    finally:
        table["gate_passed"] = old


def test_as_dict_round_trips():
    r = calibrated_conviction("levels_h4_sup_buy", 33.221)
    d = r.as_dict()
    assert d["playbook"] == "levels_h4_sup_buy"
    assert d["score"] == pytest.approx(33.221)
    assert d["conviction"] == pytest.approx(0.3322)
    assert d["bin"] == "Q2"
    assert d["n"] == 535


# ------------------------------------------------------------------- desk

def _proposal(**overrides):
    from goldenswing.execution.consolidated_desk import DeskProposal
    base = {
        "playbook": "levels_h4_sup_buy",
        "direction": 1,
        "entry": 3720.80,
        "stop": 3711.00,
        "tp1": 3735.00,
        "score": 33.221,
        "asym_score": 33.221,
        "htf_agrees": True,
        "is_first_test": True,
        "opposing_zone": "GREEN",
        "in_killzone": True,
        "consecutive_losses": 0,
        "open_positions": 0,
        "invalidation": "M15 close below 3711.00",
    }
    base.update(overrides)
    return DeskProposal(**base)


def test_desk_attaches_conviction_to_propose():
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk
    desk = ConsolidatedDesk()
    dec = desk.evaluate(_proposal())
    assert dec.decision == "PROPOSE"
    assert dec.conviction is not None
    assert dec.conviction.playbook == "levels_h4_sup_buy"
    assert dec.conviction.bin_label == "Q2"
    assert dec.conviction.n == 535
    assert dec.conviction.conviction == pytest.approx(33.221 / 100.0)
    assert dec.conviction.multiplier == 1.0


def test_desk_conviction_never_gates_low_score():
    # A bottom-quartile score still proposes: conviction reports,
    # it never rejects.
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk
    desk = ConsolidatedDesk()
    dec = desk.evaluate(_proposal(asym_score=20.0, score=20.0))
    assert dec.decision == "PROPOSE"
    assert dec.conviction is not None
    assert dec.conviction.bin_label == "Q1"
    assert dec.conviction.conviction == pytest.approx(0.20)


def test_desk_conviction_rides_rejections_too():
    # A refused candidate still carries its measured conviction
    # for the record.
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk
    desk = ConsolidatedDesk()
    dec = desk.evaluate(_proposal(invalidation=""))
    assert dec.decision == "REJECT"
    assert dec.conviction is not None
    assert dec.conviction.bin_label == "Q2"


def test_desk_unscored_when_no_asym_score():
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk
    desk = ConsolidatedDesk()
    dec = desk.evaluate(_proposal(asym_score=None))
    assert dec.decision == "PROPOSE"
    assert dec.conviction is None


def test_desk_calibrated_mode_still_fixed_on_failed_gate():
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk
    desk = ConsolidatedDesk()
    dec = desk.evaluate(_proposal(), conviction_mode="calibrated")
    assert dec.decision == "PROPOSE"
    assert dec.conviction is not None
    assert dec.conviction.multiplier == 1.0
    assert "holdout gate FAIL" in dec.conviction.status


def test_desk_calibrated_mode_applies_inversion_table():
    # Inversion passed the gate: the desk in calibrated mode
    # returns the measured bin conviction for an inversion
    # candidate — the one live calibration in the system.
    from goldenswing.execution.consolidated_desk import ConsolidatedDesk
    desk = ConsolidatedDesk()
    dec = desk.evaluate(
        _proposal(playbook="inversion", asym_score=38.911,
                  score=38.911),
        conviction_mode="calibrated")
    assert dec.decision == "PROPOSE"
    assert dec.conviction is not None
    assert dec.conviction.bin_label == "Q2"
    assert dec.conviction.conviction == pytest.approx(0.5268)
    assert dec.conviction.multiplier == pytest.approx(1.0041)
    assert dec.conviction.status == "calibrated"


# ------------------------------------------------------- score explanation

def test_score_explanation_carries_conviction_line():
    from goldenswing.execution.mt5_runner import _score_explanation
    breakdown = {
        "total": 33.221,
        "structure": {"points": 3.91, "max": 30.0, "subs": {},
                      "flags": []},
        "conviction": {
            "playbook": "levels_h4_sup_buy", "score": 33.221,
            "conviction": 0.3322, "multiplier": 1.0, "bin": "Q2",
            "n": 535,
            "status": "fixed — uncalibrated passthrough "
                      "(conviction = score/100)"},
    }
    expl = _score_explanation(breakdown=breakdown,
                              desk_risk_class="MEDIUM",
                              desk_decision="PROPOSE",
                              playbook="levels_h4_sup_buy")
    assert "conviction" in expl
    assert "Q2" in expl["conviction"]
    assert "0.33" in expl["conviction"]
    assert "does not gate" in expl["conviction"]


def test_score_explanation_without_conviction_says_unmeasured():
    from goldenswing.execution.mt5_runner import _score_explanation
    expl = _score_explanation(breakdown={"total": 40.0},
                              desk_risk_class="MEDIUM",
                              desk_decision="PROPOSE",
                              playbook="qm_m15")
    assert "unmeasured" in expl["conviction"]
