"""Correlation-stress evidence: scenario matrix, recomputable."""
import copy
import json
import subprocess
import sys
from pathlib import Path

from goldenswing.execution.correlation_stress import (
    build_manifest, verify_manifest)


def _snapshot():
    # Risks: EURUSD long 100, GBPUSD long 100, USDJPY short 100,
    # pending EURUSD long 50.  Committed 350 on balance 10000.
    # Spread costs: 2 + 3 + 2 + 1 = 8.
    return {
        "account": {"environment": "demo", "balance": 10000.0,
                    "equity": 10000.0, "margin_used": 300.0,
                    "margin_free": 9700.0, "margin_call_level": 0.5},
        "positions": [
            {"id": "p1", "symbol": "EURUSD", "side": "long",
             "entry": 1.1000, "stop": 1.0900, "volume": 1.0,
             "tick_size": 0.0001, "tick_value": 1.0, "margin": 100.0,
             "spread": 0.0002,
             "currency_legs": {"EUR": 1, "USD": -1}},
            {"id": "p2", "symbol": "GBPUSD", "side": "long",
             "entry": 1.2700, "stop": 1.2600, "volume": 1.0,
             "tick_size": 0.0001, "tick_value": 1.0, "margin": 100.0,
             "spread": 0.0003,
             "currency_legs": {"GBP": 1, "USD": -1}},
            {"id": "p3", "symbol": "USDJPY", "side": "short",
             "entry": 150.0, "stop": 151.0, "volume": 1.0,
             "tick_size": 0.01, "tick_value": 1.0, "margin": 100.0,
             "spread": 0.02,
             "currency_legs": {"USD": -1, "JPY": 1}},
        ],
        "pending": [
            {"id": "o1", "kind": "limit", "symbol": "EURUSD",
             "side": "long", "entry": 1.0950, "stop": 1.0850,
             "volume": 0.5, "tick_size": 0.0001, "tick_value": 1.0,
             "margin": 50.0, "spread": 0.0002,
             "currency_legs": {"EUR": 1, "USD": -1}},
        ],
        "stress": {
            "gap_multiplier": 2.0,
            "spread_widening_multiplier": 3.0,
            "intra_cluster_correlation": 0.8,
            "diversification_credit_pct": 0.1,
            "max_diversification_credit_pct": 0.2,
            "clusters": [{"name": "eur_gbp_longs",
                          "symbols": ["EURUSD", "GBPUSD"]}],
            "limits": {"max_stressed_loss_pct_balance": 0.10,
                       "max_cluster_loss_pct_balance": 0.05,
                       "min_margin_call_distance_pct_equity": 0.5},
        },
    }


def test_ready_matrix_never_places_or_promotes():
    manifest = build_manifest(_snapshot())
    assert manifest["verdict"] == "evidence_ready", manifest["findings"]
    assert manifest["committed_risk_money"] == 350.0
    assert manifest["committed_risk_is_lower_bound"] is False
    assert manifest["placed"] is False
    assert manifest["live_allowed"] is False
    assert manifest["promotion_authorized"] is False
    assert verify_manifest(manifest)["ok"]


def test_cluster_and_currency_shocks():
    scenarios = build_manifest(_snapshot())["scenarios"]
    assert scenarios["all_stops_hit_correlation_naive"][
        "loss_money"] == 350.0
    assert scenarios["same_direction_long_cluster_shock"][
        "loss_money"] == 250.0
    assert scenarios["same_direction_short_cluster_shock"][
        "loss_money"] == 100.0
    assert scenarios["declared_cluster_shock:eur_gbp_longs"][
        "loss_money"] == 250.0
    # Every leg is short USD: adverse USD move hits all 350.
    assert scenarios["currency_leg_shock:USD"]["loss_money"] == 350.0
    assert scenarios["currency_leg_shock:EUR"]["loss_money"] == 150.0
    assert scenarios["currency_leg_shock:GBP"]["loss_money"] == 100.0


def test_gap_spread_cascade_and_bounds():
    manifest = build_manifest(_snapshot())
    scenarios = manifest["scenarios"]
    assert scenarios["gap_through_stop_open_only"]["loss_money"] == 600.0
    assert scenarios["gap_through_stop_all_committed"][
        "loss_money"] == 700.0
    # Spread extra (3-1) * 8 = 16 on top of all stops.
    assert scenarios["spread_widening_all_stops_hit"][
        "loss_money"] == 366.0
    assert scenarios["pending_fill_then_stop_cascade"][
        "loss_money"] == 350.0
    assert scenarios["pending_fill_then_stop_cascade"][
        "margin_used_basis_money"] == 350.0
    assert scenarios["pending_fill_then_gap_cascade"][
        "loss_money"] == 400.0
    assert manifest["bounds"]["worst_bounded_loss_money"] == 716.0
    assert manifest["bounds"]["best_bounded_loss_money"] == 100.0
    assert "not a" in manifest["bounds"]["best_bounded_label"]


def test_margin_call_distance_under_stress():
    manifest = build_manifest(_snapshot())
    assert manifest["margin"]["margin_call_distance_now_money"] == 9850.0
    assert manifest["margin"][
        "margin_call_distance_projected_money"] == 9825.0
    worst = manifest["scenarios"]["worst_bounded"]
    # (10000 - 716) - 0.5 * 350 projected margin.
    assert worst["margin_call_distance_money"] == 9109.0
    assert worst["equity_after_money"] == 9284.0


def test_declared_credit_labelled_and_never_in_worst():
    manifest = build_manifest(_snapshot())
    assumptions = manifest["assumptions"]
    assert assumptions["diversification_credit_label"] == \
        "assumption_not_proof"
    assert assumptions["diversification_credit_money"] == 35.0
    assert assumptions["netting_credit_money"] == 0.0
    credit = manifest["scenarios"][
        "declared_diversification_credit_assumption"]
    assert credit["loss_money"] == 315.0
    assert "assumption_not_proof" in credit["assumption"]
    # Worst bounded is gap+spread with zero credit: 700 + 16.
    assert manifest["bounds"]["worst_bounded_loss_money"] == 716.0


def test_unbounded_or_over_bound_credit_blocked_and_not_applied():
    for mutate in (
            lambda s: s["stress"].pop("max_diversification_credit_pct"),
            lambda s: s["stress"].update(
                diversification_credit_pct=0.3),
            lambda s: s["stress"].update(
                max_diversification_credit_pct=0.9,
                diversification_credit_pct=0.9),
            lambda s: s["stress"].update(intra_cluster_correlation=1.0)):
        snapshot = _snapshot()
        mutate(snapshot)
        manifest = build_manifest(snapshot)
        assert manifest["verdict"] == "blocked"
        assert manifest["assumptions"][
            "diversification_credit_pct"] == 0.0
        assert "declared_diversification_credit_assumption" \
            not in manifest["scenarios"]
        assert any("diversification_credit" in finding
                   for finding in manifest["findings"])


def test_undeclared_assumptions_default_conservative_and_blocked():
    snapshot = _snapshot()
    del snapshot["stress"]["gap_multiplier"]
    del snapshot["stress"]["intra_cluster_correlation"]
    snapshot["stress"]["diversification_credit_pct"] = 0.0
    manifest = build_manifest(snapshot)
    assert manifest["verdict"] == "blocked"
    assert manifest["assumptions"]["gap_multiplier"] == 2.0
    assert manifest["assumptions"]["gap_multiplier_source"] == \
        "default_conservative"
    assert manifest["assumptions"]["intra_cluster_correlation"] == 1.0
    assert manifest["assumptions"]["correlation_model"] == \
        "default_conservative_perfect_correlation"
    assert any("undeclared_default_conservative" in finding
               for finding in manifest["findings"])


def test_unstopped_leg_blocks_and_lower_bounds_everything():
    snapshot = _snapshot()
    del snapshot["positions"][0]["stop"]
    manifest = build_manifest(snapshot)
    assert manifest["verdict"] == "blocked"
    assert "unstopped_legs:1" in manifest["findings"]
    assert manifest["committed_risk_is_lower_bound"] is True
    assert manifest["bounds"]["worst_bounded_is_lower_bound"] is True
    assert all(scenario["is_lower_bound"]
               for scenario in manifest["scenarios"].values())


def test_missing_spread_and_margin_call_level_named_not_defaulted():
    snapshot = _snapshot()
    del snapshot["positions"][1]["spread"]
    del snapshot["account"]["margin_call_level"]
    manifest = build_manifest(snapshot)
    assert manifest["verdict"] == "blocked"
    assert "open[1]_spread_undeclared" in manifest["findings"]
    assert "account_margin_call_level_undeclared" in manifest["findings"]
    assert manifest["margin"]["margin_call_distance_now_money"] is None
    assert manifest["scenarios"]["worst_bounded"][
        "margin_call_distance_money"] is None
    assert manifest["assumptions"]["spread_complete"] is False


def test_stress_limit_and_margin_breach_findings():
    snapshot = _snapshot()
    snapshot["stress"]["limits"]["max_stressed_loss_pct_balance"] = 0.05
    manifest = build_manifest(snapshot)
    assert manifest["verdict"] == "blocked"
    assert any(finding.startswith("stress_loss_above_limit:worst_bounded")
               for finding in manifest["findings"])
    snapshot = _snapshot()
    snapshot["account"]["equity"] = 400.0
    snapshot["account"]["balance"] = 400.0
    manifest = build_manifest(snapshot)
    assert any("breaches_margin_call" in finding
               for finding in manifest["findings"])


def test_unsigned_currency_legs_gross_and_unknown_cluster_named():
    snapshot = _snapshot()
    for leg in snapshot["positions"] + snapshot["pending"]:
        leg["currency_legs"] = list(leg["currency_legs"])
    snapshot["stress"]["clusters"].append(
        {"name": "ghost", "symbols": ["NOPE"]})
    manifest = build_manifest(snapshot)
    assert manifest["scenarios"]["currency_leg_shock:USD"][
        "loss_money"] == 350.0
    assert "unsigned" in manifest["scenarios"][
        "currency_leg_shock:USD"]["basis"]
    assert any("stress_cluster_unknown_symbols:ghost" in finding
               for finding in manifest["findings"])


def test_verify_names_tamper_promotion_and_credit_forgery():
    manifest = build_manifest(_snapshot())
    tampered = copy.deepcopy(manifest)
    tampered["bounds"]["worst_bounded_loss_money"] = 100.0
    findings = verify_manifest(tampered)["findings"]
    assert "worst_bounded_not_gap_plus_spread_no_credit" in findings
    assert "manifest_hash_mismatch" in findings
    promoted = copy.deepcopy(manifest)
    promoted["promotion_authorized"] = True
    promoted["live_allowed"] = True
    promoted["placed"] = True
    findings = verify_manifest(promoted)["findings"]
    assert {"promotion_claimed", "live_allowed_claimed",
            "placed_claimed"} <= set(findings)
    forged = copy.deepcopy(manifest)
    forged["assumptions"]["diversification_credit_pct"] = 0.4
    forged["assumptions"]["diversification_credit_label"] = "proven"
    findings = verify_manifest(forged)["findings"]
    assert "diversification_credit_unbounded_claimed" in findings
    assert "diversification_credit_unlabelled" in findings


def test_cli_no_snapshot_honest_blocked_exit_3():
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, str(root / "scripts" / "correlation_stress.py"),
         "--require-ready"], capture_output=True, text=True)
    assert result.returncode == 3
    manifest = json.loads(result.stdout)
    assert manifest["verdict"] == "blocked"
    assert manifest["placed"] is False
    assert manifest["assumptions"]["gap_multiplier_source"] == \
        "default_conservative"
