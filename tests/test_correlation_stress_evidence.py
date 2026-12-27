"""Correlation-stress evidence: scenario matrix, recomputable."""
import copy
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from goldenswing.execution.correlation_stress import (
    build_manifest, verify_manifest)


def _snapshot():
    # Risks: EURUSD long 100, GBPUSD long 100, USDJPY short 100,
    # pending EURUSD long 50.  Committed 350 on balance 10000.
    # Spread costs: 2 + 3 + 2 + 1 = 8.
    return {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "account": {"environment": "demo", "balance": 10000.0,
                    "equity": 10000.0, "margin_used": 300.0,
                    "margin_free": 9700.0, "margin_call_level": 0.5,
                    "account_id": "acct-1"},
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
                       "min_margin_call_distance_pct_equity": 0.5,
                       "max_snapshot_age_seconds": 3600},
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


def _rehash(manifest):
    body = {k: v for k, v in manifest.items() if k != "manifest_hash"}
    manifest["manifest_hash"] = hashlib.sha256(json.dumps(
        body, sort_keys=True, separators=(",", ":"),
        allow_nan=False).encode()).hexdigest()
    return manifest


def _cli(*args):
    root = Path(__file__).resolve().parents[1]
    return subprocess.run(
        [sys.executable, str(root / "scripts" / "correlation_stress.py"),
         *args], capture_output=True, text=True)


def test_verify_rehash_forgery_and_open_verdict_rejected():
    # Leg 1: rehashing a tampered manifest must not verify; the
    # snapshot is embedded (identity hashed) and recomputed.
    manifest = build_manifest(_snapshot())
    assert manifest["inputs"]["account"].get("account_id") is None
    assert manifest["account_identity_hash"]
    assert "acct-1" not in json.dumps(manifest)
    forged = copy.deepcopy(manifest)
    forged["verdict"] = "banana"
    forged["committed_risk_money"] = 0.0
    forged["findings"] = []
    result = verify_manifest(_rehash(forged))
    assert not result["ok"]
    assert "verdict_unknown" in result["findings"]
    assert any(f.startswith("field_mismatch:")
               for f in result["findings"])
    forged = copy.deepcopy(manifest)
    forged["snapshot_hash"] = "0" * 64
    result = verify_manifest(_rehash(forged))
    assert not result["ok"]
    assert "inputs_hash_mismatch" in result["findings"]


def test_cli_verify_require_ready_blocked_and_malformed_exit_3(tmp_path):
    # Leg 2: blocked-but-consistent manifest + --require-ready = 3;
    # malformed / nonfinite JSON is a named finding, no traceback.
    snapshot = _snapshot()
    del snapshot["positions"][0]["stop"]
    blocked = build_manifest(snapshot)
    assert blocked["verdict"] == "blocked"
    assert verify_manifest(blocked)["ok"]
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(blocked))
    result = _cli(str(path), "--verify", "--require-ready")
    assert result.returncode == 3, result.stdout + result.stderr
    result = _cli(str(path), "--verify")
    assert result.returncode == 0, result.stdout + result.stderr
    for payload in ("{not json", '{"balance": Infinity}',
                    "[" * 3000 + "]" * 3000):
        path.write_text(payload)
        result = _cli(str(path), "--verify", "--require-ready")
        assert result.returncode == 3
        assert "Traceback" not in result.stderr
        assert any(name in result.stdout for name in (
            "input_malformed", "manifest_not_object",
            "manifest_too_deep"))


def test_margin_used_zero_floored_reconciled_caps_min_balance_equity():
    # Leg 3: margin_used=0 cannot evade margin-call distance.
    snapshot = _snapshot()
    snapshot["account"]["margin_used"] = 0.0
    snapshot["account"]["margin_free"] = 10000.0
    manifest = build_manifest(snapshot)
    assert manifest["verdict"] == "blocked"
    assert manifest["margin"]["effective_margin_used"] == 300.0
    assert manifest["margin"]["projected_margin_used"] == 350.0
    assert manifest["margin"]["margin_call_distance_now_money"] == 9850.0
    assert any(f.startswith("margin_reconciliation_delta")
               for f in manifest["findings"])
    snapshot = _snapshot()
    snapshot["account"]["margin_free"] = 123.0
    manifest = build_manifest(snapshot)
    assert any(f.startswith("margin_free_inconsistent")
               for f in manifest["findings"])
    # Caps judge min(balance, equity): worst 716 > 10% of equity 5000
    # even though it is under 10% of balance 10000.
    snapshot = _snapshot()
    snapshot["account"]["equity"] = 5000.0
    snapshot["account"]["margin_free"] = 4700.0
    manifest = build_manifest(snapshot)
    assert any(f.startswith("stress_loss_above_limit:worst_bounded")
               for f in manifest["findings"])


def test_case_variants_normalised_one_bucket():
    # Leg 4: USD/usd must not split under the cluster cap, and a
    # declared-cluster case mismatch must not drop legs.
    snapshot = _snapshot()
    snapshot["positions"][1]["currency_legs"] = {"GBP": 1, "usd": -1}
    snapshot["positions"][2]["currency_legs"] = {"Usd": -1, "JPY": 1}
    snapshot["positions"][0]["symbol"] = "eurusd"
    snapshot["stress"]["clusters"] = [
        {"name": "eur_gbp_longs", "symbols": ["eurusd", "Gbpusd"]}]
    manifest = build_manifest(snapshot)
    assert manifest["verdict"] == "evidence_ready", manifest["findings"]
    assert manifest["scenarios"]["currency_leg_shock:USD"][
        "loss_money"] == 350.0
    assert "currency_leg_shock:usd" not in manifest["scenarios"]
    assert manifest["scenarios"]["declared_cluster_shock:eur_gbp_longs"][
        "loss_money"] == 250.0
    # Case-variant duplicate currency in one leg: named, not doubled.
    snapshot = _snapshot()
    snapshot["positions"][0]["currency_legs"] = {
        "EUR": 1, "USD": -1, "usd": -1}
    manifest = build_manifest(snapshot)
    assert manifest["verdict"] == "blocked"
    assert any("currency_leg_duplicate:USD" in f
               for f in manifest["findings"])


def test_limits_embedded_with_source_policy_unforgeable():
    # Leg 5: applied limits + source embedded; external_policy only
    # when a policy is actually supplied.
    manifest = build_manifest(_snapshot())
    assert manifest["limits"]["max_stressed_loss_pct_balance"] == 0.10
    assert manifest["limits_source"] == "declared_snapshot"
    assert manifest["policy_hash"] is None
    snapshot = _snapshot()
    snapshot["limits_source"] = "external_policy"
    snapshot["policy_hash"] = "deadbeef"
    manifest = build_manifest(snapshot)
    assert manifest["verdict"] == "blocked"
    assert manifest["limits_source"] == "declared_snapshot"
    assert manifest["policy_hash"] is None
    assert "limits_provenance_snapshot_supplied_ignored" \
        in manifest["findings"]
    policy = dict(_snapshot()["stress"]["limits"])
    manifest = build_manifest(_snapshot(), policy=policy)
    assert manifest["verdict"] == "evidence_ready", manifest["findings"]
    assert manifest["limits_source"] == "external_policy"
    assert manifest["policy_hash"]
    assert not verify_manifest(manifest)["ok"]
    assert "external_policy_claimed_without_policy" in \
        verify_manifest(manifest)["findings"]
    assert verify_manifest(manifest, policy=policy)["ok"]


def test_freshness_and_identity_block_build_and_verify():
    # Leg 6: stale, future-dated and anonymous snapshots never ready.
    now = datetime.now(timezone.utc)
    for captured, needle in (
            (now - timedelta(days=365), "snapshot_stale"),
            (now + timedelta(days=1), "snapshot_captured_in_future")):
        snapshot = _snapshot()
        snapshot["captured_at"] = captured.isoformat()
        manifest = build_manifest(snapshot, now=now)
        assert manifest["verdict"] == "blocked"
        assert any(needle in f for f in manifest["findings"])
    snapshot = _snapshot()
    del snapshot["account"]["account_id"]
    manifest = build_manifest(snapshot)
    assert manifest["verdict"] == "blocked"
    assert "account_identity_missing" in manifest["findings"]
    manifest = build_manifest(_snapshot(), now=now)
    assert manifest["verdict"] == "evidence_ready"
    expired = verify_manifest(manifest, now=now + timedelta(hours=2))
    assert not expired["ok"]
    assert "snapshot_expired_at_verify" in expired["findings"]
    future = verify_manifest(manifest, now=now - timedelta(days=1))
    assert not future["ok"]
    assert any("in_future_at_verify" in f for f in future["findings"])


def test_string_and_huge_numerics_refused_no_infinity_json():
    # Leg 7: numeric strings and huge magnitudes never become inf.
    for mutate in (
            lambda s: s["account"].update(balance="1e999"),
            lambda s: s["account"].update(balance=float("inf")),
            lambda s: s["positions"][0].update(volume=10 ** 30),
            lambda s: s["stress"].update(gap_multiplier="2")):
        snapshot = _snapshot()
        mutate(snapshot)
        manifest = build_manifest(snapshot)
        assert manifest["verdict"] == "blocked"
        rendered = json.dumps(manifest, allow_nan=False)
        assert "Infinity" not in rendered and "NaN" not in rendered
        assert verify_manifest(manifest)["ok"], \
            verify_manifest(manifest)["findings"]


def test_unhashable_fields_named_and_echoes_sanitised():
    # Leg 8: unhashable fields are findings, not TypeErrors, and a
    # misplaced credential is never republished.
    snapshot = _snapshot()
    snapshot["positions"][0]["id"] = ["unhashable"]
    snapshot["positions"][1]["side"] = {"nested": "dict"}
    snapshot["positions"][2]["currency_legs"] = {"USD": [1]}
    snapshot["stress"]["clusters"] = [
        {"name": "bad", "symbols": [{"x": 1}, ["y"]]}]
    snapshot["positions"][0]["note"] = "hunter2-credential-value"
    snapshot["account"]["api_key"] = "hunter2-credential-value"
    manifest = build_manifest(snapshot)
    assert manifest["verdict"] == "blocked"
    assert "hunter2-credential-value" not in json.dumps(manifest)
    assert any("unknown_field" in f for f in manifest["findings"])
    assert verify_manifest(manifest)["ok"], \
        verify_manifest(manifest)["findings"]
    deep = {}
    cursor = deep
    for _ in range(3000):
        cursor["a"] = {}
        cursor = cursor["a"]
    result = verify_manifest({"schema": "x", "deep": deep})
    assert not result["ok"]
    assert "manifest_too_deep" in result["findings"]


def test_duplicate_cluster_names_named_never_overwrite():
    # Leg 9: the larger second cluster must not silently replace
    # (or be replaced by) the first under one name.
    snapshot = _snapshot()
    snapshot["stress"]["clusters"] = [
        {"name": "metals", "symbols": ["EURUSD"]},
        {"name": "METALS", "symbols": ["EURUSD", "GBPUSD", "USDJPY"]}]
    manifest = build_manifest(snapshot)
    assert manifest["verdict"] == "blocked"
    assert any(f.startswith("stress_cluster_duplicate_name")
               for f in manifest["findings"])
    assert manifest["scenarios"]["declared_cluster_shock:metals"][
        "loss_money"] == 150.0
    assert verify_manifest(manifest)["ok"]
